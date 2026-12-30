"""Request notifications (spec: requesters hear about approved, declined, available and failed in the app; admins hear
about new requests waiting for approval).

The events and their wording follow Seerr's MediaRequest.sendNotification (MEDIA_PENDING, MEDIA_APPROVED,
MEDIA_AUTO_APPROVED, MEDIA_AUTO_REQUESTED, MEDIA_DECLINED, MEDIA_AVAILABLE, MEDIA_FAILED).
TODO(ref): Seerr's notification agents (Discord, email, ...) and per-user notification settings; Mastarr notifies in the app only.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from mastarr import notifications
from mastarr.models import MovieMetadataRow, SeriesMetadataRow, User
from mastarr.models.media import MediaRow
from mastarr.models.request import MediaRequestRow, MediaRequestStatus


def _title(db: Session, request: MediaRequestRow) -> tuple[str, str]:
    media = db.get(MediaRow, request.media_id)
    tmdb_id = media.tmdb_id if media is not None else 0
    model = MovieMetadataRow if request.media_type == "movie" else SeriesMetadataRow
    meta = db.query(model).filter_by(tmdb_id=tmdb_id).first()
    title = f"{meta.title} ({meta.year})" if meta is not None and meta.year else (meta.title if meta is not None else f"TMDB {tmdb_id}")
    return title, f"/title/{request.media_type}/{tmdb_id}"


def _kind(request: MediaRequestRow) -> str:
    return "Movie" if request.media_type == "movie" else "Series"


def _seasons(request: MediaRequestRow) -> str:
    if request.media_type != "tv" or not request.seasons:
        return ""
    numbers = sorted(s.season_number for s in request.seasons)
    return " (season " + ", ".join(str(n) for n in numbers) + ")" if len(numbers) == 1 else " (seasons " + ", ".join(str(n) for n in numbers) + ")"


def _requester(db: Session, request: MediaRequestRow) -> str:
    user = db.get(User, request.requested_by_id)
    return user.name if user is not None else "Someone"


def request_created(db: Session, request: MediaRequestRow, meta: dict[str, Any]) -> None:
    title, link = _title(db, request)
    who = _requester(db, request)
    origin = {"watchlist": " from their Plex watchlist", "rss": " from a watchlist feed"}.get(request.source, "")
    if request.status == MediaRequestStatus.PENDING:
        notifications.notify_admins(db, "request.pending", f"{_kind(request)} request: {title}", f"{who} requested {title}{_seasons(request)}{origin}.", "/requests?filter=pending")
    if request.source != "manual":
        notifications.notify(db, request.requested_by_id, "request.auto", f"Requested from your watchlist: {title}", None, link)


def request_approved(db: Session, request: MediaRequestRow) -> None:
    title, link = _title(db, request)
    notifications.notify(db, request.requested_by_id, "request.approved", f"Request approved: {title}", f"Your request for {title}{_seasons(request)} was approved.", link)


def request_declined(db: Session, request: MediaRequestRow) -> None:
    title, link = _title(db, request)
    notifications.notify(db, request.requested_by_id, "request.declined", f"Request declined: {title}", f"Your request for {title}{_seasons(request)} was declined.", link)


def request_available(db: Session, request: MediaRequestRow) -> None:
    title, link = _title(db, request)
    notifications.notify(db, request.requested_by_id, "request.available", f"Now available: {title}", f"{title}{_seasons(request)} is ready to watch.", link)


def request_failed(db: Session, request: MediaRequestRow, message: str) -> None:
    title, link = _title(db, request)
    notifications.notify(db, request.requested_by_id, "request.failed", f"Request failed: {title}", "Something went wrong adding it. An admin has been told.", link)
    notifications.notify_admins(db, "request.failed", f"{_kind(request)} request failed: {title}", message, "/requests?filter=failed")
