"""Requests (Seerr's /request routes): list with filters, counts for the sidebar badge, create, approve, decline,
retry and delete. Users see their own requests; request managers see everyone's."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, selectinload

from mastarr.auth.deps import Principal, current_principal, current_user
from mastarr.auth.permissions import Permission
from mastarr.db import get_db, utcnow
from mastarr.downloadclients.service import current_queue
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import EpisodeRow, MovieMetadataRow, SeriesMetadataRow, User
from mastarr.models.history import HistoryEventType, HistoryRow
from mastarr.models.media import MediaRow
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.requests import library
from mastarr.requests import service as requests

router = APIRouter(tags=["requests"])

R = MediaRequestStatus

# Mastarr: finished requests (available, declined) leave the Requests page a week after they finished. The rows stay:
# quotas, the title pages, Server Stats and achievements still read them. Failed ones stay until retried or deleted.
SHOWN_FOR = timedelta(days=7)


def _on_the_page(query: Any) -> Any:
    finished = MediaRequestRow.status.in_([R.COMPLETED, R.DECLINED])
    return query.filter(~(finished & (MediaRequestRow.updated_at < utcnow() - SHOWN_FOR)))


def _manager(user: User) -> bool:
    return requests.can(user, Permission.MANAGE_REQUESTS)


def _person(user: User | None) -> dict[str, Any] | None:
    return {"id": user.id, "name": user.name, "avatar": user.avatar} if user is not None else None


FINISHED_TRACKING = {"imported", "failed", "ignored"}


def download(db: Session, request: MediaRequestRow, media: MediaRow | None) -> dict[str, Any] | None:
    """Where a processing request's title stands in the download client's queue (Mastarr's addition; Seerr shows the
    *arr's queue the same way): downloading with progress, queued, paused or importing, or nothing on its way yet."""
    if media is None:
        return None
    title = requests.library_title(db, request.media_type, media.tmdb_id)
    if title is None:
        return None
    key = "movie_id" if request.media_type == "movie" else "series_id"
    items = [
        i
        for i in current_queue().items
        if (i.get("tracked") or {}).get(key) == title.id and (i.get("tracked") or {}).get("state") not in FINISHED_TRACKING
    ]
    if not items:
        return {"state": "waiting", "items": 0}
    size = sum(i.get("size") or 0 for i in items)
    left = sum(i.get("remaining_size") or 0 for i in items)
    statuses = {i.get("status") for i in items}
    if all(i.get("status") == "completed" for i in items):
        state = "importing"
    elif "downloading" in statuses or "warning" in statuses:
        state = "downloading"
    elif "queued" in statuses:
        state = "queued"
    else:
        state = "paused"
    times = [i["remaining_time"] for i in items if i.get("status") == "downloading" and i.get("remaining_time")]
    return {
        "state": state,
        "items": len(items),
        "progress": round(1 - left / size, 4) if size else None,
        "remaining_time": max(times) if times else None,
    }


def _tried(db: Session, request: MediaRequestRow, media: MediaRow) -> str | None:
    """Mastarr: why a request in the library has nothing downloading, once something was tried since it was made:
    "download_failed" (its latest download failed) or "not_found" (searched, nothing grabbed); None while it's
    still waiting for its first search."""
    title = requests.library_title(db, request.media_type, media.tmdb_id)
    if title is None:
        return None
    since = request.created_at
    column = HistoryRow.movie_id if request.media_type == "movie" else HistoryRow.series_id
    latest = (
        db.query(HistoryRow.event_type)
        .filter(column == title.id, HistoryRow.event_type.in_([HistoryEventType.GRABBED, HistoryEventType.FAILED]), HistoryRow.date >= since)
        .order_by(HistoryRow.date.desc(), HistoryRow.id.desc())
        .first()
    )
    if latest is not None:
        return "download_failed" if latest[0] == HistoryEventType.FAILED else None
    if request.media_type == "movie":
        searched = title.last_search_time
    else:
        searched = db.query(func.max(EpisodeRow.last_search_time)).filter(EpisodeRow.series_id == title.id).scalar()
    return "not_found" if searched is not None and searched >= since else None


def shown_status(db: Session, request: MediaRequestRow, media: MediaRow | None) -> tuple[str, dict[str, Any] | None]:
    """The Requests page's status and download: Seerr's lifecycle (`display_status`), with Mastarr splitting
    "processing" by what the download client and history say: "queued" (on its way), "download_failed", "not_found",
    or "processing" (waiting for its first search)."""
    shown = requests.display_status(request, media)
    if shown not in ("processing", "partially_available") or media is None:
        return shown, None
    progress = download(db, request, media)
    if shown == "processing":
        if progress is not None and progress["state"] != "waiting":
            return "queued", progress
        tried = _tried(db, request, media)
        if tried is not None:
            return tried, progress
    return shown, progress


class _Preloaded:
    """The media rows and metadata a list of requests needs, read in a few queries instead of a few per request."""

    def __init__(self, db: Session, rows: list[MediaRequestRow]) -> None:
        self.media = {m.id: m for m in db.query(MediaRow).filter(MediaRow.id.in_({r.media_id for r in rows}))} if rows else {}
        self.meta: dict[tuple[str, int], Any] = {}
        for media_type, model in (("movie", MovieMetadataRow), ("tv", SeriesMetadataRow)):
            ids = {m.tmdb_id for m in self.media.values() if m.media_type == media_type}
            for meta in db.query(model).filter(model.tmdb_id.in_(ids)).order_by(model.id) if ids else []:
                self.meta.setdefault((media_type, meta.tmdb_id), meta)  # the first, as .first() would

    def media_of(self, request: MediaRequestRow) -> MediaRow | None:
        return self.media.get(request.media_id)

    def meta_of(self, request: MediaRequestRow, media: MediaRow | None) -> Any:
        return self.meta.get(("movie" if request.media_type == "movie" else "tv", media.tmdb_id)) if media is not None else None


def resource(db: Session, request: MediaRequestRow, detailed: bool = False, preloaded: _Preloaded | None = None) -> dict[str, Any]:
    if preloaded is not None:
        media = preloaded.media_of(request)
        meta = preloaded.meta_of(request, media)
    else:
        media = db.get(MediaRow, request.media_id)
        model = MovieMetadataRow if request.media_type == "movie" else SeriesMetadataRow
        meta = db.query(model).filter_by(tmdb_id=media.tmdb_id).first() if media is not None else None
    shown, progress = shown_status(db, request, media)
    out: dict[str, Any] = {
        "id": request.id,
        "media_type": request.media_type,
        "tmdb_id": media.tmdb_id if media is not None else None,
        "title": meta.title if meta is not None else None,
        "year": meta.year if meta is not None else None,
        "poster_path": meta.poster_path if meta is not None else None,
        "backdrop_path": meta.backdrop_path if meta is not None else None,
        "status": R(request.status).name.lower(),
        "display_status": shown,
        "download": progress,
        "seasons": [{"season_number": s.season_number, "status": R(s.status).name.lower()} for s in request.seasons],
        "source": request.source,
        "requested_by": _person(db.get(User, request.requested_by_id)),
        "modified_by": _person(db.get(User, request.modified_by_id)) if request.modified_by_id else None,
        "created_at": request.created_at.isoformat(),
        "updated_at": request.updated_at.isoformat(),
        "failure": request.failure,
    }
    if detailed:
        out["overrides"] = {
            "profile_id": request.profile_id,
            "root_folder": request.root_folder,
            "minimum_availability": request.minimum_availability,
            "series_type": request.series_type,
            "tags": request.tags,
        }
    return out


Filter = Literal["all", "pending", "approved", "processing", "queued", "download_failed", "not_found", "available", "partially_available", "declined", "failed"]


@router.get("/request")
def list_requests(
    filter: Filter = Query("all"),  # noqa: A002 (Seerr's parameter name)
    media_type: Literal["all", "movie", "tv"] = Query("all"),
    source: Literal["all", "manual", "watchlist", "rss", "list"] = Query("all"),
    requested_by: int | None = Query(None),
    sort: Literal["added", "modified"] = Query("added"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db, scope="function"),
    user: User = Depends(current_user),
) -> dict[str, Any]:
    query = _on_the_page(db.query(MediaRequestRow))
    if not _manager(user):
        query = query.filter(MediaRequestRow.requested_by_id == user.id)
    elif requested_by is not None:
        query = query.filter(MediaRequestRow.requested_by_id == requested_by)
    if media_type != "all":
        query = query.filter(MediaRequestRow.media_type == media_type)
    if source != "all":
        query = query.filter(MediaRequestRow.source == source)
    if filter in ("pending", "declined", "failed"):
        query = query.filter(MediaRequestRow.status == {"pending": R.PENDING, "declined": R.DECLINED, "failed": R.FAILED}[filter])
    elif filter != "all":
        query = query.filter(MediaRequestRow.status.in_([R.APPROVED, R.COMPLETED]))
    order = MediaRequestRow.updated_at if sort == "modified" else MediaRequestRow.created_at
    rows = query.options(selectinload(MediaRequestRow.seasons)).order_by(order.desc(), MediaRequestRow.id.desc()).all()
    preloaded = _Preloaded(db, rows)
    records = [resource(db, r, preloaded=preloaded) for r in rows]
    if filter not in ("all", "pending", "declined", "failed"):
        records = [r for r in records if r["display_status"] == filter]
    total = len(records)
    start = (page - 1) * page_size
    return {"page": page, "page_size": page_size, "total": total, "records": records[start : start + page_size]}


@router.get("/request/count")
def count_requests(db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> dict[str, int]:
    query = _on_the_page(db.query(MediaRequestRow))
    if not _manager(user):
        query = query.filter(MediaRequestRow.requested_by_id == user.id)
    counts = {k: 0 for k in ("pending", "approved", "processing", "queued", "download_failed", "not_found", "partially_available", "available", "declined", "failed")}
    rows = query.all()
    preloaded = _Preloaded(db, rows)
    for row in rows:
        counts[shown_status(db, row, preloaded.media_of(row))[0]] += 1
    counts["total"] = sum(counts.values())
    return counts


@router.get("/request/quota")
def my_quota(db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> dict[str, Any]:
    return requests.quota(db, user)


class RequestIn(BaseModel):
    media_type: Literal["movie", "tv"]
    tmdb_id: int = Field(ge=1)
    seasons: list[int] | Literal["all"] | None = None
    user_id: int | None = None
    ignore_quota: bool = False
    profile_id: int | None = None
    root_folder: str | None = Field(None, max_length=1024)
    minimum_availability: Literal["announced", "inCinemas", "released"] | None = None
    series_type: Literal["standard", "daily", "anime"] | None = None
    tags: list[int] | None = None


def _error(e: requests.RequestError) -> HTTPException:
    return HTTPException(e.status_code, str(e))


@router.post("/request", status_code=201)
async def create_request(body: RequestIn, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    if principal.user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Requests are made by a signed-in user")
    user_id = principal.user.id
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    try:
        meta, details = await lookup.fetch(tmdb, body.media_type, body.tmdb_id, country)
    except TmdbNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That title wasn't found on TMDB") from e
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e
    advanced = body.model_dump(include={"profile_id", "root_folder", "minimum_availability", "series_type", "tags"})

    def create(db: Session) -> tuple[int, bool]:
        acting = db.get(User, user_id)
        assert acting is not None
        overrides = advanced if _manager(acting) else {}
        request_body = requests.RequestBody(body.media_type, body.tmdb_id, seasons=body.seasons, user_id=body.user_id, ignore_quota=body.ignore_quota, **overrides)
        row = requests.create(db, acting, request_body, meta, details)
        return row.id, row.status == R.APPROVED

    try:
        request_id, approved = await db_call(create)
    except requests.RequestError as e:
        raise _error(e) from e
    if approved:
        await library.send(request_id)
    return await db_call(lambda db: resource(db, db.get(MediaRequestRow, request_id), detailed=True))


def _load(db: Session, request_id: int, user: User) -> MediaRequestRow:
    row = db.get(MediaRequestRow, request_id)
    if row is None or (row.requested_by_id != user.id and not _manager(user)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Request not found")
    return row


@router.get("/request/{request_id}")
def get_request(request_id: int, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> dict[str, Any]:
    return resource(db, _load(db, request_id, user), detailed=_manager(user))


class ApproveIn(BaseModel):
    profile_id: int | None = None
    root_folder: str | None = Field(None, max_length=1024)
    minimum_availability: Literal["announced", "inCinemas", "released"] | None = None
    series_type: Literal["standard", "daily", "anime"] | None = None
    tags: list[int] | None = None


def _require_manager(user: User) -> None:
    if not _manager(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to do this")


@router.post("/request/{request_id}/approve")
async def approve_request(request_id: int, body: ApproveIn | None = None, user: User = Depends(current_user)) -> dict[str, Any]:
    _require_manager(user)
    overrides = body.model_dump() if body else {}

    def approve(db: Session) -> None:
        try:
            requests.approve(db, _load(db, request_id, user), db.get(User, user.id), overrides)  # type: ignore[arg-type]
        except requests.RequestError as e:
            raise _error(e) from e

    await db_call(approve)
    await library.send(request_id)
    return await db_call(lambda db: resource(db, db.get(MediaRequestRow, request_id), detailed=True))


@router.post("/request/{request_id}/decline")
def decline_request(request_id: int, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> dict[str, Any]:
    _require_manager(user)
    try:
        row = requests.decline(db, _load(db, request_id, user), user)
    except requests.RequestError as e:
        raise _error(e) from e
    return resource(db, row, detailed=True)


@router.post("/request/{request_id}/retry")
async def retry_request(request_id: int, user: User = Depends(current_user)) -> dict[str, Any]:
    """Seerr's POST /request/:id/retry: send a failed request to the library again."""
    _require_manager(user)
    await db_call(lambda db: requests.approve(db, _load(db, request_id, user), db.get(User, user.id)))  # type: ignore[arg-type]
    await library.send(request_id)
    return await db_call(lambda db: resource(db, db.get(MediaRequestRow, request_id), detailed=True))


@router.delete("/request/{request_id}", status_code=204)
def delete_request(request_id: int, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> None:
    try:
        requests.delete(db, _load(db, request_id, user), user)
    except requests.RequestError as e:
        raise _error(e) from e
