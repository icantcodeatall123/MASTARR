"""Discover's "Downloading Soon" row (Mastarr's addition): monitored titles that aren't on disk yet and are about
to be downloaded, soonest first. A movie comes when it reaches its minimum availability (Radarr's Movie.IsAvailable:
the day the automatic searches start looking for it), a series with its next monitored episode. Titles that came out in
the last few days and are still being looked for stay at the front ("Out now").
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr.metadata import discover
from mastarr.metadata import service as metadata_service
from mastarr.models import EpisodeRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.movies.library import MovieLibrary

MOVIE_DAYS = 45  # how far ahead movies are shown
EPISODE_DAYS = 14  # and episodes
RECENT_DAYS = 3  # out this long and not downloaded yet: still shown, as "Out now"
LIMIT = 30


def _movies(db: Session, today: date) -> list[tuple[date, dict[str, Any], MovieMetadataRow]]:
    first, last = today - timedelta(days=RECENT_DAYS), today + timedelta(days=MOVIE_DAYS)
    # Movies with any release date near the window; Movie.IsAvailable decides which date counts.
    near = today - timedelta(days=120)
    query = (
        db.query(MovieRow, MovieMetadataRow)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieRow.monitored.is_(True), MovieRow.movie_file_id == 0, MovieRow.quality_profile_id.is_not(None))
        .filter((MovieMetadataRow.in_cinemas >= near) | (MovieMetadataRow.digital_release >= near) | (MovieMetadataRow.physical_release >= near))
    )
    library = MovieLibrary(db)
    out = []
    for row, meta in query:
        movie = library.to_domain(row, meta)
        when, unbounded = movie._minimum_availability_date()  # noqa: SLF001 - Movie.IsAvailable's date
        if unbounded is not None or when is None:
            continue
        day = when.date() if isinstance(when, datetime) else when
        if first <= day <= last:
            out.append((day, {"kind": "movie", "date": day.isoformat(), "release": _release(meta, day)}, meta))
    return out


def _release(meta: MovieMetadataRow, day: date) -> str:
    if meta.digital_release == day:
        return "digital"
    if meta.physical_release == day:
        return "physical"
    if meta.in_cinemas == day:
        return "cinemas"
    return "released"


def _episodes(db: Session, now: datetime) -> list[tuple[date, dict[str, Any], SeriesMetadataRow]]:
    """Each monitored series' next monitored episode not on disk, airing in the window (or in the last few days)."""
    start = now - timedelta(days=RECENT_DAYS)
    end = now + timedelta(days=EPISODE_DAYS)
    rows = (
        db.query(EpisodeRow, SeriesMetadataRow)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .filter(SeriesRow.monitored.is_(True), SeriesRow.quality_profile_id.is_not(None), EpisodeRow.monitored.is_(True), EpisodeRow.episode_file_id == 0, EpisodeRow.season_number > 0)
        .filter(
            ((EpisodeRow.air_date_utc >= start) & (EpisodeRow.air_date_utc <= end))
            | (EpisodeRow.air_date_utc.is_(None) & (EpisodeRow.air_date >= start.date()) & (EpisodeRow.air_date <= end.date()))
        )
        .order_by(EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number)
    )
    first: dict[int, tuple[EpisodeRow, SeriesMetadataRow]] = {}
    count: dict[int, int] = {}
    for episode, meta in rows:
        first.setdefault(episode.series_id, (episode, meta))
        count[episode.series_id] = count.get(episode.series_id, 0) + 1
    out = []
    for series_id, (episode, meta) in first.items():
        aired = episode.air_date_utc
        day = (aired.astimezone() if aired.tzinfo else aired.replace(tzinfo=UTC).astimezone()).date() if aired else episode.air_date
        if day is None:
            continue
        out.append(
            (
                day,
                {
                    "kind": "episode",
                    "date": day.isoformat(),
                    "air_time": aired.isoformat() if aired else None,
                    "season_number": episode.season_number,
                    "episode_number": episode.episode_number,
                    "episode_title": episode.title,
                    "more": count[series_id] - 1,
                },
                meta,
            )
        )
    return out


def items(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """The row: Discover cards with `coming` (when, and which release or episode), soonest first."""
    now = now or datetime.now(UTC)
    found = _movies(db, now.astimezone().date()) + _episodes(db, now)
    found.sort(key=lambda x: (x[0], x[2].title))
    found = found[:LIMIT]
    country = metadata_service.certification_country(db)
    info = discover.media_info(db, [("movie" if c["kind"] == "movie" else "tv", meta.tmdb_id) for _, c, meta in found])
    out = []
    for _, coming, meta in found:
        media_type = "movie" if coming["kind"] == "movie" else "tv"
        card = discover.stored_card(meta, info.get((media_type, meta.tmdb_id)), country)
        card["coming"] = coming
        out.append(card)
    return out
