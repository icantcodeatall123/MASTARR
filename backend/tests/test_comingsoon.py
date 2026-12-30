"""Discover's "Coming to your library" row (mastarr.comingsoon)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient

from mastarr import comingsoon
from mastarr.db import session_scope
from mastarr.models import EpisodeRow, MovieMetadataRow, MovieRow, QualityProfileRow, SeriesMetadataRow, SeriesRow

NOW = datetime(2026, 11, 2, 18, 0, tzinfo=UTC)
TODAY = NOW.astimezone().date()


def day(offset: int) -> date:
    return TODAY + timedelta(days=offset)


def add_movie(db, tmdb_id: int, title: str, *, digital: date | None = None, cinemas: date | None = None, monitored: bool = True, has_file: bool = False, availability: str = "released", profile: bool = True) -> None:
    meta = MovieMetadataRow(tmdb_id=tmdb_id, title=title, year=2026, status="announced", digital_release=digital, in_cinemas=cinemas)
    db.add(meta)
    db.flush()
    profile_id = db.query(QualityProfileRow.id).filter_by(media_type="movie").first()[0] if profile else None
    db.add(MovieRow(movie_metadata_id=meta.id, path=f"/movies/{title}", root_folder_path="/movies", monitored=monitored, minimum_availability=availability, quality_profile_id=profile_id, movie_file_id=7 if has_file else 0))


def add_series(db, tmdb_id: int, title: str, episodes: list[tuple[int, int, datetime]]) -> None:
    meta = SeriesMetadataRow(tmdb_id=tmdb_id, title=title, year=2020, status="continuing")
    db.add(meta)
    db.flush()
    profile_id = db.query(QualityProfileRow.id).filter_by(media_type="tv").first()[0]
    series = SeriesRow(series_metadata_id=meta.id, path=f"/tv/{title}", root_folder_path="/tv", monitored=True, quality_profile_id=profile_id)
    db.add(series)
    db.flush()
    for season, number, aired in episodes:
        db.add(EpisodeRow(series_id=series.id, season_number=season, episode_number=number, air_date=aired.date(), air_date_utc=aired, monitored=True))


def test_monitored_titles_due_soon_come_first(client: TestClient) -> None:
    with session_scope() as db:
        add_movie(db, 1, "Out Two Days Ago", digital=day(-2))
        add_movie(db, 2, "Digital In Five Days", digital=day(5))
        add_movie(db, 3, "In Cinemas Tomorrow", cinemas=day(1), availability="inCinemas")
        add_movie(db, 4, "Already Downloaded", digital=day(3), has_file=True)
        add_movie(db, 5, "Unmonitored", digital=day(3), monitored=False)
        add_movie(db, 6, "No Profile", digital=day(3), profile=False)
        add_movie(db, 7, "Too Far Off", digital=day(90))
        add_movie(db, 8, "Out Long Ago", digital=day(-30))
        add_series(db, 10, "Severance", [(2, 4, NOW + timedelta(days=2)), (2, 5, NOW + timedelta(days=9)), (2, 6, NOW + timedelta(days=40))])
        add_series(db, 11, "Old Show", [(1, 1, NOW - timedelta(days=60))])
    with session_scope() as db:
        rows = comingsoon.items(db, NOW)
    assert [(r["title"], r["coming"]["date"]) for r in rows] == [
        ("Out Two Days Ago", day(-2).isoformat()),
        ("In Cinemas Tomorrow", day(1).isoformat()),
        ("Severance", (NOW + timedelta(days=2)).astimezone().date().isoformat()),
        ("Digital In Five Days", day(5).isoformat()),
    ]
    severance = rows[2]["coming"]
    assert (severance["season_number"], severance["episode_number"], severance["more"]) == (2, 4, 1)
    assert rows[1]["coming"]["release"] == "cinemas" and rows[3]["coming"]["release"] == "digital"
    assert rows[0]["library_id"] is not None and rows[0]["media_type"] == "movie"


def test_the_route_for_every_user(admin_client: TestClient) -> None:
    r = admin_client.get("/api/v1/discover/coming-soon")
    assert r.status_code == 200 and r.json() == []
