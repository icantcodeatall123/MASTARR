"""Collections (Mastarr's addition): the collections of the movies in the library with what's missing from them,
popular ones you have none of, and one collection's movies with their library status."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.core.config import get_env
from mastarr.metadata import collections, tmdb

from ..metadata.fake_tmdb import HEAT, V3_KEY, FakeTmdb


def movie(tmdb_id: int, title: str, released: str, collection: tuple[int, str] | None) -> dict[str, Any]:
    return {
        **HEAT,
        "id": tmdb_id,
        "imdb_id": f"tt{tmdb_id:07d}",
        "external_ids": {"imdb_id": f"tt{tmdb_id:07d}"},
        "title": title,
        "original_title": title,
        "release_date": released,
        "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "PG", "type": 4, "release_date": f"{released}T00:00:00.000Z"}]}]},
        "belongs_to_collection": {"id": collection[0], "name": collection[1], "poster_path": "/c.jpg"} if collection else None,
    }


JAWS = movie(578, "Jaws", "1975-06-20", (2366, "Jaws Collection"))
JAWS_2 = movie(579, "Jaws 2", "1978-06-16", (2366, "Jaws Collection"))
JAWS_NEXT = movie(9_000_001, "Jaws Returns", "2999-01-01", (2366, "Jaws Collection"))
POTTER = movie(671, "Harry Potter and the Philosopher's Stone", "2001-11-16", (1241, "Harry Potter Collection"))
POTTER_2 = movie(672, "Harry Potter and the Chamber of Secrets", "2002-11-13", (1241, "Harry Potter Collection"))


def part(m: dict[str, Any], votes: int = 20_000, rating: float = 7.6) -> dict[str, Any]:
    return {**{k: m[k] for k in ("id", "title", "original_title", "release_date", "poster_path", "overview")}, "vote_average": rating, "vote_count": votes}


@pytest.fixture
def server(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTmdb]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    collections.reset()
    fake = FakeTmdb()
    fake.movies.update({m["id"]: m for m in (JAWS, JAWS_2, JAWS_NEXT, POTTER, POTTER_2)})
    # out of release order, as TMDB sometimes is
    fake.collections[2366] = {"id": 2366, "name": "Jaws Collection", "overview": "Sharks.", "poster_path": "/jaws.jpg", "parts": [part(JAWS_2), part(JAWS_NEXT), part(JAWS)]}
    fake.collections[1241] = {"id": 1241, "name": "Harry Potter Collection", "poster_path": "/hp.jpg", "parts": [part(POTTER), part(POTTER_2)]}
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake))
    yield fake
    collections.reset()


@pytest.fixture
def api(server: FakeTmdb, admin_client: TestClient, tmp_path: Path) -> TestClient:
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    assert admin_client.post("/api/v1/rootfolder", json={"path": str(root)}).status_code == 201
    profile = next(p["id"] for p in admin_client.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "Any")
    r = admin_client.post("/api/v1/movie", json={"tmdb_id": 578, "quality_profile_id": profile, "root_folder_path": str(root)})
    assert r.status_code == 201, r.text
    return admin_client


def overview(client: TestClient, timeout: float = 10) -> dict[str, Any]:
    """The page once TMDB has answered (the first call starts the background fetches)."""
    deadline = time.monotonic() + timeout
    while True:
        data = client.get("/api/v1/collections").json()
        if not data["loading"] and data["popular"] is not None:
            return data
        assert time.monotonic() < deadline, data
        time.sleep(0.05)


def test_library_collections_list_straight_away_then_fill_in(api: TestClient) -> None:
    r = api.get("/api/v1/collections")
    assert r.status_code == 200, r.text
    first = r.json()
    assert [(c["tmdb_id"], c["title"], c["in_library"]) for c in first["library"]] == [(2366, "Jaws Collection", 1)]

    data = overview(api)
    assert data["error"] is None
    (jaws,) = data["library"]
    # Jaws 2 is out and missing; the one still to come doesn't count as missing
    assert jaws == {"tmdb_id": 2366, "title": "Jaws Collection", "poster_path": "/jaws.jpg", "total": 3, "in_library": 1, "missing": 1, "monitored": False, "loading": False}
    # worth starting: the collections of the most-voted and best-rated films, well rated, leaving out the ones you've started
    assert [(c["tmdb_id"], c["in_library"], c["missing"]) for c in data["popular"]] == [(1241, 0, 2)]


def test_weak_collections_are_not_suggested() -> None:
    def value(*parts: tuple[float, int, str]) -> dict[str, Any]:
        return {"parts": [{"vote_average": r, "vote_count": v, "release_date": d} for r, v, d in parts]}

    assert collections.quality(value((8.0, 30_000, "2001-01-01"), (7.8, 25_000, "2004-01-01"))) >= collections.GOOD
    assert collections.quality(value((5.5, 30_000, "2001-01-01"), (5.9, 25_000, "2004-01-01"))) < collections.GOOD  # weak sequels
    assert collections.quality(value((9.0, 40, "2001-01-01"), (9.0, 30, "2004-01-01"))) < collections.GOOD  # few votes: not trusted yet
    assert collections.quality(value((8.0, 30_000, "2001-01-01"), (8.0, 0, "2999-01-01"))) is None  # one film out


def test_one_collection_with_library_status(api: TestClient) -> None:
    r = api.get("/api/v1/collections/2366")
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["title"], data["total"], data["in_library"], data["missing"]) == ("Jaws Collection", 3, 1, 1)
    assert [p["title"] for p in data["parts"]] == ["Jaws", "Jaws 2", "Jaws Returns"]  # in release order
    jaws, jaws_2, returns = data["parts"]
    assert jaws["library"]["has_file"] is False and jaws["library"]["monitored"] is True
    assert jaws_2["library"] is None and jaws_2["released"] is True and jaws_2["year"] == 1978
    assert returns["library"] is None and returns["released"] is False

    # adding the missing one fills the gap
    profile = next(p["id"] for p in api.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "Any")
    root = api.get("/api/v1/rootfolder").json()[0]["path"]
    assert api.post("/api/v1/movie", json={"tmdb_id": 579, "quality_profile_id": profile, "root_folder_path": root}).status_code == 201
    assert api.get("/api/v1/collections/2366").json()["missing"] == 0
    assert overview(api)["library"][0]["in_library"] == 2


def test_unknown_collection_and_tmdb_failures(api: TestClient, server: FakeTmdb) -> None:
    assert api.get("/api/v1/collections/999").status_code == 404
    server.key = "another-key"  # TMDB now refuses the configured key
    data = overview(api)
    assert data["error"] and "API key" in data["error"]
    assert data["popular"] == []
    # what the library knows still shows
    assert [(c["tmdb_id"], c["in_library"], c["total"], c["loading"]) for c in data["library"]] == [(2366, 1, None, False)]


# -- monitored collections (Radarr RefreshCollectionService.SyncCollectionMovies) ------------------------------------


def settle(client: TestClient, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while any(c["status"] in ("queued", "started") for c in client.get("/api/v1/command").json()):
        assert time.monotonic() < deadline, "commands still running"
        time.sleep(0.05)


def monitor(client: TestClient, collection_id: int = 2366, **changes: Any) -> Any:
    profile = next(p["id"] for p in client.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "HD-1080p")
    body = {
        "title": "Jaws Collection",
        "monitored": True,
        "quality_profile_id": profile,
        "root_folder_path": client.get("/api/v1/rootfolder").json()[0]["path"],
        "minimum_availability": "inCinemas",
        "search_on_add": False,
        "tags": [],
        **changes,
    }
    r = client.put(f"/api/v1/collections/{collection_id}", json=body)
    settle(client)
    return r


def library(client: TestClient) -> dict[int, dict[str, Any]]:
    return {m["tmdb_id"]: m for m in client.get("/api/v1/movie").json()}


def test_monitoring_a_collection_adds_its_movies_once_they_are_out(api: TestClient) -> None:
    r = monitor(api)
    assert r.status_code == 200, r.text
    assert (r.json()["monitored"], r.json()["minimum_availability"], r.json()["excluded"]) == (True, "inCinemas", [])
    movies = library(api)
    # Jaws 2 is out, so it's added with the collection's options; Jaws Returns isn't out yet
    assert set(movies) == {578, 579}
    jaws_2 = movies[579]
    assert (jaws_2["monitored"], jaws_2["minimum_availability"], jaws_2["root_folder_path"]) == (True, "inCinemas", api.get("/api/v1/rootfolder").json()[0]["path"])
    assert jaws_2["quality_profile_id"] == next(p["id"] for p in api.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "HD-1080p")
    detail = api.get("/api/v1/collections/2366").json()
    assert (detail["settings"]["monitored"], detail["missing"], detail["settings"]["last_sync"] is not None) == (True, 0, True)
    assert overview(api)["library"][0]["monitored"] is True


def test_new_movies_are_added_by_the_scheduled_run_with_an_alert(api: TestClient, server: FakeTmdb) -> None:
    monitor(api)
    jaws_3 = movie(17692, "Jaws 3-D", "1983-07-22", (2366, "Jaws Collection"))
    server.movies[17692] = jaws_3
    server.collections[2366]["parts"].append(part(jaws_3))
    collections.reset()  # TMDB's list is kept for a while; the next run sees the new one
    tmdb.clear_cache()
    from mastarr.movies import collections as monitoring

    asyncio.run(monitoring.sync({"scheduled": True}))
    settle(api)
    assert 17692 in library(api)
    alerts = [n for n in api.get("/api/v1/notifications").json() if n["kind"] == "collections"]
    assert [(a["title"], "Jaws 3-D (1983)" in a["body"]) for a in alerts] == [("Added movies from your collections", True)]


def test_a_movie_you_delete_is_not_added_back_until_you_add_it(api: TestClient) -> None:
    monitor(api)
    jaws_2 = library(api)[579]
    assert api.delete(f"/api/v1/movie/{jaws_2['id']}").status_code in (200, 204)
    detail = api.get("/api/v1/collections/2366").json()
    assert (detail["settings"]["excluded"], detail["missing"]) == ([579], 0)
    assert next(p for p in detail["parts"] if p["tmdb_id"] == 579)["excluded"] is True
    assert api.post("/api/v1/command", json={"name": "refresh_collections"}).status_code == 201
    settle(api)
    assert 579 not in library(api)
    # adding it yourself takes it off the list
    profile = next(p["id"] for p in api.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "Any")
    root = api.get("/api/v1/rootfolder").json()[0]["path"]
    assert api.post("/api/v1/movie", json={"tmdb_id": 579, "quality_profile_id": profile, "root_folder_path": root}).status_code == 201
    assert api.get("/api/v1/collections/2366").json()["settings"]["excluded"] == []


def test_unticked_movies_and_unmonitored_collections_are_left_alone(api: TestClient) -> None:
    assert monitor(api, excluded=[579]).status_code == 200
    assert set(library(api)) == {578}
    r = monitor(api, monitored=False, excluded=[])
    assert r.json()["monitored"] is False
    assert set(library(api)) == {578}  # not monitored: nothing is added
    assert monitor(api, 1241, title="Harry Potter Collection", monitored=False).status_code == 200
    assert [c["tmdb_id"] for c in overview(api)["library"] if c["monitored"]] == []


def test_a_monitored_collection_needs_a_root_folder_and_a_movie_profile(api: TestClient) -> None:
    r = monitor(api, root_folder_path="")
    assert r.status_code == 422 and r.json()["detail"][0]["field"] == "root_folder_path"
    r = monitor(api, root_folder_path="C:/somewhere/else")
    assert r.status_code == 422 and r.json()["detail"][0]["message"] == "Root folder does not exist"
    tv_profile = api.get("/api/v1/qualityprofile?media_type=tv").json()[0]["id"]
    assert monitor(api, quality_profile_id=tv_profile).status_code == 422
    assert monitor(api, quality_profile_id=None).json()["quality_profile_id"] is None  # added without one: managed by hand
    assert library(api)[579]["quality_profile_id"] is None


def test_its_profile_is_in_use_and_switches_with_the_others(api: TestClient) -> None:
    monitor(api)
    profiles = {p["name"]: p["id"] for p in api.get("/api/v1/qualityprofile?media_type=movie").json()}
    usage = api.get(f"/api/v1/qualityprofile/{profiles['HD-1080p']}/usage").json()
    assert (usage["collections"], usage["movies"]) == (1, 1)
    assert api.delete(f"/api/v1/qualityprofile/{profiles['HD-1080p']}").status_code == 400
    assert api.delete(f"/api/v1/qualityprofile/{profiles['HD-1080p']}?replacement_id={profiles['Any']}").status_code == 204
    assert api.get("/api/v1/collections/2366").json()["settings"]["quality_profile_id"] == profiles["Any"]


def test_a_missing_root_folder_is_a_health_error(api: TestClient, tmp_path: Path) -> None:
    from mastarr.db import session_scope
    from mastarr.movies.collections import collection_root_folder_check

    monitor(api)
    root = Path(api.get("/api/v1/rootfolder").json()[0]["path"])
    with session_scope() as db:
        assert collection_root_folder_check(db) == []
    root.rename(tmp_path / "moved")
    try:
        with session_scope() as db:
            [result] = collection_root_folder_check(db)
        assert result.message == f"Missing root folder for movie collection: {root} (Jaws Collection)"
    finally:
        (tmp_path / "moved").rename(root)
