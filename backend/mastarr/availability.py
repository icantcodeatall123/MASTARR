"""Title availability (Seerr's media status): what Plex has, what the library has, what is being processed.

Ported from Seerr server/lib/scanners/baseScanner.ts (processMovie, processShow) without the 4K and Jellyfin branches,
and its Radarr/Sonarr scanners (processRadarrMovie, processSonarrSeries), which Mastarr runs against its own library
after every import (spec: "After every import or upgrade ... mark the item available").
TODO(ref): Seerr's deferred status resets (declineRequestsOnStatusReset) and the availability-sync job that marks titles
deleted from Plex aren't ported; specials are left out of season availability (Seerr's enableSpecialEpisodes default).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from mastarr.db import utcnow
from mastarr.models import EpisodeRow, MovieFileRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.models.media import MediaRow, MediaSeasonRow, MediaStatus
from mastarr.realtime import broker

log = logging.getLogger(__name__)

S = MediaStatus


@dataclass
class ProcessableSeason:
    season_number: int
    episodes: int
    total_episodes: int
    processing: bool = False


def get(db: Session, tmdb_id: int, media_type: str) -> MediaRow | None:
    return db.query(MediaRow).filter_by(tmdb_id=tmdb_id, media_type=media_type).one_or_none()


def _published(row: MediaRow) -> None:
    broker.publish("media.updated", {"tmdb_id": row.tmdb_id, "media_type": row.media_type, "status": row.status}, audience="all")


def _changed(db: Session, row: MediaRow, previous_status: int | None, previous_seasons: dict[int, int], force: bool = False) -> bool:
    """Requests follow the title's availability (Seerr's MediaSubscriber). Nothing happens (no request update, no
    `media.updated` event) when the status and season statuses are unchanged, which a daily sync mostly finds."""
    from mastarr.requests import service as requests

    if not force and row.status == previous_status and {s.season_number: s.status for s in row.seasons} == previous_seasons:
        return False
    requests.media_changed(db, row, previous_status, previous_seasons)
    _published(row)
    return True


def process_movie(
    db: Session,
    tmdb_id: int,
    *,
    media_added_at: datetime | None = None,
    rating_key: str | None = None,
    jellyfin_id: str | None = None,
    imdb_id: str | None = None,
    processing: bool = False,
    has_file: bool = True,
    title: str = "Unknown Title",
) -> MediaRow | None:
    """BaseScanner.processMovie."""
    existing = get(db, tmdb_id, "movie")
    if existing is not None:
        changed = False
        previous = existing.status
        abandoned = not processing and not has_file
        if previous != S.AVAILABLE:
            if not processing and has_file:
                existing.status = S.AVAILABLE
            elif abandoned and previous == S.PROCESSING:
                existing.status = S.UNKNOWN
            elif processing:
                existing.status = S.DELETED if previous == S.DELETED else S.PROCESSING
            if existing.status != previous:
                if media_added_at:
                    existing.media_added_at = media_added_at
                changed = True
        if not changed and not existing.media_added_at and media_added_at:
            existing.media_added_at = media_added_at
            changed = True
        if rating_key and existing.rating_key != rating_key:
            existing.rating_key = rating_key
            changed = True
        if jellyfin_id and existing.jellyfin_id != jellyfin_id:
            existing.jellyfin_id = jellyfin_id
            changed = True
        if imdb_id and not existing.imdb_id:
            existing.imdb_id = imdb_id
            changed = True
        if changed:
            log.info("Media for %s exists. Changes were detected and the title will be updated.", title)
            db.flush()
            _changed(db, existing, previous, {}, force=True)
        return existing
    if not processing and not has_file:
        return None
    row = MediaRow(
        media_type="movie",
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        status=S.PROCESSING if processing else S.AVAILABLE,
        media_added_at=media_added_at,
        rating_key=rating_key,
        jellyfin_id=jellyfin_id,
    )
    db.add(row)
    db.flush()
    log.info("Saved new media: %s", title)
    _published(row)
    return row


def _season_status(season: ProcessableSeason, existing: int | None) -> int:
    """The season status rules of BaseScanner.processShow (existing season, or a new one when `existing` is None)."""
    complete = season.total_episodes == season.episodes and season.episodes > 0
    if existing is None:
        if complete:
            return S.AVAILABLE
        if season.episodes > 0:
            return S.PARTIALLY_AVAILABLE
        return S.PROCESSING if season.processing else S.UNKNOWN
    if complete or existing == S.AVAILABLE:
        return S.AVAILABLE
    if season.episodes > 0:
        return S.PARTIALLY_AVAILABLE
    if season.processing and existing != S.DELETED:
        return S.PROCESSING
    if not season.processing and season.episodes == 0 and existing == S.PROCESSING:
        return S.UNKNOWN
    return existing


def process_show(
    db: Session,
    tmdb_id: int,
    tvdb_id: int | None,
    seasons: list[ProcessableSeason],
    *,
    media_added_at: datetime | None = None,
    rating_key: str | None = None,
    jellyfin_id: str | None = None,
    title: str = "Unknown Title",
) -> MediaRow:
    """BaseScanner.processShow."""
    media = get(db, tmdb_id, "tv")
    available_before = sum(1 for s in media.seasons if s.status == S.AVAILABLE) if media is not None else 0
    previous_status = media.status if media is not None else None
    previous_seasons = {s.season_number: s.status for s in media.seasons} if media is not None else {}
    new_seasons: list[MediaSeasonRow] = []
    for raw in seasons:
        # Files can't promote a season the provider reports as empty.
        season = raw if raw.total_episodes > 0 else ProcessableSeason(raw.season_number, 0, raw.total_episodes, raw.processing)
        existing = next((s for s in media.seasons if s.season_number == season.season_number), None) if media is not None else None
        if media is not None and season.episodes > 0 and rating_key and media.rating_key != rating_key:
            media.rating_key = rating_key
        if media is not None and season.episodes > 0 and jellyfin_id and media.jellyfin_id != jellyfin_id:
            media.jellyfin_id = jellyfin_id
        if existing is not None:
            existing.status = _season_status(season, existing.status)
        else:
            new_seasons.append(MediaSeasonRow(season_number=season.season_number, status=_season_status(season, None)))

    scanned = {s.season_number: s for s in seasons}

    def counts(season: MediaSeasonRow) -> bool:
        found = scanned.get(season.season_number)
        return found.total_episodes > 0 if found is not None else season.status != S.UNKNOWN

    if media is not None:
        media.seasons.extend(new_seasons)
        available_now = sum(1 for s in media.seasons if s.status == S.AVAILABLE)
        if available_now > available_before:
            media.last_season_change = utcnow()
            if media_added_at:
                media.media_added_at = media_added_at
        if not media.media_added_at and media_added_at:
            media.media_added_at = media_added_at
        if tvdb_id and not media.tvdb_id:
            media.tvdb_id = tvdb_id
        rollup = [s for s in media.seasons if s.season_number != 0 and counts(s)]
        if rollup and all(s.status == S.AVAILABLE for s in rollup):
            media.status = S.AVAILABLE
        elif any(s.status in (S.PARTIALLY_AVAILABLE, S.AVAILABLE) for s in media.seasons):
            media.status = S.PARTIALLY_AVAILABLE
        elif (not seasons and media.status != S.DELETED) or any(s.status == S.PROCESSING for s in media.seasons):
            media.status = S.PROCESSING
        elif media.status != S.DELETED:
            media.status = S.UNKNOWN
        db.flush()
        if _changed(db, media, previous_status, previous_seasons):
            log.info("Updating existing title: %s", title)
        return media

    rollup = [s for s in new_seasons if s.season_number != 0 and (scanned[s.season_number].total_episodes if s.season_number in scanned else 0) > 0]
    if rollup and all(s.status == S.AVAILABLE for s in rollup):
        status = S.AVAILABLE
    elif any(s.status in (S.PARTIALLY_AVAILABLE, S.AVAILABLE) for s in new_seasons):
        status = S.PARTIALLY_AVAILABLE
    elif any(s.status == S.PROCESSING for s in new_seasons):
        status = S.PROCESSING
    else:
        status = S.UNKNOWN
    shown = any(s.status in (S.PARTIALLY_AVAILABLE, S.AVAILABLE) for s in new_seasons)
    media = MediaRow(media_type="tv", tmdb_id=tmdb_id, tvdb_id=tvdb_id, media_added_at=media_added_at, rating_key=rating_key if shown else None, jellyfin_id=jellyfin_id if shown else None, status=status, seasons=new_seasons)
    db.add(media)
    db.flush()
    log.info("Saved %s", title)
    _published(media)
    return media


# -- the library (Seerr's Radarr and Sonarr scanners, run on Mastarr's own movies and series) ---------------------------


def sync_movie(db: Session, movie_id: int) -> MediaRow | None:
    """processRadarrMovie: a monitored movie without a file is processing; one with a file is available."""
    row = db.get(MovieRow, movie_id)
    meta = db.get(MovieMetadataRow, row.movie_metadata_id) if row is not None else None
    if row is None or meta is None:
        return None
    has_file = db.query(MovieFileRow.id).filter_by(movie_id=movie_id).first() is not None
    return process_movie(db, meta.tmdb_id, imdb_id=meta.imdb_id, processing=not has_file and row.monitored, has_file=has_file, title=meta.title)


def sync_series(db: Session, series_id: int) -> MediaRow | None:
    """processSonarrSeries: per season, episodes with files out of every episode; monitored seasons without files are processing."""
    row = db.get(SeriesRow, series_id)
    meta = db.get(SeriesMetadataRow, row.series_metadata_id) if row is not None else None
    if row is None or meta is None:
        return None
    episodes = db.query(EpisodeRow.season_number, EpisodeRow.episode_file_id).filter(EpisodeRow.series_id == series_id, EpisodeRow.season_number > 0).all()
    monitored = {s["season_number"]: bool(s.get("monitored")) for s in row.seasons or []}
    seasons: list[ProcessableSeason] = []
    for number in sorted({n for n, _ in episodes}):
        in_season = [file_id for n, file_id in episodes if n == number]
        with_files = sum(1 for file_id in in_season if file_id)
        seasons.append(ProcessableSeason(number, with_files, len(in_season), processing=monitored.get(number, False) and with_files == 0))
    return process_show(db, meta.tmdb_id, meta.tvdb_id, seasons, title=meta.title)


def statuses(db: Session, media_type: str, tmdb_ids: list[int]) -> dict[int, MediaRow]:
    if not tmdb_ids:
        return {}
    return {m.tmdb_id: m for m in db.query(MediaRow).filter(MediaRow.media_type == media_type, MediaRow.tmdb_id.in_(tmdb_ids))}


def resource(row: MediaRow | None) -> dict[str, object] | None:
    if row is None:
        return None
    return {
        "status": MediaStatus(row.status).name.lower(),
        "rating_key": row.rating_key,
        "media_added_at": row.media_added_at.isoformat() if row.media_added_at else None,
        "seasons": [{"season_number": s.season_number, "status": MediaStatus(s.status).name.lower()} for s in row.seasons] if row.media_type == "tv" else [],
    }


SYNC_TASK = "library_availability"


def sync_all() -> None:
    """Every library title's availability (Seerr's Radarr and Sonarr scans), e.g. for titles added before requests."""
    from mastarr.db import session_scope

    with session_scope() as db:
        for (movie_id,) in db.query(MovieRow.id).all():
            sync_movie(db, movie_id)
        for (series_id,) in db.query(SeriesRow.id).all():
            sync_series(db, series_id)


def register() -> None:
    from datetime import timedelta

    from mastarr.scheduler import scheduler

    scheduler.register(SYNC_TASK, "Sync library availability", timedelta(days=1), sync_all, live="Syncing library availability")
