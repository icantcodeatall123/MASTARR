"""People and studios (mastarr.people): their pages, search by name or IMDb id, and monitoring them so their titles
are added as they come out."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import people
from mastarr.core.config import get_env
from mastarr.metadata import tmdb

from .metadata.fake_tmdb import HEAT, V3_KEY, FakeTmdb


def movie(tmdb_id: int, title: str, released: str, company: int = 1) -> dict[str, Any]:
    return {
        **HEAT,
        "id": tmdb_id,
        "imdb_id": f"tt{tmdb_id:07d}",
        "external_ids": {"imdb_id": f"tt{tmdb_id:07d}"},
        "title": title,
        "original_title": title,
        "release_date": released,
        "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "R", "type": 3, "release_date": f"{released}T00:00:00.000Z"}]}]},
        "production_companies": [{"id": company, "name": "Studio"}],
    }


ALIEN = movie(348, "Alien", "1979-05-25", company=20)
ALIENS = movie(679, "Aliens", "1986-07-18", company=20)
GORILLAS = movie(9000, "Gorillas in the Mist", "1988-09-23")
GHOSTBUSTERS = movie(620, "Ghostbusters", "1984-06-08")
AWARDS = movie(9001, "The Oscars 1987", "1987-03-30")
NEXT = movie(9002, "Untitled Future Film", "2999-01-01", company=20)


def cast(m: dict[str, Any], character: str, **extra: Any) -> dict[str, Any]:
    return {"id": m["id"], "media_type": "movie", "title": m["title"], "release_date": m["release_date"], "character": character, "vote_average": 7.5, "vote_count": 900, "popularity": 10.0, "poster_path": "/p.jpg", **extra}


WEAVER = {
    "id": 10205,
    "name": "Sigourney Weaver",
    "biography": "An American actress.",
    "birthday": "1949-10-08",
    "place_of_birth": "New York City, New York, USA",
    "known_for_department": "Acting",
    "profile_path": "/weaver.jpg",
    "also_known_as": ["Susan Alexandra Weaver"],
    "external_ids": {"imdb_id": "nm0000244"},
    "combined_credits": {
        "cast": [
            cast(ALIEN, "Ellen Ripley"),
            cast(ALIENS, "Ellen Ripley"),
            cast(GORILLAS, "Dian Fossey", vote_average=6.0),
            cast(GHOSTBUSTERS, "Dana Barrett"),
            cast(AWARDS, "Herself"),
            cast(NEXT, "Ripley"),
            {"id": 1396, "media_type": "tv", "name": "Breaking Bad", "first_air_date": "2008-01-20", "character": "Guest", "episode_count": 1, "vote_count": 10, "popularity": 1.0},
        ],
        "crew": [{**cast(ALIENS, ""), "department": "Production", "job": "Producer", "character": None}],
    },
}


@pytest.fixture
def server(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeTmdb]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    fake = FakeTmdb()
    fake.movies.update({m["id"]: m for m in (ALIEN, ALIENS, GORILLAS, GHOSTBUSTERS, AWARDS, NEXT)})
    fake.people[WEAVER["id"]] = WEAVER
    fake.companies[20] = {"id": 20, "name": "20th Century Studios", "logo_path": "/fox.png", "origin_country": "US", "headquarters": "Los Angeles", "description": ""}
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake))
    yield fake


@pytest.fixture
def api(server: FakeTmdb, admin_client: TestClient, tmp_path: Path) -> TestClient:
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    assert admin_client.post("/api/v1/rootfolder", json={"path": str(root)}).status_code == 201
    return admin_client


def settle(client: TestClient, timeout: float = 15) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not any(c["status"] in ("queued", "started") for c in client.get("/api/v1/command").json()):
            return
        time.sleep(0.05)
    raise AssertionError("commands didn't finish")


def options(api: TestClient, **changes: Any) -> dict[str, Any]:
    root = api.get("/api/v1/rootfolder").json()[0]["path"]
    profile = next(p["id"] for p in api.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "Any")
    body = {"name": "Sigourney Weaver", "monitored": True, "departments": ["Acting"], "movies": True, "series": False, "movie_quality_profile_id": profile, "movie_root_folder_path": root, "search_on_add": False}
    return {**body, **changes}


def library(api: TestClient) -> set[str]:
    return {m["title"] for m in api.get("/api/v1/movie").json()}


def test_a_persons_page_merges_their_parts(api: TestClient) -> None:
    page = api.get("/api/v1/people/person/10205").json()
    assert page["name"] == "Sigourney Weaver" and page["imdb_id"] == "nm0000244" and page["departments"] == ["Acting", "Production"]
    credits = {c["title"]: c for c in page["credits"]}
    assert credits["Aliens"]["roles"] == ["Ellen Ripley", "Producer"] and credits["Aliens"]["departments"] == ["Acting", "Production"]
    assert credits["The Oscars 1987"]["appearance"] and not credits["Alien"]["appearance"]
    assert credits["Breaking Bad"]["appearance"]  # one episode: a guest part
    assert [c["title"] for c in page["credits"]][:3] == ["Untitled Future Film", "Breaking Bad", "Gorillas in the Mist"]  # newest first
    assert page["monitor"] is None


def test_search_by_name_or_imdb_id(api: TestClient) -> None:
    found = api.get("/api/v1/people/search", params={"term": "weaver"}).json()
    assert [p["name"] for p in found["people"]] == ["Sigourney Weaver"]
    assert api.get("/api/v1/people/search", params={"term": "nm0000244"}).json()["people"][0]["tmdb_id"] == 10205
    assert api.get("/api/v1/people/search", params={"term": "https://www.imdb.com/name/nm0000244/"}).json()["people"][0]["tmdb_id"] == 10205
    assert [c["name"] for c in api.get("/api/v1/people/search", params={"term": "century"}).json()["companies"]] == ["20th Century Studios"]


def test_monitoring_adds_their_films_but_not_appearances_or_unreleased(api: TestClient) -> None:
    preview = api.post("/api/v1/people/person/10205/preview", json={"departments": ["Acting"]}).json()
    assert preview["to_add"] == 4 and {t["title"] for t in preview["titles"]} == {"Alien", "Aliens", "Gorillas in the Mist", "Ghostbusters"}
    filtered = api.post("/api/v1/people/person/10205/preview", json={"departments": ["Acting"], "min_year": 1985, "min_rating": 7}).json()
    assert {t["title"] for t in filtered["titles"]} == {"Aliens"}

    r = api.put("/api/v1/people/person/10205", json=options(api))
    assert r.status_code == 200, r.text
    settle(api)
    assert library(api) == {"Alien", "Aliens", "Gorillas in the Mist", "Ghostbusters"}
    status = api.get("/api/v1/people").json()[0]
    assert status["added_count"] == 4 and status["last_sync"]

    # a film you delete isn't added again; adding it yourself takes it off that list
    gorillas = next(m for m in api.get("/api/v1/movie").json() if m["title"] == "Gorillas in the Mist")
    assert api.delete(f"/api/v1/movie/{gorillas['id']}").status_code in (200, 204)
    assert api.get("/api/v1/people").json()[0]["excluded"] == ["movie:9000"]
    api.post("/api/v1/people/sync")
    settle(api)
    assert "Gorillas in the Mist" not in library(api)


def test_departments_choose_the_credits(api: TestClient) -> None:
    assert api.put("/api/v1/people/person/10205", json=options(api, departments=["Production"])).status_code == 200
    settle(api)
    assert library(api) == {"Aliens"}


def test_a_studios_films(api: TestClient) -> None:
    page = api.get("/api/v1/people/company/20").json()
    assert page["name"] == "20th Century Studios" and {c["title"] for c in page["credits"]} == {"Alien", "Aliens"}  # not the unreleased one
    assert api.put("/api/v1/people/company/20", json=options(api, name="20th Century Studios")).status_code == 200
    settle(api)
    assert library(api) == {"Alien", "Aliens"}


def test_monitoring_needs_a_root_folder_and_an_admin(api: TestClient, client: TestClient) -> None:
    r = api.put("/api/v1/people/person/10205", json=options(api, movie_root_folder_path=""))
    assert r.status_code == 422 and r.json()["detail"][0]["field"] == "movie_root_folder_path"
    assert api.put("/api/v1/people/person/10205", json=options(api, monitored=False, add_now=False)).status_code == 200
    assert api.get("/api/v1/people").json()[0]["monitored"] is False


def test_following_without_monitoring_tells_you_whats_new(api: TestClient, server: FakeTmdb) -> None:
    """Followed but not monitored: nothing is added; the first check only notes what's out, and a film that comes out
    later is in the bell. Unfollowing takes them off Following."""
    from mastarr.db import session_scope
    from mastarr.models import Notification

    def news() -> list[tuple[str, str]]:
        with session_scope() as db:
            return [(n.title, n.body or "") for n in db.query(Notification).filter_by(kind="people").order_by(Notification.id)]

    assert api.put("/api/v1/people/person/10205", json=options(api, monitored=False)).status_code == 200
    settle(api)  # the first check, at once: notes what's out, tells you nothing
    assert library(api) == set() and news() == []
    status = api.get("/api/v1/people").json()[0]
    assert status["monitored"] is False and status["last_sync"]

    # a new film of hers comes out
    fresh = movie(9003, "A New One", "2020-01-01")
    server.movies[9003] = fresh
    WEAVER["combined_credits"]["cast"].append(cast(fresh, "Lead"))
    tmdb.clear_cache()  # TMDB's answers are kept a while
    try:
        api.post("/api/v1/people/sync")
        settle(api)
        assert library(api) == set()
        assert news() == [("New from Sigourney Weaver", "Out now: A New One (2020).")]
        api.post("/api/v1/people/sync")  # told once
        settle(api)
        assert len(news()) == 1
    finally:
        WEAVER["combined_credits"]["cast"].pop()

    assert api.delete("/api/v1/people/person/10205").status_code == 204
    assert api.get("/api/v1/people").json() == []


def test_appearance_detection() -> None:
    found = people.credits(WEAVER)
    titles = {c.title: c for c in people.credits(WEAVER)}
    assert titles["The Oscars 1987"].appearance and titles["Breaking Bad"].appearance and not titles["Alien"].appearance
    assert len(found) == 7
