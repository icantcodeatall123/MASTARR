"""Indexer API: CRUD with encrypted/masked secrets, test on save, interactive search, guarded download, health."""

from __future__ import annotations

import asyncio
import time

import httpx
from fastapi.testclient import TestClient

from mastarr import health
from mastarr.db import session_scope
from mastarr.indexers.http import RateLimiter
from mastarr.models import IndexerRow

from .conftest import read_data
from .test_torrentleech import TORRENT, FakeTorrentLeech, tl_row

CAPS = read_data("newznab_caps.xml")


def torznab_site(feed: str = "torznab_hdaccess_net.xml") -> object:
    body = read_data(feed)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=CAPS, headers={"content-type": "application/xml"})
        if request.url.host == "hdaccess.net":
            return httpx.Response(200, content=TORRENT, headers={"content-type": "application/x-bittorrent"})
        return httpx.Response(200, text=body, headers={"content-type": "application/rss+xml"})

    return handler


def torznab_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "name": "My Prowlarr",
        "implementation": "Torznab",
        "priority": 10,
        "settings": {"base_url": "http://prowlarr.local/1/", "api_key": "super-secret-key", "movie_categories": [2000], "tv_categories": [5000]},
    }
    body.update(overrides)
    return body


def test_schema_lists_implementations(admin_client: TestClient) -> None:
    r = admin_client.get("/api/v1/indexer/schema")
    assert r.status_code == 200
    schemas = {s["implementation"]: s for s in r.json()}
    assert set(schemas) == {"TorrentLeech", "Torznab"}
    tl = schemas["TorrentLeech"]
    assert tl["defaults"]["base_url"] == "https://www.torrentleech.org/"
    assert tl["defaults"]["rate_limit"] == 4.1
    assert tl["json_schema"]["properties"]["password"]["secret"] is True


def test_create_masks_and_encrypts_secrets(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(torznab_site())
    r = admin_client.post("/api/v1/indexer", json=torznab_body())
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["settings"]["api_key"] == "********"
    assert created["status"] is None
    with session_scope() as db:
        stored = db.get(IndexerRow, created["id"]).settings["api_key"]
        assert stored.startswith("enc:v1:") and "super-secret-key" not in stored

    # Sending the mask back keeps the stored secret.
    update = torznab_body(name="Renamed")
    update["settings"] = {**update["settings"], "api_key": "********"}  # type: ignore[dict-item]
    r = admin_client.put(f"/api/v1/indexer/{created['id']}", json=update)
    assert r.status_code == 200, r.text
    with session_scope() as db:
        from mastarr.indexers import service

        row = db.get(IndexerRow, created["id"])
        assert service.decrypt_settings(row.implementation, row.settings).api_key == "super-secret-key"
        assert row.name == "Renamed"


def test_failed_test_blocks_save_unless_forced(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(lambda r: httpx.Response(200, text='<error code="100" description="Incorrect user credentials"/>'))
    r = admin_client.post("/api/v1/indexer", json=torznab_body())
    assert r.status_code == 400
    assert r.json()["detail"][0]["message"] == "Invalid API Key"
    assert admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).status_code == 201


def test_names_must_be_unique(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(torznab_site())
    assert admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).status_code == 201
    r = admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body())
    assert r.status_code == 422
    assert r.json()["detail"][0]["message"] == "Should be unique"


def test_invalid_settings_are_rejected(admin_client: TestClient) -> None:
    body = torznab_body()
    body["settings"] = {"base_url": "not a url"}
    r = admin_client.post("/api/v1/indexer?force_save=true", json=body)
    assert r.status_code == 422
    assert r.json()["detail"][0]["field"] == "base_url"


def test_test_endpoint_uses_stored_secret(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    seen = mock_http(torznab_site())
    created = admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).json()
    body = {**torznab_body(), "id": created["id"]}
    body["settings"] = {**body["settings"], "api_key": "********"}  # type: ignore[dict-item]
    seen.clear()
    r = admin_client.post("/api/v1/indexer/test", json=body)
    assert r.status_code == 200, r.text
    assert all(req.url.params.get("apikey") == "super-secret-key" for req in seen)


def test_interactive_search_and_guarded_download(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(torznab_site())
    admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body())

    r = admin_client.get("/api/v1/search", params={"query": "Better Call Saul", "type": "search"})
    assert r.status_code == 200, r.text
    result = r.json()
    assert result["indexers"][0]["count"] == 5 and result["indexers"][0]["error"] is None
    release = result["releases"][0]
    assert release["title"] == "Better Call Saul S01E05 Alpine Shepherd 1080p NF WEBRip DD5.1 x264"
    assert "download_url" not in release and "magnet_url" not in release  # passkeys never reach the browser
    assert release["quality"]["quality"]["name"] == "WEBRip-1080p"
    assert release["media_type"] == "tv"

    # Only a GUID from a search can be downloaded.
    assert admin_client.get("/api/v1/release/download", params={"guid": "https://evil.example/x"}).status_code == 404
    r = admin_client.get("/api/v1/release/download", params={"guid": release["guid"]})
    assert r.status_code == 200
    assert r.content == TORRENT
    assert r.headers["content-type"] == "application/x-bittorrent"


def test_identical_search_is_cached(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    seen = mock_http(torznab_site())
    admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body())
    seen.clear()
    admin_client.get("/api/v1/search", params={"query": "Saul"})
    first = len(seen)
    r = admin_client.get("/api/v1/search", params={"query": "Saul"})
    assert len(seen) == first
    assert r.json()["indexers"][0]["cached"] is True


def test_movie_search_with_torrentleech(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[tl_row()])
    mock_http(site)
    body = {"name": "TorrentLeech", "implementation": "TorrentLeech", "settings": {"username": "me", "password": "hunter2"}}
    created = admin_client.post("/api/v1/indexer?force_save=true", json=body)
    assert created.status_code == 201, created.text
    assert created.json()["settings"]["password"] == "********"

    r = admin_client.get("/api/v1/search", params={"type": "movie", "query": "The Matrix", "year": 1999, "imdb_id": "tt0133093"})
    assert r.status_code == 200, r.text
    release = r.json()["releases"][0]
    assert release["freeleech"] is True
    assert release["flags"] == ["G_Freeleech"]
    assert release["quality"]["quality"]["name"] == "Bluray-1080p"
    assert release["category_names"] == ["Movies/HD"]
    assert site.searches[-1].endswith("/imdbID/tt0133093/newfilter/2/orderby/added/order/desc")


def test_adding_torrentleech_signs_in_before_it_is_saved(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    """The test runs before the indexer has an id: its login cookies stay in memory (Prowlarr's UpdateCookies only
    stores them for indexerId > 0); storing them under id 0 broke the indexer_status foreign key."""
    site = FakeTorrentLeech(rows=[tl_row()])
    mock_http(site)
    body = {"name": "TorrentLeech", "implementation": "TorrentLeech", "settings": {"username": "me", "password": "hunter2"}}
    tested = admin_client.post("/api/v1/indexer/test", json=body)
    assert tested.status_code == 200, tested.text
    assert len(site.logins) == 1
    created = admin_client.post("/api/v1/indexer", json=body)  # tests again (signing in again), then saves
    assert created.status_code == 201, created.text


def test_failures_show_in_status_and_health(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(torznab_site())
    created = admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).json()
    mock_http(lambda r: httpx.Response(503, text="down"))
    r = admin_client.get("/api/v1/search", params={"query": "anything"})
    assert r.json()["indexers"][0]["error"]

    statuses = admin_client.get("/api/v1/indexerstatus").json()
    assert statuses[0]["indexer_id"] == created["id"] and statuses[0]["escalation_level"] == 1

    results = {h["source"]: h for h in health.run_checks()}
    assert results["IndexerStatusCheck"]["type"] == "error"
    assert results["IndexerStatusCheck"]["message"] == "All indexers are unavailable due to failures"


def test_no_indexers_health_check(admin_client: TestClient) -> None:
    results = {h["source"]: h for h in health.run_checks()}
    assert results["IndexerRssCheck"]["message"].startswith("No indexers available with RSS sync enabled")


def test_delete(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(torznab_site())
    created = admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).json()
    assert admin_client.delete(f"/api/v1/indexer/{created['id']}").status_code == 204
    assert admin_client.get(f"/api/v1/indexer/{created['id']}").status_code == 404


def test_indexer_api_requires_admin(client: TestClient) -> None:
    assert client.get("/api/v1/indexer").status_code == 401
    assert client.get("/api/v1/search", params={"query": "x"}).status_code == 401


def test_category_options_fall_back_to_defaults(admin_client: TestClient, mock_http) -> None:  # noqa: ANN001
    mock_http(lambda r: httpx.Response(500))
    r = admin_client.post("/api/v1/indexer/categories", json={"implementation": "Torznab", "settings": {"base_url": "http://x.local/"}, "media_type": "tv"})
    assert r.status_code == 200
    assert r.json()[0] == {"value": 5000, "name": "TV", "hint": "(5000)", "parent_value": None}

    r = admin_client.post("/api/v1/indexer/categories", json={"implementation": "TorrentLeech", "settings": {}})
    values = [o["value"] for o in r.json()]
    assert values[0] == 2000 and 100014 in values


def test_rate_limiter_spaces_requests_per_key() -> None:
    limiter = RateLimiter()

    async def run() -> list[float]:
        started = time.monotonic()
        stamps = []
        for _ in range(3):
            await limiter.wait_and_pulse("tl", 0.05)
            stamps.append(time.monotonic() - started)
        await limiter.wait_and_pulse("other", 0.05)
        stamps.append(time.monotonic() - started)
        return stamps

    stamps = asyncio.run(run())
    assert stamps[1] >= 0.045 and stamps[2] >= 0.095
    assert stamps[3] - stamps[2] < 0.04  # a different key is not delayed
