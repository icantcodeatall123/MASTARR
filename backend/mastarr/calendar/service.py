"""Calendar events and the iCal feed.

Ported from Radarr and Sonarr Api.V3/Calendar/{CalendarController,CalendarFeedController}.cs with
MovieRepository.MoviesBetweenDates and EpisodeRepository.EpisodesBetweenDates: movies show their in-cinemas, digital
and physical release dates as separate all-day events; episodes show at their air time (TVmaze) or, when only the day
is known, as all-day events. The UI colours events by status the way Radarr's and Sonarr's getStatusStyle do.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from mastarr.calendar import ical
from mastarr.models import EpisodeFileRow, EpisodeRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow, Tag
from mastarr.movies.library import MovieLibrary

RELEASE_TYPES = ("cinemas", "digital", "physical")
# Radarr's CreateEvent: which date each release type shows and how the feed names it
_RELEASE = {
    "cinemas": ("in_cinemas", "(Theatrical Release)"),
    "digital": ("digital_release", "(Digital Release)"),
    "physical": ("physical_release", "(Physical Release)"),
}


@dataclass
class Window:
    start: datetime
    end: datetime

    @property
    def days(self) -> tuple[date, date]:
        return self.start.date(), self.end.date()


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def _tag_filter(tags: set[int]) -> Any:
    return lambda title_tags: not tags or bool(tags & set(title_tags or []))


def movie_events(db: Session, window: Window, unmonitored: bool = False, tags: set[int] | None = None, release_types: tuple[str, ...] = RELEASE_TYPES) -> list[dict[str, Any]]:
    """MoviesBetweenDates, then one event per release type that falls in the window."""
    first, last = window.days
    in_window = [
        and_(getattr(MovieMetadataRow, column) >= first, getattr(MovieMetadataRow, column) <= last) for column, _ in (_RELEASE[t] for t in release_types)
    ]
    if not in_window:
        return []
    query = db.query(MovieRow, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(or_(*in_window))
    if not unmonitored:
        query = query.filter(MovieRow.monitored.is_(True))
    wanted = _tag_filter(tags or set())
    library = MovieLibrary(db)
    out: list[dict[str, Any]] = []
    for row, meta in query.order_by(MovieRow.added):
        if not wanted(row.tags):
            continue
        movie = library.to_domain(row, meta)
        for release_type in release_types:
            column, _ = _RELEASE[release_type]
            day: date | None = getattr(meta, column)
            if day is None or not first <= day <= last:
                continue
            out.append(
                {
                    "id": f"movie-{row.id}-{release_type}",
                    "kind": "movie",
                    "release_type": release_type,
                    "movie_id": row.id,
                    "tmdb_id": meta.tmdb_id,
                    "title": meta.title,
                    "year": meta.year,
                    "start": day.isoformat(),
                    "end": None,
                    "all_day": True,
                    "monitored": row.monitored,
                    "has_file": movie.has_file,
                    "is_available": movie.is_available(),
                    "quality": movie.movie_file.quality.quality.name if movie.movie_file and movie.movie_file.quality else None,
                    "status": meta.status,
                    "certification": meta.certification,
                    "imdb_rating": meta.imdb_rating,
                    "imdb_votes": meta.imdb_votes,
                    "poster_path": meta.poster_path,
                    "studio": meta.studio,
                    "overview": meta.overview,
                }
            )
    return out


def _episodes_between(db: Session, window: Window, unmonitored: bool) -> list[tuple[EpisodeRow, SeriesRow, SeriesMetadataRow]]:
    """EpisodesBetweenDates (specials included): by air time, or by air day when TVmaze had no time."""
    first, last = window.days
    query = (
        db.query(EpisodeRow, SeriesRow, SeriesMetadataRow)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .filter(
            or_(
                and_(EpisodeRow.air_date_utc >= window.start, EpisodeRow.air_date_utc <= window.end),
                and_(EpisodeRow.air_date_utc.is_(None), EpisodeRow.air_date >= first, EpisodeRow.air_date <= last),
            )
        )
    )
    if not unmonitored:
        query = query.filter(EpisodeRow.monitored.is_(True), SeriesRow.monitored.is_(True))
    return query.all()


def episode_events(db: Session, window: Window, unmonitored: bool = False, tags: set[int] | None = None, premieres_only: bool = False) -> list[dict[str, Any]]:
    rows = _episodes_between(db, window, unmonitored)
    file_ids = {e.episode_file_id for e, _, _ in rows if e.episode_file_id}
    files = {f.id: f for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(file_ids))} if file_ids else {}
    wanted = _tag_filter(tags or set())
    out: list[dict[str, Any]] = []
    for episode, series, meta in rows:
        if premieres_only and (episode.season_number == 0 or episode.episode_number != 1):
            continue
        if not wanted(series.tags):
            continue
        file = files.get(episode.episode_file_id)
        runtime = episode.runtime or meta.runtime or 0
        start: date | datetime | None = episode.air_date_utc or episode.air_date
        if start is None:
            continue
        timed = episode.air_date_utc is not None
        out.append(
            {
                "id": f"episode-{episode.id}",
                "kind": "episode",
                "series_id": series.id,
                "episode_id": episode.id,
                "tmdb_id": meta.tmdb_id,
                "title": meta.title,
                "year": meta.year,
                "series_type": series.series_type,
                "episode_title": episode.title,
                "season_number": episode.season_number,
                "episode_number": episode.episode_number,
                "start": start.isoformat(),
                "end": (episode.air_date_utc + timedelta(minutes=runtime)).isoformat() if timed and episode.air_date_utc and runtime else None,
                "all_day": not timed,
                "monitored": episode.monitored and series.monitored,
                "has_file": file is not None,
                "quality": ((file.quality or {}).get("quality") or {}).get("name") if file is not None else None,
                "premiere": episode.episode_number == 1 and episode.season_number > 0,
                "certification": meta.certification,
                "imdb_rating": meta.imdb_rating,
                "imdb_votes": meta.imdb_votes,
                "poster_path": meta.poster_path,
                "network": meta.network,
                "overview": episode.overview,
            }
        )
    return out


def requested_events(db: Session, window: Window, media: str = "all", requested_by: int | None = None) -> list[dict[str, Any]]:
    """The spec's "requested but pending" titles: pending requests' release dates (movies) and requested seasons'
    premieres (TV), from the metadata stored with the request. `requested_by` limits them to one user's requests."""
    from mastarr.models import MediaRequestRow, MediaRow
    from mastarr.models.request import MediaRequestStatus

    first, last = window.days
    query = db.query(MediaRequestRow, MediaRow).join(MediaRow, MediaRequestRow.media_id == MediaRow.id).filter(MediaRequestRow.status == MediaRequestStatus.PENDING)
    if requested_by is not None:
        query = query.filter(MediaRequestRow.requested_by_id == requested_by)
    out: list[dict[str, Any]] = []
    for request, media_row in query:
        base = {"requested": True, "request_id": request.id, "tmdb_id": media_row.tmdb_id, "monitored": True, "has_file": False, "end": None, "all_day": True}
        if media_row.media_type == "movie" and media in ("all", "movie"):
            meta = db.query(MovieMetadataRow).filter_by(tmdb_id=media_row.tmdb_id).first()
            if meta is None or db.query(MovieRow.id).filter_by(movie_metadata_id=meta.id).first() is not None:
                continue  # in the library: its own event shows it
            for release_type in RELEASE_TYPES:
                day = getattr(meta, _RELEASE[release_type][0])
                if day is not None and first <= day <= last:
                    out.append({
                        **base, "id": f"request-{request.id}-{release_type}", "kind": "movie", "release_type": release_type, "movie_id": None,
                        "title": meta.title, "year": meta.year, "start": day.isoformat(), "is_available": False, "quality": None, "status": meta.status,
                        "certification": meta.certification, "imdb_rating": meta.imdb_rating, "imdb_votes": meta.imdb_votes,
                        "poster_path": meta.poster_path, "studio": meta.studio, "overview": meta.overview,
                    })  # fmt: skip
        elif media_row.media_type == "tv" and media in ("all", "tv"):
            series_meta = db.query(SeriesMetadataRow).filter_by(tmdb_id=media_row.tmdb_id).first()
            if series_meta is None or db.query(SeriesRow.id).filter_by(series_metadata_id=series_meta.id).first() is not None:
                continue
            wanted = {s.season_number for s in request.seasons}
            for season in series_meta.seasons or []:
                day = _date_or_none(season.get("air_date"))
                if season.get("season_number") in wanted and day is not None and first <= day <= last:
                    out.append({
                        **base, "id": f"request-{request.id}-s{season['season_number']}", "kind": "episode", "series_id": None, "episode_id": None,
                        "title": series_meta.title, "year": series_meta.year, "series_type": "standard",
                        "episode_title": season.get("name") or f"Season {season['season_number']}", "season_number": season["season_number"],
                        "episode_number": 1, "start": day.isoformat(), "quality": None, "premiere": True,
                        "certification": series_meta.certification, "imdb_rating": series_meta.imdb_rating, "imdb_votes": series_meta.imdb_votes,
                        "poster_path": series_meta.poster_path, "network": series_meta.network, "overview": season.get("overview"),
                    })  # fmt: skip
    return out


def _date_or_none(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)) if value else None
    except ValueError:
        return None


def events(
    db: Session,
    window: Window,
    unmonitored: bool = False,
    media: str = "all",
    tags: set[int] | None = None,
    include_requests: bool = False,
    requested_by: int | None = None,
) -> list[dict[str, Any]]:
    """Library events, plus pending requests (everyone's, or `requested_by`'s) when asked for and no tag filter is set."""
    out: list[dict[str, Any]] = []
    if media in ("all", "movie"):
        out += movie_events(db, window, unmonitored, tags)
    if media in ("all", "tv"):
        out += episode_events(db, window, unmonitored, tags)
    if include_requests and not tags:
        out += requested_events(db, window, media, requested_by)
    return sorted(out, key=lambda e: e["start"])


def tag_ids(db: Session, labels: str) -> set[int]:
    """The feed's `tags` parameter: comma-separated tag labels (Radarr/Sonarr resolve them with GetTag)."""
    wanted = {label.strip().lower() for label in labels.split(",") if label.strip()}
    return {t.id for t in db.query(Tag) if t.label.lower() in wanted} if wanted else set()


def feed(
    db: Session,
    past_days: int = 7,
    future_days: int = 28,
    tags: str = "",
    unmonitored: bool = False,
    media: str = "all",
    premieres_only: bool = False,
    as_all_day: bool = False,
    release_types: tuple[str, ...] = RELEASE_TYPES,
    today: date | None = None,
) -> str:
    """GetCalendarFeed (both apps' feeds in one calendar)."""
    today = today or datetime.now(UTC).date()
    window = Window(datetime.combine(today - timedelta(days=past_days), time.min, UTC), datetime.combine(today + timedelta(days=future_days), time.max, UTC))
    wanted_tags = tag_ids(db, tags)
    entries: list[ical.Event] = []
    if media in ("all", "movie"):
        for e in movie_events(db, window, unmonitored, wanted_tags, release_types):
            day = date.fromisoformat(e["start"])
            entries.append(
                ical.Event(
                    uid=f"Mastarr_movie_{e['movie_id']}_{e['release_type']}",
                    start=day,
                    end=day + timedelta(days=1),
                    summary=f"{e['title']} {_RELEASE[e['release_type']][1]}",
                    status="TENTATIVE" if e["status"] == "announced" else "CONFIRMED",
                    description=e["overview"],
                    categories=[e["studio"]] if e["studio"] else [],
                )
            )
    if media in ("all", "tv"):
        for e in episode_events(db, window, unmonitored, wanted_tags, premieres_only):
            if e["series_type"] == "daily":
                summary = f"{e['title']} - {e['episode_title'] or 'TBA'}"
            else:
                summary = f"{e['title']} - {e['season_number']}x{e['episode_number']:02d} - {e['episode_title'] or 'TBA'}"
            start: date | datetime
            end: date | datetime | None
            if as_all_day or e["all_day"]:
                start = date.fromisoformat(e["start"][:10])
                end = start + timedelta(days=1)
            else:
                start = datetime.fromisoformat(e["start"])
                end = datetime.fromisoformat(e["end"]) if e["end"] else None
            entries.append(
                ical.Event(
                    uid=f"Mastarr_episode_{e['episode_id']}",
                    start=start,
                    end=end,
                    summary=summary,
                    status="CONFIRMED" if e["has_file"] else "TENTATIVE",
                    description=e["overview"],
                    categories=[e["network"]] if e["network"] else [],
                )
            )
    return ical.calendar("-//mastarr//Mastarr//EN", "Mastarr Calendar", entries)
