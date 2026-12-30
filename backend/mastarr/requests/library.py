"""Approved requests into the library (spec: "A movie request creates or monitors the movie in our library and triggers
a search. A TV request creates or monitors the series with only the requested seasons monitored").

Ported from Seerr server/subscriber/MediaRequestSubscriber.ts (sendToRadarr, sendToSonarr): the request's overrides,
else the defaults from Settings > Requests; a title already in the library is monitored and searched instead of added;
anything that goes wrong marks the request failed and tells the requester and the admins.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.commands import commands
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError
from mastarr.models import QualityProfileRow, RootFolderRow
from mastarr.models.media import MediaRow
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.movies import service as movies
from mastarr.requests import service
from mastarr.settings.sections import RequestSettings
from mastarr.tv import service as tv_service

log = logging.getLogger(__name__)


class SendError(Exception):
    pass


def _defaults(db: Session, request: MediaRequestRow) -> dict[str, Any]:
    """The request's overrides, else Settings > Requests, else the first root folder and profile of the type."""
    config = settings.get(db, RequestSettings)
    media_type = request.media_type
    root = request.root_folder or (config.movie_root_folder if media_type == "movie" else config.tv_root_folder)
    if not root:
        first = db.query(RootFolderRow).filter_by(media_type=media_type).order_by(RootFolderRow.id).first()
        root = first.path if first is not None else ""
    profile_id = request.profile_id or (config.movie_profile_id if media_type == "movie" else config.tv_profile_id)
    if not profile_id or db.get(QualityProfileRow, profile_id) is None:
        first_profile = db.query(QualityProfileRow).filter_by(media_type=media_type).order_by(QualityProfileRow.id).first()
        profile_id = first_profile.id if first_profile is not None else None
    if not root:
        raise SendError(f"There is no {'movie' if media_type == 'movie' else 'TV'} root folder. Add one in Settings > Media Management.")
    if not profile_id:
        raise SendError("There is no quality profile to use.")
    return {
        "root_folder_path": root,
        "quality_profile_id": profile_id,
        "minimum_availability": request.minimum_availability or config.movie_minimum_availability,
        "series_type": request.series_type or config.tv_series_type,
        "season_folder": config.tv_season_folder,
        "monitor_new_items": config.tv_monitor_new_items,
        "tags": request.tags or [],
    }


def _validation_message(errors: list[dict[str, str]]) -> str:
    return "; ".join(e.get("message", "") for e in errors) or "The library refused it"


def _send_movie(db: Session, request: MediaRequestRow, tmdb_id: int) -> list[tuple[str, dict[str, Any]]]:
    existing = service.library_title(db, "movie", tmdb_id)
    if existing is not None:
        existing.monitored = True
        db.flush()
        log.info("Movie %s is already in the library; monitoring and searching it", tmdb_id)
        return [("movies_search", {"movie_ids": [existing.id], "user_invoked": False})]
    options = _defaults(db, request)
    try:
        row = movies.add_movie(
            db,
            tmdb_id=tmdb_id,
            quality_profile_id=options["quality_profile_id"],
            root_folder_path=options["root_folder_path"],
            monitored=True,
            minimum_availability=options["minimum_availability"],
            tags=options["tags"],
            search_for_movie=True,
        )
    except movies.MovieValidationError as e:
        raise SendError(_validation_message(e.errors)) from e
    return [("refresh_movie", {"movie_ids": [row.id]})]


def _send_series(db: Session, request: MediaRequestRow, tmdb_id: int) -> list[tuple[str, dict[str, Any]]]:
    seasons = sorted(s.season_number for s in request.seasons)
    existing = service.library_title(db, "tv", tmdb_id)
    if existing is not None:
        existing.monitored = True
        for number in seasons:
            if any(s["season_number"] == number for s in existing.seasons or []):
                tv_service.set_season_monitored(db, existing, number, True)
            else:  # TMDB hasn't listed the season yet: it is monitored when it appears
                existing.seasons = [*(existing.seasons or []), {"season_number": number, "monitored": True}]
        db.flush()
        log.info("Series %s is already in the library; monitoring and searching seasons %s", tmdb_id, seasons)
        return [("episode_search", {"series_id": existing.id, "season_number": n, "user_invoked": False}) for n in seasons]
    options = _defaults(db, request)
    try:
        row = tv_service.add_series(
            db,
            tmdb_id=tmdb_id,
            quality_profile_id=options["quality_profile_id"],
            root_folder_path=options["root_folder_path"],
            monitored=True,
            series_type=options["series_type"],
            season_folder=options["season_folder"],
            tags=options["tags"],
            monitor="skip",
            monitor_new_items=options["monitor_new_items"],
            search_for_missing_episodes=True,
            monitored_seasons=seasons,
        )
    except tv_service.SeriesValidationError as e:
        raise SendError(_validation_message(e.errors)) from e
    return [("refresh_series", {"series_ids": [row.id]})]


async def send(request_id: int) -> bool:
    """Send an approved request to the library. Returns False (and marks the request failed) when it couldn't be."""
    info = await db_call(lambda db: _load(db, request_id))
    if info is None:
        return False
    media_type, tmdb_id = info
    try:
        tmdb = await metadata_service.client()
        country = await db_call(metadata_service.certification_country)
        await lookup.fetch(tmdb, media_type, tmdb_id, country, full=True)  # the library needs the full metadata stored
    except TmdbError as e:
        message = f"TMDB: {e}"
        await db_call(lambda db: _fail(db, request_id, message))
        return False

    def apply(db: Session) -> list[tuple[str, dict[str, Any]]]:
        request = db.get(MediaRequestRow, request_id)
        if request is None or request.status != MediaRequestStatus.APPROVED:
            return []
        try:
            return _send_movie(db, request, tmdb_id) if media_type == "movie" else _send_series(db, request, tmdb_id)
        except SendError as e:
            service.mark_failed(db, request, str(e))
            log.warning("Couldn't send request %s to the library: %s", request_id, e)
            return []

    try:
        follow_ups = await db_call(apply)
    except Exception as e:  # noqa: BLE001
        log.exception("Couldn't send request %s to the library", request_id)
        message = f"Unexpected error: {e}"
        await db_call(lambda db: _fail(db, request_id, message))
        return False
    for name, body in follow_ups:
        commands.push(name, body, trigger="system")
    return bool(follow_ups)


def _load(db: Session, request_id: int) -> tuple[str, int] | None:
    request = db.get(MediaRequestRow, request_id)
    media = db.get(MediaRow, request.media_id) if request is not None else None
    if request is None or media is None or request.status != MediaRequestStatus.APPROVED:
        return None
    return request.media_type, media.tmdb_id


def _fail(db: Session, request_id: int, message: str) -> None:
    request = db.get(MediaRequestRow, request_id)
    if request is not None:
        service.mark_failed(db, request, message)
