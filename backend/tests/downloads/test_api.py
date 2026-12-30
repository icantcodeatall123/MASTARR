"""Download client API end to end: settings, test on save, grab from a search, live queue actions, health."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import health
from mastarr.db import session_scope
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.indexers import http as indexer_http
from mastarr.models import DownloadClientRow, GrabRow

from .fake_qbit import FakeQBittorrent
from .test_qbittorrent import TORRENT, TORRENT_HASH

DATA = Path(__file__).parent.parent / "indexers" / "data"


def client_body(**settings: Any) -> dict[str, Any]:
    return {
        "name": "qBittorrent",
        "implementation": "QBittorrent",
        "settings": {"host": "qbit.local", "port": 8080, "username": "admin", "password": "adminpass", **settings},
    }


@pytest.fixture
def qbit() -> FakeQBittorrent:
    server = FakeQBittorrent()
    qbit_proxy.transport = httpx.MockTransport(server)
    return server


@pytest.fixture
def feed() -> None:
    """A Torznab indexer whose releases download as a real .torrent file."""
    caps = (DATA / "newznab_caps.xml").read_text(encoding="utf-8")
    rss = (DATA / "torznab_hdaccess_net.xml").read_text(encoding="utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "hdaccess.net":
            return httpx.Response(200, content=TORRENT, headers={"content-type": "application/x-bittorrent"})
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=caps)
        return httpx.Response(200, text=rss, headers={"content-type": "application/rss+xml"})

    indexer_http.transport = httpx.MockTransport(handler)


def add_indexer(admin: TestClient) -> None:
    body = {"name": "Feed", "implementation": "Torznab", "settings": {"base_url": "http://feed.local/", "seed_ratio": 1.5, "tv_categories": [5000]}}
    assert admin.post("/api/v1/indexer?force_save=true", json=body).status_code == 201


def search(admin: TestClient) -> list[dict[str, Any]]:
    r = admin.get("/api/v1/search", params={"query": "Better Call Saul", "type": "tv"})
    assert r.status_code == 200, r.text
    return r.json()["releases"]


def test_schema_and_create_with_masked_secrets(admin_client: TestClient, qbit: FakeQBittorrent) -> None:
    schemas = admin_client.get("/api/v1/downloadclient/schema").json()
    assert [s["implementation"] for s in schemas] == ["QBittorrent", "Transmission", "Deluge"]
    schema = schemas[0]
    assert schema["defaults"]["host"] == "localhost" and schema["defaults"]["port"] == 8080
    assert {s["implementation"]: s["defaults"]["port"] for s in schemas[1:]} == {"Transmission": 9091, "Deluge": 8112}

    r = admin_client.post("/api/v1/downloadclient", json=client_body())
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["settings"]["password"] == "********"
    # Test on save created both categories in qBittorrent.
    assert set(qbit.categories) == {"mastarr-movies", "mastarr-tv"}
    with session_scope() as db:
        stored = db.get(DownloadClientRow, created["id"]).settings["password"]
        assert stored.startswith("enc:v1:") and "adminpass" not in stored

    info = admin_client.get(f"/api/v1/downloadclient/{created['id']}/info").json()
    assert info["version"] == "5.0.1"
    assert info["output_root_folders"] == ["/data/downloads"]


def test_bad_credentials_block_save_unless_forced(admin_client: TestClient, qbit: FakeQBittorrent) -> None:
    r = admin_client.post("/api/v1/downloadclient", json=client_body(password="wrong"))
    assert r.status_code == 400
    assert r.json()["detail"][0]["message"] == "Authentication Failure"
    assert admin_client.post("/api/v1/downloadclient?force_save=true", json=client_body(password="wrong")).status_code == 201


def test_invalid_settings(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/downloadclient?force_save=true", json=client_body(host="http://qbit"))
    assert r.status_code == 422
    assert r.json()["detail"][0]["field"] == "host"


def test_grab_from_search_then_manage_in_queue(admin_client: TestClient, qbit: FakeQBittorrent, feed: None) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())
    add_indexer(admin_client)
    release = search(admin_client)[0]
    assert release["media_type"] == "tv"

    r = admin_client.post("/api/v1/release", json={"guid": release["guid"], "media_type": "tv"})
    assert r.status_code == 201, r.text
    grabbed = r.json()
    assert grabbed["download_id"] == TORRENT_HASH
    assert grabbed["grab"]["status"] == "grabbed"
    grab_id = grabbed["grab"]["id"]

    # The .torrent was uploaded (not a magnet) with the TV category, our grab tag and the indexer's seed ratio.
    form = qbit.adds[0]["form"]
    assert qbit.adds[0]["files"]["torrents"] == TORRENT
    assert form["category"] == "mastarr-tv"
    assert "tags" not in form  # no mastarr-<id> tag: the queue matches the grab by its info hash
    assert form["ratioLimit"] == "1.5"

    # HistoryService: a grabbed event for Activity > History.
    [event] = admin_client.get("/api/v1/history").json()["records"]
    assert (event["event_type"], event["source_title"], event["download_id"], event["media_type"]) == ("grabbed", release["title"], TORRENT_HASH, "tv")
    assert event["data"]["grab_id"] == grab_id and event["data"]["download_client"] == "qBittorrent"

    queue = admin_client.post("/api/v1/queue/refresh").json()
    assert queue["configured"] is True and queue["error"] is None
    item = queue["items"][0]
    assert item["download_id"] == TORRENT_HASH
    assert item["media_type"] == "tv"
    assert item["grab"]["id"] == grab_id
    assert item["grab"]["quality"]["quality"]["name"] == "WEBRip-1080p"
    assert item["status"] == "downloading"
    assert admin_client.get("/api/v1/queue").json()["items"][0]["download_id"] == TORRENT_HASH

    paused = admin_client.post(f"/api/v1/queue/{TORRENT_HASH}/pause").json()
    assert paused["items"][0]["status"] == "paused"
    resumed = admin_client.post(f"/api/v1/queue/{TORRENT_HASH}/resume").json()
    assert resumed["items"][0]["status"] == "downloading"
    removed = admin_client.delete(f"/api/v1/queue/{TORRENT_HASH}", params={"delete_data": True})
    assert removed.json()["items"] == []
    assert b"deleteFiles=true" in next(r for r in reversed(qbit.requests) if r.url.path == "/api/v2/torrents/delete").content


def test_queue_actions_only_touch_queued_items(admin_client: TestClient, qbit: FakeQBittorrent) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())
    admin_client.post("/api/v1/queue/refresh")
    assert admin_client.post("/api/v1/queue/DEADBEEF/pause").status_code == 404


def test_queue_lists_only_mastarr_categories(admin_client: TestClient, qbit: FakeQBittorrent) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())
    qbit.add_torrent("aaa", category="mastarr-movies")
    qbit.add_torrent("bbb", category="linux-isos")
    items = admin_client.post("/api/v1/queue/refresh").json()["items"]
    assert [i["download_id"] for i in items] == ["AAA"]
    assert items[0]["media_type"] == "movie"
    assert items[0]["download_speed"] == 1048576


def test_grab_without_client_or_release(admin_client: TestClient, qbit: FakeQBittorrent, feed: None) -> None:
    assert admin_client.post("/api/v1/release", json={"guid": "unknown"}).status_code == 404
    add_indexer(admin_client)
    release = search(admin_client)[0]
    r = admin_client.post("/api/v1/release", json={"guid": release["guid"]})
    assert r.status_code == 409
    assert "isn't configured" in r.json()["detail"]


def test_failed_torrent_download_marks_grab_failed(admin_client: TestClient, qbit: FakeQBittorrent, feed: None) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())
    add_indexer(admin_client)
    release = search(admin_client)[0]
    indexer_http.transport = httpx.MockTransport(lambda r: httpx.Response(200, text="<html>login</html>", headers={"content-type": "text/html"}))
    r = admin_client.post("/api/v1/release", json={"guid": release["guid"]})
    assert r.status_code == 502
    with session_scope() as db:
        grab = db.query(GrabRow).one()
        assert grab.status == "failed" and grab.message
    assert qbit.adds == []


def test_unreachable_client_backs_off_and_shows_in_health(admin_client: TestClient, qbit: FakeQBittorrent) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    qbit_proxy.proxy_selector.clear()
    qbit_proxy.transport = httpx.MockTransport(refuse)
    queue = admin_client.post("/api/v1/queue/refresh").json()
    assert queue["error"]
    results = {h["source"]: h for h in health.run_checks()}
    assert results["DownloadClientStatusCheck"]["message"] == "All download clients are unavailable due to failures"
    statuses = admin_client.get("/api/v1/downloadclient").json()[0]["status"]
    assert statuses["escalation_level"] == 1

    # While backed off the client isn't polled.
    queue = admin_client.post("/api/v1/queue/refresh").json()
    assert queue["blocked_until"] is not None


def test_no_client_health_warning(admin_client: TestClient) -> None:
    results = {h["source"]: h for h in health.run_checks()}
    assert results["DownloadClientCheck"]["message"] == "No download client is available"
    assert admin_client.get("/api/v1/queue").json()["configured"] is False


def test_remote_path_mappings_crud(admin_client: TestClient, tmp_path: Path) -> None:
    local = tmp_path / "downloads"
    local.mkdir()
    r = admin_client.post("/api/v1/remotepathmapping", json={"host": "qbit.local", "remote_path": "/downloads", "local_path": str(local)})
    assert r.status_code == 201, r.text
    mapping = r.json()
    assert mapping["remote_path"] == "/downloads/"
    dup = admin_client.post("/api/v1/remotepathmapping", json={"host": "qbit.local", "remote_path": "/downloads", "local_path": str(local)})
    assert dup.status_code == 422 and dup.json()["detail"][0]["message"] == "RemotePath already configured."
    missing = admin_client.post("/api/v1/remotepathmapping", json={"host": "x", "remote_path": "/a", "local_path": str(tmp_path / "nope")})
    assert missing.status_code == 422
    assert len(admin_client.get("/api/v1/remotepathmapping").json()) == 1
    assert admin_client.delete(f"/api/v1/remotepathmapping/{mapping['id']}").status_code == 204
    assert admin_client.get("/api/v1/remotepathmapping").json() == []


def test_completed_download_path_is_remapped(admin_client: TestClient, qbit: FakeQBittorrent, tmp_path: Path) -> None:
    admin_client.post("/api/v1/downloadclient", json=client_body())
    local = tmp_path / "mnt"
    local.mkdir()
    admin_client.post("/api/v1/remotepathmapping", json={"host": "qbit.local", "remote_path": "/data/downloads", "local_path": str(local)})
    qbit.add_torrent("ccc", state="stoppedUP", progress=1.0)
    item = admin_client.post("/api/v1/queue/refresh").json()["items"][0]
    assert item["status"] == "completed"
    assert item["output_path"].replace("\\", "/").endswith("/mnt/mastarr-movies/Some.Release.2024.1080p.WEB-DL-GRP")


def test_download_api_requires_admin(client: TestClient) -> None:
    assert client.get("/api/v1/queue").status_code == 401
    assert client.post("/api/v1/release", json={"guid": "x"}).status_code == 401
