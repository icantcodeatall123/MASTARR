"""Calendar and iCal feed (phase 10): Radarr's and Sonarr's CalendarController/CalendarFeedController behaviour, episode
air times from TVmaze, the monitored filter, tags, and who may see it."""

from __future__ import annotations

from datetime import date
from typing import Any

import httpx
import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from mastarr.auth.deps import create_session
from mastarr.auth.permissions import Permission
from mastarr.calendar import ical, service
from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.metadata import tvmaze
from mastarr.models import User

from .conftest import profile_id, settle, tv_root


class FakeTvMaze:
    """api.tvmaze.com: Breaking Bad is show 169; S01E01 airs at 22:00 New York time, S01E02's date disagrees with TMDB."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(str(request.url))
        if request.url.path == "/lookup/shows":
            if request.url.params.get("thetvdb") == "81189":
                return httpx.Response(200, json={"id": 169, "name": "Breaking Bad"})
            return httpx.Response(404)
        if request.url.path == "/shows/169/episodes":
            return httpx.Response(
                200,
                json=[
                    {"id": 1, "season": 1, "number": 1, "airdate": "2008-01-20", "airtime": "22:00", "airstamp": "2008-01-21T03:00:00+00:00"},
                    {"id": 2, "season": 1, "number": 2, "airdate": "2009-05-01", "airtime": "22:00", "airstamp": "2009-05-02T02:00:00+00:00"},
                    {"id": 3, "season": 0, "number": None, "airdate": "2009-02-17", "airstamp": "2009-02-18T03:00:00+00:00"},
                ],
            )
        return httpx.Response(404)


@pytest.fixture
def tvmaze_fake(monkeypatch: pytest.MonkeyPatch) -> FakeTvMaze:
    fake = FakeTvMaze()
    monkeypatch.setenv("MASTARR_TVMAZE", "true")
    get_env.cache_clear()
    monkeypatch.setattr(tvmaze, "transport", httpx.MockTransport(fake))

    async def no_sleep(seconds: float) -> None:
        return None

    monkeypatch.setattr(tvmaze, "sleep", no_sleep)
    return fake


@pytest.fixture
def library(api: TestClient, tvmaze_fake: FakeTvMaze, tmp_path: Any) -> TestClient:
    movies = tmp_path / "media" / "movies"
    movies.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(movies), "media_type": "movie"}).status_code == 201
    movie_profile = api.get("/api/v1/qualityprofile").json()
    movie_profile_id = next(p["id"] for p in movie_profile if p["media_type"] == "movie")
    r = api.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": movie_profile_id, "root_folder_path": str(movies), "monitored": True, "minimum_availability": "released", "tags": []})
    assert r.status_code == 201, r.text
    r = api.post("/api/v1/series", json={"tmdb_id": 1396, "quality_profile_id": profile_id(), "root_folder_path": str(tv_root(api)), "monitor": "all"})
    assert r.status_code == 201, r.text
    settle(api)
    return api


def events(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    r = client.get("/api/v1/calendar", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_episode_events_use_tvmaze_air_times(library: TestClient, tvmaze_fake: FakeTvMaze) -> None:
    january = events(library, start="2008-01-01T00:00:00-07:00", end="2008-02-01T00:00:00-07:00", media="tv")
    by_number = {(e["season_number"], e["episode_number"]): e for e in january}
    assert sorted(by_number) == [(1, 1), (1, 2)]
    pilot = by_number[(1, 1)]
    # 22:00 in New York is 03:00 UTC the next day; the event ends after the 47 minute runtime
    assert (pilot["start"], pilot["end"], pilot["all_day"]) == ("2008-01-21T03:00:00+00:00", "2008-01-21T03:47:00+00:00", False)
    assert pilot["premiere"] and pilot["title"] == "Breaking Bad" and pilot["episode_title"] == "Pilot"
    assert pilot["certification"] == "TV-MA" and pilot["has_file"] is False and pilot["monitored"] is True
    # TVmaze's date for S01E02 is far from TMDB's, so only the day is known
    second = by_number[(1, 2)]
    assert (second["start"], second["end"], second["all_day"]) == ("2008-01-27", None, True)
    # the show's TVmaze id is kept, so the next refresh skips the lookup
    with session_scope() as db:
        from mastarr.models import SeriesMetadataRow

        assert db.query(SeriesMetadataRow).filter_by(tmdb_id=1396).one().tvmaze_id == 169
    tvmaze_fake.calls.clear()
    library.post("/api/v1/command", json={"name": "refresh_series"})
    settle(library)
    assert not any("/lookup/" in c for c in tvmaze_fake.calls)


def test_movie_events_per_release_type(library: TestClient) -> None:
    found = events(library, start="1995-12-01", end="1996-07-01", media="movie")
    assert [(e["release_type"], e["start"], e["all_day"]) for e in found] == [("cinemas", "1995-12-15", True), ("physical", "1996-06-04", True)]
    heat = found[0]
    assert (heat["title"], heat["certification"], heat["is_available"], heat["has_file"]) == ("Heat", "R", True, False)
    assert {e["id"] for e in found} == {f"movie-{heat['movie_id']}-cinemas", f"movie-{heat['movie_id']}-physical"}
    # nothing outside the window
    assert events(library, start="1997-01-01", end="1997-02-01") == []


def test_monitored_filter_and_tags(library: TestClient) -> None:
    window = {"start": "2008-01-01", "end": "2008-02-01"}
    series = library.get("/api/v1/series").json()[0]
    assert library.put(f"/api/v1/series/{series['id']}", json={"monitored": False}).status_code == 200
    assert events(library, **window) == []
    assert len(events(library, **window, unmonitored="true")) == 2
    tag = library.post("/api/v1/tags", json={"label": "kids"}).json()
    library.put(f"/api/v1/series/{series['id']}", json={"monitored": True, "tags": [tag["id"]]})
    assert len(events(library, **window, tags=str(tag["id"]))) == 2
    assert events(library, **window, tags="9999") == []


def test_ical_feed(library: TestClient) -> None:
    with session_scope() as db:
        body = service.feed(db, past_days=10, future_days=10, today=date(2008, 1, 25))
    lines = body.split("\r\n")
    assert lines[0] == "BEGIN:VCALENDAR" and body.endswith("END:VCALENDAR\r\n")
    assert "X-WR-CALNAME:Mastarr Calendar" in lines
    pilot = body[body.index("UID:Mastarr_episode_") :]
    assert "DTSTART:20080121T030000Z" in pilot and "DTEND:20080121T034700Z" in pilot
    assert "SUMMARY:Breaking Bad - 1x01 - Pilot" in body
    assert "STATUS:TENTATIVE" in pilot  # no file yet
    assert "DTSTART;VALUE=DATE:20080127" in body and "DTEND;VALUE=DATE:20080128" in body
    with session_scope() as db:
        all_day = service.feed(db, past_days=10, future_days=10, today=date(2008, 1, 25), as_all_day=True)
        premieres = service.feed(db, past_days=10, future_days=10, today=date(2008, 1, 25), premieres_only=True)
        movies = service.feed(db, past_days=200, future_days=200, today=date(1996, 3, 1), media="movie", release_types=("physical",))
    assert "DTSTART;VALUE=DATE:20080121" in all_day and "T030000Z" not in all_day
    assert premieres.count("BEGIN:VEVENT") == 1
    assert "SUMMARY:Heat (Physical Release)" in movies and "Theatrical" not in movies
    assert "CATEGORIES:Regency Enterprises" in movies


def test_feed_endpoint_takes_the_api_key(library: TestClient) -> None:
    key = library.get("/api/v1/settings/general/api-key").json()["api_key"]
    library.cookies.clear()
    assert library.get("/api/v1/calendar/mastarr.ics").status_code == 401
    r = library.get("/api/v1/calendar/mastarr.ics", params={"apikey": key, "pastDays": 3, "futureDays": 3})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/calendar")
    assert r.text.startswith("BEGIN:VCALENDAR")


def test_calendar_is_the_admins(library: TestClient) -> None:
    """Only admins sign in to Mastarr: another user's session (even one allowed to view the calendar) gets nothing."""
    with session_scope() as db:
        user = User(user_type="plex", plex_id=2, plex_username="user2", permissions=int(Permission.VIEW_CALENDAR))
        db.add(user)
        db.flush()
        response = Response()
        create_session(db, user, response, "pytest")
    library.cookies.set("mastarr_session", response.headers["set-cookie"].split(";")[0].split("=", 1)[1])
    assert library.get("/api/v1/calendar", params={"start": "2008-01-01", "end": "2008-02-01"}).status_code == 401


def test_ical_escaping_and_folding() -> None:
    assert ical.escape("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"
    folded = ical.fold("DESCRIPTION:" + "é" * 60)
    pieces = folded.split("\r\n")
    assert all(len(p.encode()) <= 75 for p in pieces) and all(p.startswith(" ") for p in pieces[1:])
    assert "".join(p[1:] if i else p for i, p in enumerate(pieces)) == "DESCRIPTION:" + "é" * 60
