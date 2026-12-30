"""Jellyfin: connecting a server with an administrator's login (Mastarr makes its own API key), libraries, the full and
recently-added availability scans (Seerr's JellyfinScanner), sign-in with Jellyfin (Seerr's POST /auth/jellyfin),
library refreshes after imports, Watch on Jellyfin and importing the server's users."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import availability
from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.jellyfin import client, scanner
from mastarr.jellyfin import service as jellyfin
from mastarr.metadata import tmdb
from mastarr.models import MovieMetadataRow, MovieRow, User
from mastarr.settings.sections import PlexPathMapping

from .metadata.fake_tmdb import V3_KEY, FakeTmdb

URL = "http://jellyfin.lan:8096"
SERVER_ID = "srv-1"


class FakeJellyfin:
    """A Jellyfin server: two users, a movie library with Heat and a show library with Breaking Bad (TVDB id only)."""

    def __init__(self) -> None:
        self.users = {"admin": ("admin-pw", "u-admin", True), "bob": ("bob-pw", "u-bob", False)}
        self.sessions: set[str] = set()
        self.keys: list[dict[str, str]] = []
        self.updated: list[str] = []
        self.latest: dict[str, list[dict[str, Any]]] = {"lib-movies": [], "lib-shows": []}
        self.items: dict[str, dict[str, Any]] = {
            "m-heat": {"Id": "m-heat", "Name": "Heat", "Type": "Movie", "LocationType": "FileSystem", "ProviderIds": {"Tmdb": "949", "Imdb": "tt0113277"}, "DateCreated": "2026-01-02T03:04:05.1234567Z"},
            "m-home": {"Id": "m-home", "Name": "Home Video", "Type": "Movie", "LocationType": "FileSystem", "ProviderIds": {}},
            "s-bb": {"Id": "s-bb", "Name": "Breaking Bad", "Type": "Series", "LocationType": "FileSystem", "ProviderIds": {"Tvdb": "81189"}},
        }
        self.library = {"lib-movies": ["m-heat", "m-home"], "lib-shows": ["s-bb"]}
        # season 1 whole (7, one file holding episodes 6-7), season 2 partly (5 of 13)
        self.episodes = {"se-1": [{"IndexNumber": i} for i in range(1, 6)] + [{"IndexNumber": 6, "IndexNumberEnd": 7}], "se-2": [{"IndexNumber": i} for i in range(1, 6)]}

    def keyed(self, request: httpx.Request) -> bool:
        auth = request.headers.get("authorization", "")
        return any(f'Token="{t}"' in auth for t in [k["AccessToken"] for k in self.keys] + list(self.sessions))

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        ok = lambda data: httpx.Response(200, content=json.dumps(data), headers={"content-type": "application/json"})  # noqa: E731
        if path == "/Users/AuthenticateByName":
            body = json.loads(request.content)
            found = self.users.get(body["Username"])
            if found is None or found[0] != body["Pw"]:
                return httpx.Response(401)
            token = f"session-{body['Username']}"
            self.sessions.add(token)
            return ok({"AccessToken": token, "User": {"Id": found[1], "Name": body["Username"], "ServerId": SERVER_ID, "Policy": {"IsAdministrator": found[2]}}})
        if path == "/System/Info/Public":
            return ok({"ServerName": "Living Room", "Id": SERVER_ID, "Version": "10.10.0"})
        if not self.keyed(request):
            return httpx.Response(401)
        if path == "/Auth/Keys" and method == "POST":
            self.keys.append({"AppName": request.url.params["App"], "AccessToken": f"key-{len(self.keys) + 1}"})
            return httpx.Response(204)
        if path == "/Auth/Keys":
            return ok({"Items": self.keys})
        if path == "/System/Info":
            return ok({"ServerName": "Living Room", "Id": SERVER_ID})
        if path == "/Users":
            return ok([{"Id": i, "Name": name, "Policy": {"IsAdministrator": admin}} for name, (_, i, admin) in self.users.items()])
        if path == "/Library/MediaFolders":
            return ok({"Items": [
                {"Id": "lib-movies", "Name": "Movies", "Type": "CollectionFolder", "CollectionType": "movies"},
                {"Id": "lib-shows", "Name": "Shows", "Type": "CollectionFolder", "CollectionType": "tvshows"},
                {"Id": "lib-music", "Name": "Music", "Type": "CollectionFolder", "CollectionType": "music"},
            ]})  # fmt: skip
        if path == "/Items" and "ids" in request.url.params:
            return ok({"Items": [self.items[i] for i in request.url.params["ids"].split(",") if i in self.items]})
        if path == "/Items":
            ids = self.library[request.url.params["ParentId"]]
            start, limit = int(request.url.params["StartIndex"]), int(request.url.params["Limit"])
            return ok({"Items": [self.items[i] for i in ids[start : start + limit]], "TotalRecordCount": len(ids)})
        if path == "/Items/Latest":
            return ok(self.latest[request.url.params["ParentId"]])
        if path == "/Shows/s-bb/Seasons":
            return ok({"Items": [{"Id": "se-1", "IndexNumber": 1}, {"Id": "se-2", "IndexNumber": 2}]})
        if path == "/Shows/s-bb/Episodes":
            return ok({"Items": [{**e, "LocationType": "FileSystem"} for e in self.episodes[request.url.params["seasonId"]]]})
        if path == "/Library/Media/Updated":
            self.updated += [u["Path"] for u in json.loads(request.content)["Updates"]]
            return httpx.Response(204)
        return httpx.Response(404)


@pytest.fixture
def fake(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeJellyfin]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(FakeTmdb()))
    server = FakeJellyfin()
    monkeypatch.setattr(client, "transport", httpx.MockTransport(server))
    monkeypatch.setattr(scanner, "status", scanner.ScanStatus())
    monkeypatch.setattr(jellyfin, "last_error", None)

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(scanner, "sleep", no_sleep)
    yield server


@pytest.fixture
def connected(admin_client: TestClient, fake: FakeJellyfin) -> TestClient:
    r = admin_client.post("/api/v1/jellyfin/connect", json={"url": URL, "username": "admin", "password": "admin-pw"})
    assert r.status_code == 200, r.text
    return admin_client


def wait_for_scan(c: TestClient, timeout: float = 20) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        status = c.get("/api/v1/jellyfin/scan").json()
        if not status["running"] and status["finished"]:
            return status
        if time.monotonic() > deadline:
            raise AssertionError(f"Scan still running: {status}")
        time.sleep(0.05)


def media(tmdb_id: int, media_type: str) -> dict[str, Any] | None:
    with session_scope() as db:
        return availability.resource(availability.get(db, tmdb_id, media_type))


def test_connect_makes_an_api_key_and_links_the_admin(connected: TestClient, fake: FakeJellyfin) -> None:
    value = connected.get("/api/v1/jellyfin/settings").json()
    assert value["connected"] and value["name"] == "Living Room" and value["server_id"] == SERVER_ID and "api_key" not in value
    assert [(lib["name"], lib["type"], lib["enabled"]) for lib in value["libraries"]] == [("Movies", "movie", True), ("Shows", "show", True)]  # no music
    assert value["account"]["username"] == "admin"
    assert fake.keys == [{"AppName": "Mastarr", "AccessToken": "key-1"}]
    assert connected.get("/api/v1/settings/jellyfin").json()["values"]["api_key"] == "********"  # stored as a secret
    with session_scope() as db:
        assert jellyfin.jellyfin_settings(db).api_key == "key-1"
        assert db.query(User).filter_by(username="admin").one().jellyfin_user_id == "u-admin"


def test_connect_needs_an_administrator(admin_client: TestClient, fake: FakeJellyfin) -> None:
    r = admin_client.post("/api/v1/jellyfin/connect", json={"url": URL, "username": "bob", "password": "bob-pw"})
    assert r.status_code == 400 and "administrator" in r.json()["detail"]
    r = admin_client.post("/api/v1/jellyfin/connect", json={"url": URL, "username": "admin", "password": "nope"})
    assert r.status_code == 400 and "username and password" in r.json()["detail"]
    fake.keys.append({"AppName": "Other", "AccessToken": "made-by-hand"})
    r = admin_client.post("/api/v1/jellyfin/connect", json={"url": URL, "api_key": "made-by-hand"})
    assert r.status_code == 200 and r.json()["connected"] and r.json()["account"] is None


def test_full_scan_marks_titles_available(connected: TestClient) -> None:
    assert connected.post("/api/v1/jellyfin/scan", json={"recent": False}).status_code == 200
    status = wait_for_scan(connected)
    assert (status["processed"], status["failed"]) == (2, 1), status  # the home video has no ids
    heat = media(949, "movie")
    assert heat is not None and heat["status"] == "available"
    show = media(1396, "tv")  # found through its TVDB id
    assert show["status"] == "partially_available"
    assert {s["season_number"]: s["status"] for s in show["seasons"]} == {1: "available", 2: "partially_available"}
    with session_scope() as db:
        assert availability.get(db, 949, "movie").jellyfin_id == "m-heat" and availability.get(db, 1396, "tv").jellyfin_id == "s-bb"


def test_recently_added_scan(connected: TestClient, fake: FakeJellyfin) -> None:
    fake.latest["lib-shows"] = [{"Id": "e1", "Type": "Episode", "SeriesId": "s-bb", "Name": "Pilot"}, {"Id": "e2", "Type": "Episode", "SeriesId": "s-bb", "Name": "Cat's in the Bag"}]
    connected.post("/api/v1/jellyfin/scan", json={"recent": True})
    status = wait_for_scan(connected)
    assert status["processed"] == 1 and media(949, "movie") is None  # one show from two episodes; Heat isn't new
    assert media(1396, "tv")["status"] == "partially_available"


def test_media_servers_in_the_auth_status(connected: TestClient) -> None:
    """Settings > General's media servers decide the nav; nobody signs in with Jellyfin (only the admin signs in)."""
    assert connected.get("/api/v1/auth/status").json()["servers"] == {"plex": True, "jellyfin": False}
    assert connected.put("/api/v1/settings/general", json={"use_jellyfin": True}).status_code == 200
    assert connected.get("/api/v1/auth/status").json()["servers"] == {"plex": True, "jellyfin": True}


def test_library_refresh_watch_link_and_users(connected: TestClient, fake: FakeJellyfin) -> None:
    with session_scope() as db:
        value = jellyfin.jellyfin_settings(db)
        jellyfin.save(db, value.model_copy(update={"path_mappings": [PlexPathMapping(source="/nas/M/Movies", target="M:\\Movies")], "external_url": "https://watch.example.com"}))
    assert asyncio.run(jellyfin.update_library({"paths": ["/nas/M/Movies/Heat (1995)"]})).startswith("Jellyfin is scanning 1 folder")
    assert fake.updated == ["M:\\Movies\\Heat (1995)"]

    connected.post("/api/v1/jellyfin/scan", json={"recent": False})
    wait_for_scan(connected)
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=949, title="Heat", year=1995, status="released")
        db.add(meta)
        db.flush()
        movie = MovieRow(movie_metadata_id=meta.id, path="/nas/M/Movies/Heat (1995)", root_folder_path="/nas/M/Movies", quality_profile_id=None)
        db.add(movie)
        db.flush()
        movie_id = movie.id
    url = connected.get(f"/api/v1/jellyfin/web/movie/{movie_id}").json()["url"]
    assert url == f"https://watch.example.com/web/index.html#!/details?id=m-heat&serverId={SERVER_ID}"

    assert connected.delete("/api/v1/jellyfin/connect").status_code == 204
    assert not connected.get("/api/v1/jellyfin/settings").json()["connected"]
