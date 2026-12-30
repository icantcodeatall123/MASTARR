"""Requests: creating them, quotas, approval and decline, and keeping them in step with availability.

Ported from Seerr server/entity/MediaRequest.ts (createRequest: permissions, quota, duplicates, season selection,
auto-approval), server/entity/User.ts (getQuota), server/subscriber/MediaRequestSubscriber.ts (updateParentStatus,
handleRemoveParentUpdate) and server/subscriber/MediaSubscriber.ts (updateChildRequestStatus,
updateRelatedMediaRequest). Mastarr adds the spec's per-user content rules (minimum IMDb rating and votes, allowed
certifications) and blocks titles that are already available. Sending approved requests to the library is in
`mastarr.requests.library`; messages are in `mastarr.requests.notify`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.auth.permissions import Permission, has_permission
from mastarr.db import utcnow
from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow, User
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus, SeasonRequestRow
from mastarr.realtime import broker
from mastarr.requests import notify
from mastarr.settings.sections import UserDefaultSettings

log = logging.getLogger(__name__)

S = MediaStatus
R = MediaRequestStatus


class RequestError(Exception):
    status_code = 400


class RequestPermissionError(RequestError):
    status_code = 403


class QuotaRestrictedError(RequestError):
    status_code = 403


class DuplicateMediaRequestError(RequestError):
    status_code = 409


class NoSeasonsAvailableError(RequestError):
    status_code = 409


class BlocklistedMediaError(RequestError):
    status_code = 403


class AlreadyAvailableError(RequestError):
    status_code = 409


class ContentRuleError(RequestError):
    status_code = 403


def can(user: User, *permissions: Permission) -> bool:
    return has_permission(list(permissions), int(user.permissions), type="or")


# -- quotas (User.getQuota) --------------------------------------------------------------------------------------------


def quota(db: Session, user: User) -> dict[str, dict[str, Any]]:
    """Mastarr adds request karma (Settings > Requests): people who watch what they request get extra requests."""
    from mastarr.serverstats.extras import karma_for

    defaults = settings.get(db, UserDefaultSettings)
    can_bypass = can(user, Permission.MANAGE_USERS)
    out: dict[str, dict[str, Any]] = {}
    karma: int | None = None
    for media_type, user_limit, user_days, default in (
        ("movie", user.movie_quota_limit, user.movie_quota_days, defaults.movie_quota),
        ("tv", user.tv_quota_limit, user.tv_quota_days, defaults.tv_quota),
    ):
        limit = 0 if can_bypass else (user_limit if user_limit is not None else (default.quota_limit or 0))
        bonus = 0
        if limit:
            karma = karma_for(db, user) if karma is None else karma
            bonus = karma
            limit += bonus
        days = user_days if user_days is not None else default.quota_days
        used = 0
        if limit:
            query = db.query(MediaRequestRow).filter(
                MediaRequestRow.requested_by_id == user.id,
                MediaRequestRow.media_type == media_type,
                MediaRequestRow.status != R.DECLINED,
                MediaRequestRow.ignore_quota.is_(False),
            )
            if days:
                query = query.filter(MediaRequestRow.created_at > utcnow() - timedelta(days=days))
            if media_type == "movie":
                used = query.count()
            else:
                ids = [r.id for r in query.with_entities(MediaRequestRow.id)]
                used = (db.query(func.count(SeasonRequestRow.id)).filter(SeasonRequestRow.request_id.in_(ids)).scalar() or 0) if ids else 0
        out[media_type] = {
            "days": days,
            "limit": limit,
            "used": used,
            "remaining": max(0, limit - used) if limit else None,
            "restricted": bool(limit and limit - used <= 0),
        }
        if bonus:
            out[media_type]["karma"] = bonus
    return out


# -- content rules (Mastarr) -------------------------------------------------------------------------------------------


def content_rule_failure(user: User, meta: dict[str, Any]) -> str | None:
    """The user's minimum IMDb rating and votes and allowed certifications, against the stored metadata resource."""
    imdb = (meta.get("ratings") or {}).get("imdb") or {}
    if user.min_imdb_rating:
        rating = imdb.get("value")
        if rating is None or float(rating) < float(user.min_imdb_rating):
            return f"IMDb rating {rating if rating is not None else 'unknown'} is below {user.min_imdb_rating}"
    if user.min_imdb_votes:
        votes = imdb.get("votes")
        if votes is None or int(votes) < int(user.min_imdb_votes):
            return f"IMDb votes {votes if votes is not None else 'unknown'} are below {user.min_imdb_votes}"
    allowed = [c.upper() for c in user.allowed_certifications or []]
    if allowed:
        certification = (meta.get("certification") or "").upper()
        if certification not in allowed:
            return f"Certification {certification or 'unrated'} isn't allowed"
    return None


# -- creating a request (MediaRequest.createRequest) -------------------------------------------------------------------


@dataclass
class RequestBody:
    media_type: str  # movie | tv
    tmdb_id: int
    seasons: list[int] | str | None = None  # "all" or season numbers (tv)
    user_id: int | None = None  # request on behalf of someone (MANAGE_REQUESTS)
    ignore_quota: bool = False
    profile_id: int | None = None
    root_folder: str | None = None
    minimum_availability: str | None = None
    series_type: str | None = None
    tags: list[int] | None = None


def media_row(db: Session, tmdb_id: int, media_type: str) -> MediaRow | None:
    return db.query(MediaRow).filter_by(tmdb_id=tmdb_id, media_type=media_type).one_or_none()


def library_title(db: Session, media_type: str, tmdb_id: int) -> MovieRow | SeriesRow | None:
    if media_type == "movie":
        return db.query(MovieRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id == tmdb_id).first()
    return db.query(SeriesRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesMetadataRow.tmdb_id == tmdb_id).first()


def _auto_approve(user: User, media_type: str) -> bool:
    specific = Permission.AUTO_APPROVE_MOVIE if media_type == "movie" else Permission.AUTO_APPROVE_TV
    return can(user, Permission.AUTO_APPROVE, specific, Permission.MANAGE_REQUESTS)


def create(
    db: Session, acting: User, body: RequestBody, meta: dict[str, Any], details: dict[str, Any], *, source: str = "manual", rules_user: User | None = None
) -> MediaRequestRow:
    """Seerr's createRequest. `meta` is the stored metadata resource, `details` TMDB's details (seasons for TV).
    `rules_user` is whose content rules apply (a watchlist feed's rule set); the requester's by default."""
    requester = acting
    if body.user_id and body.user_id != acting.id:
        if not can(acting, Permission.MANAGE_USERS, Permission.MANAGE_REQUESTS):
            raise RequestPermissionError("You do not have permission to modify the request user.")
        found = db.get(User, body.user_id)
        if found is None:
            raise RequestError("That user doesn't exist.")
        requester = found

    if body.media_type == "movie" and not can(requester, Permission.REQUEST, Permission.REQUEST_MOVIE):
        raise RequestPermissionError("You do not have permission to make movie requests.")
    if body.media_type == "tv" and not can(requester, Permission.REQUEST, Permission.REQUEST_TV):
        raise RequestPermissionError("You do not have permission to make series requests.")

    quotas = quota(db, requester)
    can_bypass = can(acting, Permission.MANAGE_REQUESTS)
    ignore_quota = bool(body.ignore_quota and can_bypass and (quotas[body.media_type]["limit"] or 0) > 0)
    if not ignore_quota:
        if body.ignore_quota and not can_bypass:
            raise RequestPermissionError("You do not have permission to bypass user quota limits.")
        if quotas[body.media_type]["restricted"]:
            raise QuotaRestrictedError("Movie Quota exceeded." if body.media_type == "movie" else "Series Quota exceeded.")

    if source != "manual" or requester.content_rules_apply_manual:
        failure = content_rule_failure(rules_user or requester, meta)
        if failure:
            raise ContentRuleError(failure)

    media = media_row(db, body.tmdb_id, body.media_type)
    if media is None:
        media = MediaRow(media_type=body.media_type, tmdb_id=body.tmdb_id, tvdb_id=(details.get("external_ids") or {}).get("tvdb_id") or None, imdb_id=meta.get("imdb_id"), status=S.PENDING)
        db.add(media)
        db.flush()
    else:
        if media.status == S.BLOCKLISTED:
            raise BlocklistedMediaError("This media is blocklisted.")
        # Spec: titles already in the library with a file, or available in Plex, can't be requested again.
        if body.media_type == "movie" and media.status == S.AVAILABLE:
            raise AlreadyAvailableError(f"{meta.get('title') or 'This movie'} is already available.")
        if media.status in (S.UNKNOWN, S.DELETED):
            media.status = S.PENDING

    existing = db.query(MediaRequestRow).filter(MediaRequestRow.media_id == media.id).order_by(MediaRequestRow.id).all()
    if existing:
        if body.media_type == "movie" and existing[0].status not in (R.DECLINED, R.COMPLETED):
            raise DuplicateMediaRequestError("Request for this media already exists.")
        if any(r.requested_by_id == requester.id and r.source != "manual" and media.status != S.DELETED for r in existing):
            raise DuplicateMediaRequestError("Auto-request for this media and user already exists.")

    status = R.APPROVED if _auto_approve(acting, body.media_type) else R.PENDING
    request = MediaRequestRow(
        media_id=media.id,
        media_type=body.media_type,
        status=status,
        requested_by_id=requester.id,
        modified_by_id=acting.id if status == R.APPROVED else None,
        source=source,
        profile_id=body.profile_id,
        root_folder=body.root_folder,
        minimum_availability=body.minimum_availability,
        series_type=body.series_type,
        tags=body.tags,
        ignore_quota=ignore_quota,
    )

    if body.media_type == "tv":
        if body.seasons == "all" or body.seasons is None:
            requested = [int(s["season_number"]) for s in details.get("seasons") or [] if s.get("season_number") not in (None, 0) and (s.get("episode_count") or 0) > 0]
        else:
            requested = [int(n) for n in body.seasons]  # type: ignore[union-attr]
        requested = [n for n in requested if n > 0]  # Seerr's enableSpecialEpisodes defaults to off
        taken = {s.season_number for r in existing if r.status not in (R.DECLINED, R.COMPLETED) for s in r.seasons}
        taken |= {s.season_number for s in media.seasons if s.status not in (S.UNKNOWN, S.DELETED)}
        final = [n for n in dict.fromkeys(requested) if n not in taken]
        if not final:
            raise NoSeasonsAvailableError("No seasons available to request")
        remaining = quotas["tv"]["remaining"]
        if not ignore_quota and quotas["tv"]["limit"] and len(final) > (remaining or 0):
            raise QuotaRestrictedError("Series Quota exceeded.")
        request.seasons = [SeasonRequestRow(season_number=n, status=status) for n in final]

    db.add(request)
    db.flush()
    log.info("%s requested %s (%s)", requester.name, meta.get("title"), "approved" if status == R.APPROVED else "pending")
    if status == R.APPROVED:
        update_parent_status(db, request)
    _publish(request)
    notify.request_created(db, request, meta)
    return request


# -- status changes ----------------------------------------------------------------------------------------------------


def _publish(request: MediaRequestRow) -> None:
    broker.publish("request.updated", {"id": request.id, "status": request.status, "requested_by_id": request.requested_by_id}, audience="all")


def update_parent_status(db: Session, request: MediaRequestRow) -> None:
    """MediaRequestSubscriber.updateParentStatus."""
    media = db.get(MediaRow, request.media_id)
    if media is None:
        return
    if request.status == R.APPROVED and media.status not in (S.AVAILABLE, S.PARTIALLY_AVAILABLE, S.PROCESSING):
        media.status = S.PROCESSING
    if media.media_type == "movie" and request.status == R.DECLINED and media.status != S.DELETED:
        media.status = S.UNKNOWN
    if media.media_type == "tv" and request.status == R.DECLINED:
        if media.status == S.PENDING:
            pending = db.query(MediaRequestRow).filter(MediaRequestRow.media_id == media.id, MediaRequestRow.status == R.PENDING, MediaRequestRow.id != request.id).count()
            if pending == 0:
                media.status = S.UNKNOWN
        for season_request in request.seasons:
            season_request.status = R.DECLINED
            season = next((s for s in media.seasons if s.season_number == season_request.season_number), None)
            if season is not None and season.status == S.PENDING:
                others = (
                    db.query(SeasonRequestRow)
                    .join(MediaRequestRow, SeasonRequestRow.request_id == MediaRequestRow.id)
                    .filter(
                        MediaRequestRow.media_id == media.id,
                        MediaRequestRow.id != request.id,
                        MediaRequestRow.status.notin_([R.DECLINED, R.COMPLETED]),
                        SeasonRequestRow.season_number == season.season_number,
                    )
                    .count()
                )
                if others == 0:
                    season.status = S.UNKNOWN
    if media.media_type == "tv" and request.status == R.APPROVED:
        for season_request in request.seasons:
            season_request.status = R.APPROVED
    db.flush()


def approve(db: Session, request: MediaRequestRow, admin: User, overrides: dict[str, Any] | None = None) -> MediaRequestRow:
    if request.status not in (R.PENDING, R.DECLINED, R.FAILED):
        raise RequestError("Only pending, declined or failed requests can be approved.")
    for key, value in (overrides or {}).items():
        if value is not None and key in ("profile_id", "root_folder", "minimum_availability", "series_type", "tags"):
            setattr(request, key, value)
    request.status, request.modified_by_id, request.failure = R.APPROVED, admin.id, None
    update_parent_status(db, request)
    _publish(request)
    notify.request_approved(db, request)
    return request


def decline(db: Session, request: MediaRequestRow, admin: User) -> MediaRequestRow:
    if request.status != R.PENDING:
        raise RequestError("Only pending requests can be declined.")
    request.status, request.modified_by_id = R.DECLINED, admin.id
    update_parent_status(db, request)
    _publish(request)
    notify.request_declined(db, request)
    return request


def mark_failed(db: Session, request: MediaRequestRow, message: str) -> None:
    request.status, request.failure = R.FAILED, message[:2000]
    _publish(request)
    notify.request_failed(db, request, message)


def delete(db: Session, request: MediaRequestRow, user: User) -> None:
    """DELETE /request/:id: requesters may remove their own pending requests; request managers any."""
    if not can(user, Permission.MANAGE_REQUESTS) and (request.requested_by_id != user.id or request.status != R.PENDING):
        raise RequestPermissionError("You can only remove your own pending requests.")
    media_id, season_numbers = request.media_id, {s.season_number for s in request.seasons}
    db.delete(request)
    db.flush()
    handle_remove_parent_update(db, media_id, season_numbers)
    broker.publish("request.updated", {"id": request.id, "deleted": True}, audience="all")


def handle_remove_parent_update(db: Session, media_id: int, removed_seasons: set[int]) -> None:
    """MediaRequestSubscriber.handleRemoveParentUpdate."""
    media = db.get(MediaRow, media_id)
    if media is None:
        return
    requests = db.query(MediaRequestRow).filter_by(media_id=media_id).all()
    active = [r for r in requests if r.status not in (R.COMPLETED, R.DECLINED)]
    if not active and media.status not in (S.AVAILABLE, S.PARTIALLY_AVAILABLE):
        media.status = S.DELETED if any(r.status == R.COMPLETED for r in requests) else S.UNKNOWN
    if media.media_type == "tv":
        active_seasons = {s.season_number for r in active for s in r.seasons}
        for season in media.seasons:
            if season.status in (S.PENDING, S.PROCESSING) and season.season_number in removed_seasons and season.season_number not in active_seasons:
                season.status = S.UNKNOWN
    db.flush()


def media_changed(db: Session, media: MediaRow, previous_status: int | None, previous_seasons: dict[int, int]) -> None:
    """MediaSubscriber: pending requests of a title that became available are approved; approved or failed requests
    whose title (or every requested season) is now available are completed, and the requester hears about it."""
    if media.status == S.AVAILABLE and previous_status == S.PENDING:
        for request in db.query(MediaRequestRow).filter_by(media_id=media.id, status=R.PENDING):
            request.status = R.APPROVED
            _publish(request)
    seasons_changed = media.media_type == "tv" and any(previous_seasons.get(s.season_number) != s.status for s in media.seasons)
    if not ((media.status != previous_status or seasons_changed) and media.status in (S.PARTIALLY_AVAILABLE, S.AVAILABLE, S.DELETED)):
        return
    for request in db.query(MediaRequestRow).filter(MediaRequestRow.media_id == media.id, MediaRequestRow.status.in_([R.APPROVED, R.FAILED])):
        complete = False
        if media.media_type == "movie":
            complete = media.status in (S.AVAILABLE, S.DELETED)
        else:
            results = []
            for season_request in request.seasons:
                season = next((s for s in media.seasons if s.season_number == season_request.season_number), None)
                if season is None:
                    results.append(False)
                    continue
                changed = season.status != previous_seasons.get(season.season_number)
                if (changed or season_request.status == R.COMPLETED) and season.status in (S.AVAILABLE, S.DELETED):
                    season_request.status = R.COMPLETED
                    results.append(True)
                else:
                    results.append(False)
            complete = bool(results) and all(results)
        if complete:
            request.status = R.COMPLETED
            _publish(request)
            if media.status != S.DELETED:
                notify.request_available(db, request)
    db.flush()


# -- reading -------------------------------------------------------------------------------------------------------


def display_status(request: MediaRequestRow, media: MediaRow | None) -> str:
    """The spec's lifecycle: pending approval, approved, declined, processing, partially available, available, failed."""
    if request.status == R.PENDING:
        return "pending"
    if request.status == R.DECLINED:
        return "declined"
    if request.status == R.FAILED:
        return "failed"
    if media is not None and media.media_type == "tv" and request.status == R.COMPLETED:
        return "available"
    if media is not None:
        if media.status == S.AVAILABLE or request.status == R.COMPLETED:
            return "available"
        if media.status == S.PARTIALLY_AVAILABLE:
            return "partially_available"
        if media.status == S.PROCESSING:
            return "processing"
    return "approved"

