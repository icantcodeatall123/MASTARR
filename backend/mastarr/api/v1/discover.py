"""Discover rows and the title detail page, for every signed-in user (Seerr's /discover, /movie/:id and /tv/:id)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from mastarr import comingsoon, memo, occasions
from mastarr.api.v1.requests import resource as request_resource
from mastarr.auth.deps import Principal, current_principal
from mastarr.auth.permissions import Permission, has_permission
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.metadata import discover, lookup, oscars, similar
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import MovieMetadataRow, SeriesMetadataRow
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.requests import service as requests

router = APIRouter(prefix="/discover", tags=["discover"])

RowKind = Literal["blockbusters", "trending", "movies", "tv", "tv-airing", "movies-upcoming", "tv-upcoming", "movie-genre", "tv-genre", "studio", "network"]


def _tmdb_error(e: TmdbError) -> HTTPException:
    if isinstance(e, TmdbNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Not found on TMDB")
    return HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}")


@router.get("/rows")
def rows(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    return discover.rows(db)


@router.get("/onthisday")
async def on_this_day(_: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    """Movies first released on today's date that you don't have (Settings > Extras > On This Day)."""
    if not (await db_call(occasions.extras)).on_this_day:
        return []
    return await discover.on_this_day_row(occasions.today())


@router.get("/padding")
async def letterboxd_padding(all: bool = Query(False), principal: Principal = Depends(current_principal)) -> list[dict[str, Any]]:  # noqa: A002
    """Short films you don't have and haven't seen, which Letterboxd counts as films (Settings > Extras > Pad My
    Letterboxd Stats); `all`: its See all page."""
    if not (await db_call(occasions.extras)).letterboxd_padding:
        return []
    return await discover.padding_row(principal.user, everything=all)


@router.get("/oscars")
async def best_picture(_: Principal = Depends(current_principal)) -> dict[str, Any] | None:
    """Oscars week's Best Picture nominees (Settings > Extras > Best Picture in Oscars week), None outside it."""
    if not (await db_call(occasions.extras)).best_picture:
        return None
    return await oscars.row(occasions.today())


@router.get("/tiles/{kind}")
async def tiles(kind: Literal["genre", "studio", "network"], media_type: Literal["movie", "tv"] = Query("movie"), _: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    try:
        return await discover.tiles(kind, media_type)
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.get("/coming-soon")
def coming_soon(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    """Coming to your library: monitored titles not on disk yet that are about to be downloaded (`mastarr.comingsoon`)."""
    return memo.cached("coming_soon", lambda: comingsoon.items(db), 60)


@router.get("/recently-added")
def recently_added(limit: int = Query(20, ge=1, le=50), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    """Seerr's RecentlyAddedSlider: available titles, newest first."""
    rows = (
        db.query(MediaRow)
        .filter(MediaRow.status.in_([MediaStatus.AVAILABLE, MediaStatus.PARTIALLY_AVAILABLE]), MediaRow.media_added_at.is_not(None))
        .order_by(MediaRow.media_added_at.desc())
        .limit(limit)
        .all()
    )
    country = metadata_service.certification_country(db)
    info = discover.media_info(db, [(row.media_type, row.tmdb_id) for row in rows])
    out = []
    for row in rows:
        model = MovieMetadataRow if row.media_type == "movie" else SeriesMetadataRow
        meta = db.query(model).filter_by(tmdb_id=row.tmdb_id).first()
        if meta is not None:
            out.append(discover.stored_card(meta, info.get((row.media_type, row.tmdb_id)), country))
    return out


@router.get("/row/{kind}")
async def row(kind: RowKind, page: int = Query(1, ge=1, le=500), id: int | None = Query(None), _: Principal = Depends(current_principal)) -> dict[str, Any]:  # noqa: A002
    try:
        return await discover.row(kind, page, id)
    except KeyError as e:
        raise HTTPException(422, "This row needs an id") from e
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.get("/similar/{media_type}/{tmdb_id}")
async def similar_titles(media_type: Literal["movie", "tv"], tmdb_id: int, _: Principal = Depends(current_principal)) -> list[dict[str, Any]]:
    """The Similar row: titles you don't have, very similar ones first (`mastarr.metadata.similar`)."""
    try:
        return await similar.similar(media_type, tmdb_id)
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.get("/title/{media_type}/{tmdb_id}/library")
def title_library(media_type: Literal["movie", "tv"], tmdb_id: int, db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(current_principal)) -> dict[str, int | None]:
    """Where a title is in the library: an admin opening a library title's page goes to its library page instead."""
    if not has_permission(Permission.ADMIN, principal.permissions):
        return {"library_id": None}
    return {"library_id": discover.library_ids(db, media_type, [tmdb_id]).get(tmdb_id)}


@router.get("/title/{media_type}/{tmdb_id}")
async def title(media_type: Literal["movie", "tv"], tmdb_id: int, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    """The shared detail page: TMDB details, availability per title and season, requests, and the library entry."""
    try:
        details = await lookup.details(media_type, tmdb_id)
    except TmdbError as e:
        raise _tmdb_error(e) from e
    manager = has_permission([Permission.MANAGE_REQUESTS], principal.permissions)
    admin = has_permission(Permission.ADMIN, principal.permissions)
    user_id = principal.user.id if principal.user is not None else None

    def media(db: Session) -> dict[str, Any]:
        row = requests.media_row(db, tmdb_id, media_type)
        query = db.query(MediaRequestRow).filter(MediaRequestRow.media_id == row.id) if row is not None else None
        visible = [] if query is None else (query.all() if manager else query.filter(MediaRequestRow.requested_by_id == user_id).all())
        pending = query is not None and query.filter(MediaRequestRow.status == MediaRequestStatus.PENDING).first() is not None
        library = requests.library_title(db, media_type, tmdb_id)
        seasons = {s.season_number: s.status for s in row.seasons} if row is not None else {}
        requested = {s.season_number for r in (query.all() if query is not None else []) if r.status not in (MediaRequestStatus.DECLINED, MediaRequestStatus.COMPLETED) for s in r.seasons}
        return {
            "availability": discover.availability(row, pending),
            "plex_rating_key": row.rating_key if row is not None else None,
            "requests": [request_resource(db, r) for r in visible],
            "library_id": library.id if library is not None and admin else None,
            "in_library": library is not None,
            "season_status": {n: MediaStatus(s).name.lower() for n, s in seasons.items()},
            "requested_seasons": sorted(requested),
            "quota": requests.quota(db, principal.user) if principal.user is not None else None,
        }

    info = await db_call(media)
    details["media_info"] = info
    return details
