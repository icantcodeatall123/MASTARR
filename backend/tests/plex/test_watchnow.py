"""Library > Watch Now and Watch on Plex (Mastarr's additions): the shelves and matchmaker pick from the movies with
files, and a title Plex has opens on Plex Web."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from mastarr import history
from mastarr.db import session_scope
from mastarr.models import (
    HistoryEventType,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    PlexPlayRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.models.media import MediaRow, MediaStatus

from .test_plex import configured, fakes, linked  # noqa: F401 - fixtures

_ids = iter(range(1, 10_000))


def movie(title: str, year: int, *, tmdb_id: int, rating_key: str | None, runtime: int = 120, genres: list[str] | None = None, imdb: float = 7.0, votes: int = 20000,
          cert: str = "PG-13", added_days: int = 10, in_library_days: int | None = None) -> int:  # fmt: skip
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=tmdb_id, title=title, year=year, status="released", runtime=runtime, genres=genres or ["Drama"], imdb_rating=imdb, imdb_votes=votes, certification=cert)
        db.add(meta)
        db.flush()
        row = MovieRow(movie_metadata_id=meta.id, path=f"/movies/{title} ({year})", root_folder_path="/movies", quality_profile_id=None,
                       added=datetime.now(UTC) - timedelta(days=added_days if in_library_days is None else in_library_days))  # fmt: skip
        db.add(row)
        db.flush()
        file = MovieFileRow(movie_id=row.id, relative_path=f"{title}.mkv", size=1, quality={"quality": {"id": 7}}, date_added=datetime.now(UTC) - timedelta(days=added_days))
        db.add(file)
        db.flush()
        row.movie_file_id = file.id
        if rating_key:
            db.add(MediaRow(media_type="movie", tmdb_id=tmdb_id, status=MediaStatus.AVAILABLE, rating_key=rating_key))
        return row.id


def played(title: str, rating_key: str | None, times: int = 1, account: int = 1) -> None:
    with session_scope() as db:
        for _ in range(times):
            db.add(PlexPlayRow(id=next(_ids), account_id=account, media_type="movie", title=title, rating_key=rating_key, viewed_at=datetime.now(UTC) - timedelta(days=3)))


PLEX_WEB = "https://app.plex.tv/desktop/#!/server/machine-1/details?key=%2Flibrary%2Fmetadata%2F"


def test_watch_on_plex_opens_the_title_on_plex_web(configured: TestClient) -> None:  # noqa: F811
    heat = movie("Heat", 1995, tmdb_id=949, rating_key="101")
    assert configured.get(f"/api/v1/plex/web/movie/{heat}").json() == {"url": PLEX_WEB + "101"}
    lonely = movie("Lonely", 2001, tmdb_id=5, rating_key=None)
    assert configured.get(f"/api/v1/plex/web/movie/{lonely}").json() == {"url": None}  # not on Plex yet
    with session_scope() as db:
        meta = SeriesMetadataRow(tmdb_id=1396, title="Breaking Bad", year=2008, status="ended")
        db.add(meta)
        db.flush()
        series = SeriesRow(series_metadata_id=meta.id, path="/tv/Breaking Bad", root_folder_path="/tv")
        db.add(series)
        db.add(MediaRow(media_type="tv", tmdb_id=1396, status=MediaStatus.AVAILABLE, rating_key="201"))
        db.flush()
        series_id = series.id
    assert configured.get(f"/api/v1/plex/web/tv/{series_id}").json() == {"url": PLEX_WEB + "201"}
    assert configured.get("/api/v1/plex/web/movie/999").json() == {"url": None}


def test_watch_now_shelves_and_match(configured: TestClient) -> None:  # noqa: F811
    imported(movie("Heat", 1995, tmdb_id=949, rating_key="101", genres=["Crime", "Drama", "Action"], imdb=8.3, cert="R", runtime=170), 10)
    movie("Paddington 2", 2017, tmdb_id=346648, rating_key="102", genres=["Comedy", "Family", "Adventure"], imdb=7.8, cert="PG", runtime=104)
    movie("Airplane!", 1980, tmdb_id=813, rating_key="103", genres=["Comedy"], imdb=7.7, cert="PG", runtime=88, added_days=500)
    movie("Not On Plex", 2010, tmdb_id=99, rating_key=None, genres=["Horror"], imdb=5.1, cert="R")
    played("Paddington 2", "102", times=3)

    shelves: dict[str, Any] = {s["id"]: s for s in configured.get("/api/v1/watchnow").json()["shelves"]}
    assert [m["title"] for m in shelves["unseen_gems"]["movies"]] == ["Heat", "Airplane!"]
    assert [m["title"] for m in shelves["short"]["movies"]] == ["Airplane!"]
    assert set(shelves) == {"unseen_gems", "short", "recent"}  # no Comfort Picks or Shelf of Shame any more
    assert {(m["monitored"], m["cutoff"]) for m in shelves["unseen_gems"]["movies"]} == {(True, None)}  # the cards' marks

    laugh = configured.post("/api/v1/watchnow/match", json={"moods": ["laugh"], "minutes": 120, "company": "kids", "seen": "new"}).json()
    assert [m["title"] for m in laugh] == ["Airplane!"]
    assert laugh[0]["plex_url"] == PLEX_WEB + "103" and "Into Comedy" in laugh[0]["reasons"] and laugh[0]["match"] == 99
    eighties = configured.post("/api/v1/watchnow/match", json={"eras": ["1980", "1990"], "seen": "any"}).json()
    assert {m["title"] for m in eighties} == {"Heat", "Airplane!"}
    assert configured.post("/api/v1/watchnow/match", json={"moods": ["scared"]}).json() == []  # the horror movie isn't on Plex
    again = configured.post("/api/v1/watchnow/match", json={"seen": "again"}).json()
    assert [m["title"] for m in again] == ["Paddington 2"]


def imported(movie_id: int, days: float, *, upgrade: bool = False) -> None:
    with session_scope() as db:
        row = history.record(db, HistoryEventType.IMPORTED, "release", media_type="movie", movie_id=movie_id, data={"upgrade": upgrade})
        row.date = datetime.now(UTC) - timedelta(days=days)


def test_recently_added_is_new_movies_not_better_copies(configured: TestClient) -> None:  # noqa: F811
    fresh = movie("Fresh", 2024, tmdb_id=1, rating_key="1", added_days=2, in_library_days=6)
    imported(fresh, 2)
    movie("Found On Disk", 2023, tmdb_id=2, rating_key="2", added_days=3, in_library_days=20)  # wanted, then put there by hand
    movie("Library Found At Setup", 1985, tmdb_id=6, rating_key="6", added_days=8)  # file and movie the same day: not new
    better = movie("Better Copy", 1999, tmdb_id=3, rating_key="3", added_days=1)  # had it for years, upgraded yesterday
    imported(better, 1, upgrade=True)
    both = movie("New Then Better", 2022, tmdb_id=4, rating_key="4", added_days=1)  # came in 5 days ago, upgraded since
    imported(both, 5)
    imported(both, 1, upgrade=True)
    old = movie("Old News", 2001, tmdb_id=5, rating_key="5", added_days=1)  # came in long ago, upgraded yesterday
    imported(old, 90)
    imported(old, 1, upgrade=True)

    shelves: dict[str, Any] = {s["id"]: s for s in configured.get("/api/v1/watchnow").json()["shelves"]}
    assert [m["title"] for m in shelves["recent"]["movies"]] == ["Fresh", "Found On Disk", "New Then Better"]


def test_pad_my_letterboxd_stats(configured: TestClient, monkeypatch: Any) -> None:  # noqa: F811
    from mastarr.metadata import discover, tmdb

    from ..metadata.fake_tmdb import HEAT

    discover._shorts_cache.clear()  # noqa: SLF001
    fake = tmdb.transport.handler  # type: ignore[union-attr]
    for tmdb_id, title, runtime, votes in ((13, "Paperman", 7, 3000), (14, "Bao", 8, 2000), (15, "Piper", 6, 2500), (16, "Long Short", 45, 9000)):
        fake.movies[tmdb_id] = {**HEAT, "id": tmdb_id, "title": title, "imdb_id": f"tt{tmdb_id:07d}", "runtime": runtime, "vote_count": votes, "release_date": "2016-06-17"}
    movie("La Luna", 2011, tmdb_id=20, rating_key="120", runtime=7, votes=9000)  # yours, unseen
    movie("Lou", 2017, tmdb_id=21, rating_key="121", runtime=7, votes=5000)
    movie("Feature", 2017, tmdb_id=22, rating_key="122", runtime=120)  # not a short
    played("Lou", "121")  # yours, seen
    played("Bao", None)  # seen on Plex, not in the library
    row = configured.get("/api/v1/discover/padding").json()
    # well-known ones you don't have and haven't seen, most voted first; no features, nothing seen, none of yours
    assert [(c["title"], c["runtime"], c["library_id"]) for c in row] == [("Paperman", 7, None), ("Piper", 6, None)]
    asked = next(r for r in reversed(fake.requests) if r.url.path.endswith("/discover/movie")).url.params
    assert (asked["with_runtime.lte"], asked["sort_by"]) == ("29", "vote_count.desc")
    # its See all page: the same order, uncapped
    assert [c["title"] for c in configured.get("/api/v1/discover/padding", params={"all": True}).json()] == ["Paperman", "Piper"]
    # Watch Now has your own unseen shorts on a shelf of their own
    shelves: dict[str, Any] = {s["id"]: s for s in configured.get("/api/v1/watchnow").json()["shelves"]}
    assert (shelves["pad"]["title"], [m["title"] for m in shelves["pad"]["movies"]]) == ("Pad My Letterboxd Stats", ["La Luna"])
    with session_scope() as db:
        from mastarr import settings
        from mastarr.settings.sections import ExtrasSettings

        settings.save(db, settings.get(db, ExtrasSettings).model_copy(update={"letterboxd_padding": False}))
    assert configured.get("/api/v1/discover/padding").json() == []
    assert "pad" not in {s["id"] for s in configured.get("/api/v1/watchnow").json()["shelves"]}
    discover._shorts_cache.clear()  # noqa: SLF001
