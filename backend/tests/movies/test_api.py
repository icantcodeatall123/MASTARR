"""Movies end to end through the API: add (TMDB), search, grab to qBittorrent, completed download handling (hardlink
import), seeding removal, failed downloads (blocklist and search again), library import, rename, wanted."""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import availability
from mastarr.core.config import get_env
from mastarr.db import session_scope, utcnow
from mastarr.downloadclients import remote_path_mappings
from mastarr.downloadclients import service as download_service
from mastarr.downloadclients import tracking
from mastarr.downloadclients.qbittorrent import client as qbit_client
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.indexers import bencode, torznab
from mastarr.indexers import http as indexer_http
from mastarr.indexers import service as indexer_service
from mastarr.metadata import tmdb
from mastarr.models import MediaStatus

from ..downloads.fake_qbit import FakeQBittorrent
from ..downloads.test_qbittorrent import _bencode
from ..metadata.fake_tmdb import V3_KEY, FakeTmdb
from ..tv.conftest import profile_id as tv_profile_id
from .conftest import profile_id, write_video

CAPS = (Path(__file__).parent.parent / "indexers" / "data" / "newznab_caps.xml").read_text(encoding="utf-8")

BLURAY = "Heat.1995.1080p.BluRay.x264-GRP"
HDTV = "Heat.1995.720p.HDTV.x264-LOL"
RELEASES = {1: (BLURAY, 10 * 1024**3), 2: (HDTV, 5 * 1024**3)}


def torrent(name: str) -> bytes:
    return _bencode({"announce": "http://tracker/announce", "info": {"length": 1, "name": name, "piece length": 16384, "pieces": b"a" * 20}})


def info_hash(name: str) -> str:
    return bencode.info_hash(torrent(name)).upper()


def feed_xml() -> str:
    items = "".join(
        f"""<item><title>{title}</title><guid isPermaLink="true">http://feed.local/details/{id_}</guid>
<link>http://dl.feed.local/{id_}.torrent</link><pubDate>Sat, 14 Mar 2020 17:10:42 +0000</pubDate><size>{size}</size>
<enclosure url="http://dl.feed.local/{id_}.torrent" length="{size}" type="application/x-bittorrent" />
<torznab:attr name="category" value="2040" /><torznab:attr name="seeders" value="50" /><torznab:attr name="peers" value="60" />
<torznab:attr name="imdb" value="0113277" /></item>"""
        for id_, (title, size) in RELEASES.items()
    )
    return f"""<?xml version="1.0" encoding="UTF-8" ?>
<rss version="1.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:torznab="http://torznab.com/schemas/2015/feed">
<channel><title>Feed</title>{items}</channel></rss>"""


@pytest.fixture
def fakes(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeQBittorrent]:
    """TMDB, a Torznab indexer with two Heat releases and qBittorrent, all in memory. Requested before the app starts."""
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(FakeTmdb()))

    def indexer(request: httpx.Request) -> httpx.Response:
        if request.url.host == "dl.feed.local":
            title = RELEASES[int(request.url.path.strip("/").split(".")[0])][0]
            return httpx.Response(200, content=torrent(title), headers={"content-type": "application/x-bittorrent"})
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=CAPS)
        return httpx.Response(200, text=feed_xml(), headers={"content-type": "application/rss+xml"})

    async def no_sleep(key: str, interval: float) -> None:
        return None

    monkeypatch.setattr(indexer_http.rate_limiter, "wait_and_pulse", no_sleep)
    indexer_http.transport = httpx.MockTransport(indexer)
    qbit = FakeQBittorrent()
    qbit_proxy.transport = httpx.MockTransport(qbit)
    qbit_proxy.proxy_selector.clear()
    qbit_proxy.proxy_selector.proxy_v2 = qbit_proxy.QBittorrentProxyV2()
    qbit_client.clear_seeding_time_cache()
    remote_path_mappings.clear_cache()
    download_service.reset_queue()
    indexer_service.clear_caches()
    torznab.clear_capabilities_cache()
    yield qbit
    qbit_proxy.transport = None
    indexer_http.transport = None
    download_service.reset_queue()


@pytest.fixture
def api(fakes: FakeQBittorrent, admin_client: TestClient, tmp_path: Path) -> TestClient:
    client_body = {"name": "qBittorrent", "implementation": "QBittorrent", "settings": {"host": "qbit.local", "port": 8080, "username": "admin", "password": "adminpass"}}
    assert admin_client.post("/api/v1/downloadclient", json=client_body).status_code == 201
    indexer_body = {"name": "Feed", "implementation": "Torznab", "settings": {"base_url": "http://feed.local/", "seed_ratio": 1.5}}
    assert admin_client.post("/api/v1/indexer?force_save=true", json=indexer_body).status_code == 201
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    r = admin_client.post("/api/v1/rootfolder", json={"path": str(root)})
    assert r.status_code == 201, r.text
    return admin_client


def settle(client: TestClient, timeout: float = 15) -> list[dict[str, Any]]:
    """Wait for every queued or running command (they chain: refresh -> search -> grab)."""
    deadline = time.monotonic() + timeout
    while True:
        recent = client.get("/api/v1/command").json()
        active = [c for c in recent if c["status"] in ("queued", "started")]
        if not active:
            return recent
        if time.monotonic() > deadline:
            raise AssertionError(f"Commands still running: {active}")
        time.sleep(0.05)


def root_of(client: TestClient) -> Path:
    return Path(client.get("/api/v1/rootfolder").json()[0]["path"])


def add_heat(client: TestClient, **extra: Any) -> dict[str, Any]:
    body = {"tmdb_id": 949, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root_of(client)), **extra}
    r = client.post("/api/v1/movie", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def complete(qbit: FakeQBittorrent, downloads: Path, name: str, **fields: Any) -> Path:
    """qBittorrent finished the download: a folder with the video in it, seeding."""
    video = write_video(downloads / name / f"{name}.mkv")
    qbit.torrents[info_hash(name).lower()].update(
        progress=1.0, state="uploading", save_path=str(downloads), content_path=str(downloads / name), eta=8640000, **fields
    )
    return video


def history(client: TestClient, movie_id: int) -> list[tuple[str, str]]:
    records = client.get("/api/v1/history", params={"movie_id": movie_id, "page_size": 50}).json()["records"]
    return [(r["event_type"], r["source_title"]) for r in reversed(records)]


def test_add_search_grab_import_and_remove_after_seeding(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    movie = add_heat(api, search_for_movie=True)
    root = root_of(api)
    assert movie["title"] == "Heat" and movie["year"] == 1995
    assert movie["path"] == str(root / "Heat (1995)")
    assert movie["has_file"] is False
    settle(api)

    # Search on add grabbed the best release (Bluray-1080p over HDTV-720p) into the movie category.
    [add] = fakes.adds
    assert add["files"]["torrents"] == torrent(BLURAY)
    assert add["form"]["category"] == "mastarr-movies"
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["last_search_time"] is not None
    assert history(api, movie["id"]) == [("grabbed", BLURAY)]

    queue = api.post("/api/v1/queue/refresh").json()
    [item] = queue["items"]
    assert item["tracked"]["state"] == "downloading"
    assert item["tracked"]["movie_id"] == movie["id"]

    # Completed: imported as a hardlink, the download stays where it is for seeding.
    downloads = tmp_path / "downloads" / "mastarr-movies"
    video = complete(fakes, downloads, BLURAY)
    api.post("/api/v1/queue/refresh")
    settle(api)
    target = root / "Heat (1995)" / f"{BLURAY}.mkv"
    assert target.exists() and video.exists()
    assert os.path.samefile(target, video)
    [file] = api.get("/api/v1/moviefile", params={"movie_id": movie["id"]}).json()
    assert file["relative_path"] == f"{BLURAY}.mkv"
    assert file["quality"]["quality"]["name"] == "Bluray-1080p"
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"] is True
    assert history(api, movie["id"]) == [("grabbed", BLURAY), ("imported", BLURAY)]
    # the import marked the title available (Seerr's media status)
    with session_scope() as db:
        assert availability.get(db, 949, "movie").status == MediaStatus.AVAILABLE
    assert api.post("/api/v1/queue/refresh").json()["items"][0]["tracked"]["state"] == "imported"
    assert info_hash(BLURAY).lower() in fakes.torrents

    # Seeding goal met (ratio reached, stopped): the torrent and its data are removed; the library copy stays.
    fakes.torrents[info_hash(BLURAY).lower()].update(state="stoppedUP", ratio=1.6, ratio_limit=1.5)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert fakes.torrents == {}
    delete = next(r for r in reversed(fakes.requests) if r.url.path == "/api/v2/torrents/delete")
    assert b"deleteFiles=true" in delete.content
    video.unlink()
    assert target.exists()

    # Nothing missing any more.
    assert api.get("/api/v1/wanted/missing").json()["total"] == 0


def test_remove_and_blocklist_searches_again(api: TestClient, fakes: FakeQBittorrent) -> None:
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    api.post("/api/v1/queue/refresh")
    r = api.delete(f"/api/v1/queue/{info_hash(BLURAY)}", params={"blocklist": True})
    assert r.status_code == 200, r.text
    settle(api)

    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert blocked["source_title"] == BLURAY and blocked["movie_id"] == movie["id"]
    assert blocked["movie_title"] == "Heat (1995)"
    assert blocked["message"] == "Manually marked as failed"
    # The search that followed skipped the blocklisted release and grabbed the next best.
    assert [a["files"]["torrents"] for a in fakes.adds] == [torrent(BLURAY), torrent(HDTV)]
    assert history(api, movie["id"]) == [("grabbed", BLURAY), ("failed", BLURAY), ("grabbed", HDTV)]

    # Interactive search shows the blocklisted release as rejected.
    releases = {r["title"]: r for r in api.get("/api/v1/release", params={"movie_id": movie["id"]}).json()["releases"]}
    assert any("blocklisted" in m.lower() for m in releases[BLURAY]["rejections"])
    assert releases[HDTV]["movie_id"] == movie["id"]

    assert api.post("/api/v1/blocklist/clear").status_code == 204
    assert api.get("/api/v1/blocklist").json()["records"] == []


def test_errored_download_fails_after_the_stall_timeout(api: TestClient, fakes: FakeQBittorrent, monkeypatch: pytest.MonkeyPatch) -> None:
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    fakes.torrents[info_hash(BLURAY).lower()].update(state="error")
    now = utcnow()
    monkeypatch.setattr(tracking, "stamp", lambda: now)
    [item] = api.post("/api/v1/queue/refresh").json()["items"]
    assert item["status"] == "warning" and item["tracked"]["state"] == "downloading"

    monkeypatch.setattr(tracking, "stamp", lambda: now + timedelta(minutes=31))
    api.post("/api/v1/queue/refresh")
    settle(api)
    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert blocked["message"] == "qBittorrent is reporting an error for 30 min"
    # Removed from qBittorrent ("Remove failed downloads") and the next best release grabbed.
    assert list(fakes.torrents) == [info_hash(HDTV).lower()]
    assert history(api, movie["id"]) == [("grabbed", BLURAY), ("failed", BLURAY), ("grabbed", HDTV)]


def test_library_import_rename_and_wanted(api: TestClient) -> None:
    root = root_of(api)
    write_video(root / "Heat (1995)" / f"{HDTV}.mkv")
    [unmapped] = api.get("/api/v1/rootfolder").json()[0]["unmapped_folders"]
    assert unmapped["name"] == "Heat (1995)"

    body = [{"tmdb_id": 949, "quality_profile_id": profile_id("HD-1080p"), "root_folder_path": str(root), "path": unmapped["path"]}]
    r = api.post("/api/v1/movie/import", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["errors"] == []
    [movie] = r.json()["added"]
    settle(api)
    assert api.get("/api/v1/rootfolder").json()[0]["unmapped_folders"] == []
    [file] = api.get("/api/v1/moviefile", params={"movie_id": movie["id"]}).json()
    assert file["quality"]["quality"]["name"] == "HDTV-720p"
    # HistoryService.Handle(MovieImportedEvent) only records new downloads, not files already in the library.
    assert history(api, movie["id"]) == []

    # Adding the same folder again is refused.
    again = api.post("/api/v1/movie/import", json=body).json()
    assert again["added"] == [] and again["errors"][0]["tmdb_id"] == 949

    # HD-1080p's cutoff is above HDTV-720p.
    assert api.get("/api/v1/wanted/missing").json()["total"] == 0
    [cutoff] = api.get("/api/v1/wanted/cutoff").json()["records"]
    assert cutoff["id"] == movie["id"]

    # Renaming is off by default: nothing to preview.
    assert api.get("/api/v1/rename", params={"movie_id": movie["id"]}).json() == []
    assert api.put("/api/v1/settings/naming", json={"rename_movies": True}).status_code == 200
    [preview] = api.get("/api/v1/rename", params={"movie_id": movie["id"]}).json()
    assert preview["existing_path"] == f"{HDTV}.mkv"
    assert preview["new_path"] == "Heat (1995) HDTV-720p.mkv"
    assert api.post("/api/v1/command", json={"name": "rename_movie", "movie_ids": [movie["id"]]}).status_code == 201
    settle(api)
    assert (root / "Heat (1995)" / "Heat (1995) HDTV-720p.mkv").exists()
    assert not (root / "Heat (1995)" / f"{HDTV}.mkv").exists()
    [renamed] = api.get("/api/v1/history", params={"movie_id": movie["id"]}).json()["records"]
    assert (renamed["event_type"], renamed["source_title"]) == ("renamed", str(root / "Heat (1995)" / f"{HDTV}.mkv"))
    assert renamed["data"]["relative_path"] == "Heat (1995) HDTV-720p.mkv"


def test_add_validation_and_delete(api: TestClient) -> None:
    root = root_of(api)
    r = api.post("/api/v1/movie", json={"tmdb_id": 999999, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root)})
    assert r.status_code == 422
    assert r.json()["detail"][0]["field"] == "tmdb_id"

    movie = add_heat(api)
    r = api.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root)})
    assert r.status_code == 422
    settle(api)
    assert [m["id"] for m in api.get("/api/v1/movie").json()] == [movie["id"]]
    assert api.get("/api/v1/movie", params={"tmdb_id": 949}).json()[0]["id"] == movie["id"]

    updated = api.put(f"/api/v1/movie/{movie['id']}", json={"monitored": False, "minimum_availability": "announced"}).json()
    assert updated["monitored"] is False and updated["minimum_availability"] == "announced"
    assert api.get("/api/v1/wanted/missing").json()["total"] == 0
    assert api.get("/api/v1/wanted/missing", params={"monitored": False}).json()["total"] == 1

    assert api.delete(f"/api/v1/movie/{movie['id']}").status_code == 204
    assert api.get(f"/api/v1/movie/{movie['id']}").status_code == 404


def test_rss_sync_grabs_for_monitored_missing_movies(api: TestClient, fakes: FakeQBittorrent) -> None:
    movie = add_heat(api)
    settle(api)
    assert fakes.adds == []
    assert api.post("/api/v1/command", json={"name": "rss_sync"}).status_code == 201
    commands = settle(api)
    assert next(c for c in commands if c["name"] == "rss_sync")["status"] == "completed"
    assert [a["files"]["torrents"] for a in fakes.adds] == [torrent(BLURAY)]
    assert history(api, movie["id"]) == [("grabbed", BLURAY)]
    [grabbed] = api.get("/api/v1/history", params={"movie_id": movie["id"]}).json()["records"]
    assert grabbed["data"]["release_source"] == "rss"


def test_manual_import_from_any_folder(api: TestClient, tmp_path: Path) -> None:
    movie = add_heat(api)
    settle(api)
    video = write_video(tmp_path / "elsewhere" / HDTV / f"{HDTV}.mkv")
    write_video(tmp_path / "elsewhere" / HDTV / "notes.txt")

    items = api.get("/api/v1/manualimport", params={"folder": str(tmp_path / "elsewhere")}).json()
    [item] = items
    assert item["path"] == str(video)
    assert item["movie"]["id"] == movie["id"]
    assert item["quality"]["quality"]["name"] == "HDTV-720p"
    assert item["rejections"] == []

    body = {"files": [{"path": item["path"], "movie_id": movie["id"], "quality": item["quality"], "languages": [1], "release_group": "LOL"}], "import_mode": "copy"}
    [result] = api.post("/api/v1/manualimport", json=body).json()
    assert result["imported"] is True, result
    target = root_of(api) / "Heat (1995)" / f"{HDTV}.mkv"
    assert target.exists() and video.exists()
    assert os.path.samefile(target, video)  # "copy" hardlinks while copy_using_hardlinks is on, like Radarr
    assert history(api, movie["id"]) == [("imported", HDTV)]

    # A lower quality than the file the movie has now is refused (import UpgradeSpecification).
    worse = write_video(tmp_path / "worse" / "Heat.1995.480p.DVDRip.x264-OLD" / "Heat.1995.480p.DVDRip.x264-OLD.mkv")
    [item] = api.get("/api/v1/manualimport", params={"folder": str(worse.parent.parent)}).json()
    assert item["movie"]["id"] == movie["id"]
    assert [r["message"] for r in item["rejections"]] == ["Not an upgrade for existing movie file. Existing quality: HDTV-720p. New Quality DVD."]


def test_root_folders_browser_and_health(api: TestClient, tmp_path: Path) -> None:
    root = root_of(api)
    assert api.post("/api/v1/rootfolder", json={"path": str(root)}).json()["detail"][0]["message"] == "Root folder already exists."
    missing = api.post("/api/v1/rootfolder", json={"path": str(tmp_path / "nope")})
    assert missing.status_code == 422
    assert missing.json()["detail"][0]["message"] == "Can't add root directory that doesn't exist."

    listing = api.get("/api/v1/filesystem", params={"path": str(tmp_path / "media")}).json()
    assert listing["directories"] == [{"name": "movies", "path": str(root)}]
    assert listing["parent"] == str(tmp_path)
    assert api.get("/api/v1/filesystem", params={"path": str(tmp_path / "nope")}).status_code == 404

    add_heat(api)
    settle(api)
    sources = {h["source"]: h["message"] for h in api.post("/api/v1/system/health/check").json()}
    assert "RootFolderCheck" not in sources
    root.rename(tmp_path / "moved")
    sources = {h["source"]: h["message"] for h in api.post("/api/v1/system/health/check").json()}
    assert sources["RootFolderCheck"] == f"Missing root folder: {root}"

    (tmp_path / "moved").rename(root)
    [folder] = api.get("/api/v1/rootfolder").json()
    assert api.delete(f"/api/v1/rootfolder/{folder['id']}").status_code == 204
    assert api.get("/api/v1/rootfolder").json() == []


def test_naming_examples(api: TestClient) -> None:
    examples = api.post("/api/v1/naming/examples", json={}).json()
    assert examples == {"movie_example": "The Movie - Title (2010) Bluray-1080p Proper", "movie_folder_example": "The Movie - Title (2010)"}
    custom = api.post("/api/v1/naming/examples", json={"standard_movie_format": "{Movie.CleanTitle}.{Release.Year}.{Edition.Tags}.{Custom.Formats}-{Release Group}", "colon_replacement_format": "delete"}).json()
    assert custom["movie_example"] == "The.Movie.Title.2010.Ultimate.Extended.Edition.Surround.Sound.x264-EVOLVE"
    assert api.post("/api/v1/naming/examples", json={"colon_replacement_format": "nope"}).status_code == 422


def test_profile_in_use_switches_to_a_replacement_when_deleted(api: TestClient) -> None:
    movie = add_heat(api)
    settle(api)
    old = movie["quality_profile_id"]
    assert api.put("/api/v1/settings/requests", json={"movie_profile_id": old}).status_code == 200
    assert api.get(f"/api/v1/qualityprofile/{old}/usage").json() == {"movies": 1, "series": 0, "requests": 0, "request_default": True, "collections": 0}

    # In use: refused without a profile to switch to, and the replacement must be another movie profile.
    r = api.delete(f"/api/v1/qualityprofile/{old}")
    assert r.status_code == 400 and r.json()["detail"] == "QualityProfile [Any] is in use. Choose a profile to switch to."
    assert api.delete(f"/api/v1/qualityprofile/{old}", params={"replacement_id": old}).status_code == 422
    assert api.delete(f"/api/v1/qualityprofile/{old}", params={"replacement_id": tv_profile_id("HD-1080p")}).status_code == 422

    new = profile_id("HD-1080p")
    assert api.delete(f"/api/v1/qualityprofile/{old}", params={"replacement_id": new}).status_code == 204
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["quality_profile_id"] == new
    assert api.get("/api/v1/settings/requests").json()["values"]["movie_profile_id"] == new
    assert api.get(f"/api/v1/qualityprofile/{old}").status_code == 404

    # Not in use: deleted without asking.
    unused = profile_id("SD")
    assert api.get(f"/api/v1/qualityprofile/{unused}/usage").json()["movies"] == 0
    assert api.delete(f"/api/v1/qualityprofile/{unused}").status_code == 204


def test_import_moves_the_torrent_to_the_post_import_category(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    """Radarr's MarkItemAsImported (DownloadEventHub, on DownloadCompletedEvent)."""
    [client] = api.get("/api/v1/downloadclient").json()
    body = {**client, "settings": {**client["settings"], "movie_imported_category": "mastarr-movies-done"}}
    assert api.put(f"/api/v1/downloadclient/{client['id']}?force_save=true", json=body).status_code == 200
    add_heat(api, search_for_movie=True)
    settle(api)
    complete(fakes, tmp_path / "downloads" / "mastarr-movies", BLURAY)
    api.post("/api/v1/queue/refresh")
    settle(api)
    moves = [r for r in fakes.requests if r.url.path == "/api/v2/torrents/setCategory"]
    assert len(moves) == 1 and b"category=mastarr-movies-done" in moves[0].content


def test_scheduled_search_covers_recently_released_missing_movies(api: TestClient) -> None:
    from mastarr.movies import search

    movie = add_heat(api)
    settle(api)
    with session_scope() as db:
        assert search.recently_released_missing_ids(db, delay_days=0, window_days=30) == []  # out since 1995
        assert search.recently_released_missing_ids(db, delay_days=0, window_days=0) == [movie["id"]]
    schedules = {s["key"]: s for s in api.get("/api/v1/schedules").json()}
    assert schedules["research_missing"]["seconds"] == 86400
    assert api.post("/api/v1/command", json={"name": "research_missing"}).status_code == 201
    settle(api)


def test_missing_can_list_and_search_only_movies_out_to_download(api: TestClient) -> None:
    """Mastarr: Missing's Available to download lists (and Search all searches) only the movies out on digital or disc."""
    from datetime import UTC, datetime

    from ..metadata.fake_tmdb import HEAT

    opened = (datetime.now(UTC).date() - timedelta(days=12)).isoformat()
    tmdb.transport.handler.movies[5001] = {  # type: ignore[union-attr]
        **HEAT, "id": 5001, "title": "Big New Film", "imdb_id": "tt0005001", "release_date": opened,
        "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "PG-13", "type": 3, "release_date": f"{opened}T00:00:00.000Z"}]}]},
    }  # fmt: skip
    heat = add_heat(api)
    new = api.post("/api/v1/movie", json={"tmdb_id": 5001, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root_of(api))})
    assert new.status_code == 201, new.text
    settle(api)
    everything = api.get("/api/v1/wanted/missing").json()
    assert (everything["total"], everything["available_total"]) == (2, 1)
    available = api.get("/api/v1/wanted/missing", params={"available": True}).json()
    assert ([m["id"] for m in available["records"]], available["total"]) == ([heat["id"]], 1)
    assert api.post("/api/v1/command", json={"name": "missing_movies_search", "available_only": True}).status_code == 201
    search = next(c for c in settle(api) if c["name"] == "missing_movies_search")
    assert search["message"].startswith("1 searched"), search  # Heat only


def test_missing_not_queued_leaves_out_movies_downloading(api: TestClient, fakes: FakeQBittorrent) -> None:
    """Mastarr: Missing's Not queued lists only the movies without a download in the queue."""
    heat = add_heat(api, search_for_movie=True)
    settle(api)
    assert api.post("/api/v1/queue/refresh").json()["items"][0]["tracked"]["movie_id"] == heat["id"]
    everything = api.get("/api/v1/wanted/missing").json()
    assert (everything["total"], everything["not_queued_total"]) == (1, 0)
    waiting = api.get("/api/v1/wanted/missing", params={"not_queued": True}).json()
    assert (waiting["total"], waiting["records"]) == (0, [])


def test_file_cutoff_tier_colors_the_quality(api: TestClient) -> None:
    """Mastarr: a file's quality against its profile's cutoff (Bluray-1080p for HD-1080p): a WEB-DL at 1080p is the
    right size from a lesser source ("source"), a 720p file is too small ("resolution"), the cutoff itself "met"."""
    root = root_of(api)
    write_video(root / "Heat (1995)" / "Heat.1995.1080p.WEB-DL.x264-GRP.mkv")
    body = [{"tmdb_id": 949, "quality_profile_id": profile_id("HD-1080p"), "root_folder_path": str(root), "path": str(root / "Heat (1995)")}]
    movie = api.post("/api/v1/movie/import", json=body).json()["added"][0]
    settle(api)
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["movie_file"]["cutoff_tier"] == "source"
    for name, tier in [("Heat.1995.720p.BluRay.x264-GRP.mkv", "resolution"), ("Heat.1995.1080p.BluRay.x264-GRP.mkv", "met")]:
        for old in (root / "Heat (1995)").glob("*.mkv"):
            old.unlink()
        write_video(root / "Heat (1995)" / name)
        api.post("/api/v1/command", json={"name": "refresh_movie", "movie_ids": [movie["id"]]})
        settle(api)
        assert api.get(f"/api/v1/movie/{movie['id']}").json()["movie_file"]["cutoff_tier"] == tier, name
