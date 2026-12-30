"""Plex (phase 11): linking the admin's account with the PIN flow, server discovery, libraries, the full and
recently-added availability scans (Seerr's PlexScanner), availability from the library, and the partial library update
after imports (Radarr/Sonarr's Plex Media Server connection)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import availability, library_hooks
from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.metadata import tmdb
from mastarr.models import MediaRow, MediaStatus, User
from mastarr.plex import plextv, scanner, server
from mastarr.plex import service as plex
from mastarr.settings.sections import PlexPathMapping

from ..metadata.fake_tmdb import V3_KEY, FakeTmdb
from .fakes import LAN, OWNER_TOKEN, FakePlexServer, FakePlexTv

LAN_URL = f"http://{LAN}:32400"


@pytest.fixture
def fakes(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[FakePlexTv, FakePlexServer]]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(FakeTmdb()))
    tv, pms = FakePlexTv(), FakePlexServer()
    monkeypatch.setattr(plextv, "transport", httpx.MockTransport(tv))
    monkeypatch.setattr(server, "transport", httpx.MockTransport(pms))
    monkeypatch.setattr(scanner, "status", scanner.ScanStatus())
    monkeypatch.setattr(plex, "last_error", None)

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(scanner, "sleep", no_sleep)
    yield tv, pms


@pytest.fixture
def linked(admin_client: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> TestClient:
    tv, _ = fakes
    pin = admin_client.post("/api/v1/plex/link", json={}).json()
    tv.pin_token = OWNER_TOKEN
    assert admin_client.get(f"/api/v1/plex/link/{pin['id']}").json()["linked"] is True
    return admin_client


@pytest.fixture
def configured(linked: TestClient) -> TestClient:
    r = linked.post("/api/v1/plex/server", json={"server_url": LAN_URL})
    assert r.status_code == 200, r.text
    for library in ("1", "2"):
        assert linked.put(f"/api/v1/plex/libraries/{library}", json={"enabled": True}).status_code == 200
    return linked


def wait_for_scan(client: TestClient, timeout: float = 20) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        status = client.get("/api/v1/plex/scan").json()
        if not status["running"] and status["finished"]:
            return status
        if time.monotonic() > deadline:
            raise AssertionError(f"Scan still running: {status}")
        time.sleep(0.05)


def media(tmdb_id: int, media_type: str) -> dict[str, Any] | None:
    with session_scope() as db:
        return availability.resource(availability.get(db, tmdb_id, media_type))


def test_pin_link_flow(admin_client: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> None:
    tv, _ = fakes
    pin = admin_client.post("/api/v1/plex/link", json={}).json()
    assert pin["id"] == 42 and pin["code"] == "pin-code-42"
    split = urlsplit(pin["auth_url"])
    assert split.netloc == "app.plex.tv"
    params = parse_qs(split.fragment.split("?", 1)[1])
    assert params["code"] == ["pin-code-42"] and params["context[device][product]"] == ["Mastarr"]
    client_id = params["clientID"][0]
    assert client_id and admin_client.get("/api/v1/plex/link/42").json() == {"linked": False}

    tv.pin_token = OWNER_TOKEN
    assert admin_client.get("/api/v1/plex/link/42").json() == {"linked": True, "username": "owner"}
    body = admin_client.get("/api/v1/plex/settings").json()
    assert body["account"]["username"] == "owner" and "client_id" not in body
    with session_scope() as db:
        user = db.query(User).filter_by(username="admin").one()
        assert user.plex_id == 1001 and user.plex_token and OWNER_TOKEN not in user.plex_token  # encrypted at rest
    # every plex.tv call carries the same client identifier
    assert {r.headers["X-Plex-Client-Identifier"] for r in tv.requests} == {client_id}
    # the pin is used up
    assert admin_client.get("/api/v1/plex/link/42").status_code == 400

    admin_client.delete("/api/v1/plex/link")
    assert admin_client.get("/api/v1/plex/settings").json()["account"] is None


def test_expired_pin(admin_client: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> None:
    tv, _ = fakes
    admin_client.post("/api/v1/plex/link", json={})
    tv.pin_expired = True
    r = admin_client.get("/api/v1/plex/link/42")
    assert r.status_code == 400 and "expired" in r.json()["detail"]


def test_servers_and_selection(linked: TestClient) -> None:
    servers = linked.get("/api/v1/plex/servers").json()
    assert [s["name"] for s in servers] == ["Home Server"]  # players and other devices are left out
    connections = {c["url"]: c["status"] for c in servers[0]["connections"]}
    # Seerr tests the address over HTTP and the plex.direct name over HTTPS
    assert connections[LAN_URL] == 200
    assert connections["https://192-168-1-10.abc.plex.direct:32400"] == 500
    assert connections["http://203.0.113.5:32400"] == 500

    assert linked.post("/api/v1/plex/server", json={"server_url": "http://unreachable:32400"}).status_code == 502
    body = linked.post("/api/v1/plex/server", json={"server_url": LAN_URL}).json()
    assert (body["name"], body["machine_id"], body["url"]) == ("Home Server", "machine-1", LAN_URL)
    # movie and show sections with an agent, none enabled yet
    assert [(lib["id"], lib["type"], lib["enabled"]) for lib in body["libraries"]] == [("1", "movie", False), ("2", "show", False)]
    # the override wins over the chosen connection
    body = linked.post("/api/v1/plex/server", json={"url_override": f"{LAN_URL}/"}).json()
    assert body["url"] == LAN_URL and body["server_url"] == LAN_URL


def test_full_scan_marks_titles_available(configured: TestClient) -> None:
    configured.post("/api/v1/plex/scan", json={"recent": False})
    status = wait_for_scan(configured)
    assert (status["processed"], status["failed"]) == (3, 1)  # the home movie has no ids
    heat = media(949, "movie")
    assert heat is not None and heat["status"] == "available" and heat["rating_key"] == "101"
    assert media(680, "movie")["status"] == "available"  # legacy TMDB agent guid
    show = media(1396, "tv")
    assert show is not None and show["status"] == "partially_available"
    assert {s["season_number"]: s["status"] for s in show["seasons"]} == {1: "available", 2: "partially_available"}
    with session_scope() as db:
        assert db.query(MediaRow).filter_by(tmdb_id=1396).one().tvdb_id == 81189


def test_recently_added_scan(configured: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> None:
    _, pms = fakes
    configured.post("/api/v1/plex/scan", json={"recent": True})
    wait_for_scan(configured)
    # without a previous scan only the last hour counts: nothing was added that recently
    assert media(949, "movie") is None
    libraries = configured.get("/api/v1/plex/settings").json()["libraries"]
    assert all(lib["last_scan"] for lib in libraries)

    pms.movies[0]["addedAt"] = int(time.time())
    pms.show["addedAt"] = int(time.time())
    pms.seasons[2] = 13
    configured.post("/api/v1/plex/scan", json={"recent": True})
    wait_for_scan(configured)
    assert media(949, "movie")["status"] == "available"
    show = media(1396, "tv")
    assert show["status"] == "available"
    # the show's episodes were bundled: its metadata was read once
    assert sum(1 for r in pms.requests if r.url.path == "/library/metadata/201") == 1


def test_scan_requires_configuration(admin_client: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> None:
    assert admin_client.post("/api/v1/plex/scan", json={}).status_code == 409
    assert admin_client.get("/api/v1/plex/servers").status_code == 409


def test_availability_rules() -> None:
    """BaseScanner.processMovie/processShow status rules."""
    from mastarr.availability import ProcessableSeason, process_movie, process_show

    S = MediaStatus
    with session_scope() as db:
        assert process_movie(db, 1, processing=False, has_file=False) is None
        row = process_movie(db, 1, processing=True, has_file=False)
        assert row is not None and row.status == S.PROCESSING
        assert process_movie(db, 1, has_file=True).status == S.AVAILABLE
        # available stays available
        assert process_movie(db, 1, processing=False, has_file=False).status == S.AVAILABLE
        # an abandoned processing title goes back to unknown
        process_movie(db, 2, processing=True, has_file=False)
        assert process_movie(db, 2, processing=False, has_file=False).status == S.UNKNOWN

        show = process_show(db, 10, 100, [ProcessableSeason(1, 0, 10, processing=True), ProcessableSeason(2, 0, 0)])
        assert show.status == S.PROCESSING and [s.status for s in show.seasons] == [S.PROCESSING, S.UNKNOWN]
        show = process_show(db, 10, 100, [ProcessableSeason(1, 10, 10), ProcessableSeason(2, 3, 0)])
        # season 2 is empty on TMDB, so it can't be promoted and doesn't hold back the rollup
        assert [s.status for s in show.seasons] == [S.AVAILABLE, S.UNKNOWN] and show.status == S.AVAILABLE


def test_partial_update_after_import(configured: TestClient, fakes: tuple[FakePlexTv, FakePlexServer], tmp_path: Path) -> None:
    _, pms = fakes
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    assert configured.post("/api/v1/rootfolder", json={"path": str(root), "media_type": "movie"}).status_code == 201
    configured.put("/api/v1/plex/settings", json={"path_mappings": [{"source": str(root), "target": "/plex/movies"}]})

    with session_scope() as db:
        plex.queue_update(db, "movie", str(root / "Heat (1995)"))
    settle(configured)
    assert pms.refreshed == [("1", "/plex/movies/Heat (1995)")]

    # without a matching location every movie section's folders are scanned (Sonarr's fallback)
    pms.refreshed.clear()
    configured.put("/api/v1/plex/settings", json={"path_mappings": []})
    with session_scope() as db:
        plex.queue_update(db, "movie", str(root / "Heat (1995)"))
    settle(configured)
    assert pms.refreshed == [("1", "/plex/movies/Heat (1995)"), ("3", "/plex/home/Heat (1995)")]

    # turned off: nothing is sent
    pms.refreshed.clear()
    configured.put("/api/v1/plex/settings", json={"update_library": False})
    with session_scope() as db:
        plex.queue_update(db, "movie", str(root / "Heat (1995)"))
    settle(configured)
    assert pms.refreshed == []


def test_moved_folders_are_scanned_in_one_update(configured: TestClient, fakes: tuple[FakePlexTv, FakePlexServer], tmp_path: Path) -> None:
    """Radarr's PlexServer.ProcessQueue: several titles in one update, the sections read once."""
    _, pms = fakes
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    assert configured.post("/api/v1/rootfolder", json={"path": str(root), "media_type": "movie"}).status_code == 201
    configured.put("/api/v1/plex/settings", json={"path_mappings": [{"source": str(root), "target": "/plex/movies"}]})
    settle(configured)

    def updates() -> list[dict[str, Any]]:
        return [c for c in configured.get("/api/v1/command").json() if c["name"] == plex.UPDATE_LIBRARY_COMMAND]

    before = {c["id"] for c in updates()}
    with session_scope() as db:
        library_hooks.moved(db, "movie", [str(root / "Heat (1995)"), str(root / "Alien (1979)")])
    settle(configured)
    new = [c for c in updates() if c["id"] not in before]
    assert len(new) == 1 and new[0]["message"] == "Plex is scanning 2 folders"
    assert pms.refreshed == [("1", "/plex/movies/Heat (1995)"), ("1", "/plex/movies/Alien (1979)")]


def test_update_targets_with_windows_locations() -> None:
    from mastarr.plex.server import PlexSection

    sections = [PlexSection("2", "TV", "show", "agent", ["D:\\Plex\\TV\\", "/mnt/other"])]
    with session_scope() as db:
        targets = plex.update_targets(db, "tv", "/data/media/tv/Breaking Bad", sections, [PlexPathMapping(source="/data/media/tv", target="D:\\Plex\\TV")])
    assert targets == [("2", "D:\\Plex\\TV\\Breaking Bad")]


def test_plex_health_check(configured: TestClient, fakes: tuple[FakePlexTv, FakePlexServer]) -> None:
    _, pms = fakes
    assert not [c for c in configured.post("/api/v1/system/health/check").json() if c["source"] == "PlexCheck"]
    configured.post("/api/v1/plex/server", json={"url_override": "http://gone:32400"})
    plex.last_error = "Unable to connect to Plex Media Server"
    checks = [c for c in configured.post("/api/v1/system/health/check").json() if c["source"] == "PlexCheck"]
    assert checks and checks[0]["type"] == "error"


def settle(client: TestClient, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while any(c["status"] in ("queued", "started") for c in client.get("/api/v1/command").json()):
        if time.monotonic() > deadline:
            raise AssertionError("Commands still running")
        time.sleep(0.05)


# -- Sonarr NotificationTests/Plex/PlexServerServiceFixture ------------------------------------------------------------


@pytest.fixture
def tv_root(client: TestClient, tmp_path: Path) -> Path:
    from mastarr.models import RootFolderRow

    root = tmp_path / "Test" / "TV"
    with session_scope() as db:
        db.add(RootFolderRow(path=str(root), media_type="tv"))
    return root


def _section(section_id: str, *locations: str) -> Any:
    from mastarr.plex.server import PlexSection

    return PlexSection(section_id, f"TV {section_id}", "show", "tv.plex.agents.series", list(locations))


def _updated(root: Path, *sections: Any) -> list[str]:
    with session_scope() as db:
        return [section_id for section_id, _ in plex.update_targets(db, "tv", str(root / "Series Title"), list(sections), [])]


def test_updates_all_sections_matching_the_series_path(tv_root: Path) -> None:
    assert _updated(tv_root, _section("1", str(tv_root)), _section("2", str(tv_root))) == ["1", "2"]


def test_updates_only_the_matching_section_when_a_single_section_matches(tv_root: Path) -> None:
    assert _updated(tv_root, _section("1", str(tv_root)), _section("2", str(tv_root.parent / "OtherTv"))) == ["1"]


def test_updates_a_section_once_when_multiple_locations_match(tv_root: Path) -> None:
    assert _updated(tv_root, _section("1", str(tv_root), str(tv_root))) == ["1"]


def test_falls_back_to_updating_every_section_when_none_match(tv_root: Path) -> None:
    assert _updated(tv_root, _section("1", str(tv_root.parent / "OtherTv")), _section("2", str(tv_root.parent / "OtherTv2"))) == ["1", "2"]
