"""Settings > Plex (admin): link the admin's Plex account, choose the server and libraries, run availability scans.

Seerr's /settings/plex routes plus the PIN sign-in, which Mastarr runs server-side: POST /plex/link returns the
app.plex.tv URL for the popup, then the UI polls GET /plex/link/{pin} until the account is linked.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, current_user, require_admin
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.models import User
from mastarr.plex import plextv, scanner
from mastarr.plex import service as plex
from mastarr.plex.server import PlexServerError
from mastarr.requests import watchlist
from mastarr.scheduler import scheduler
from mastarr.settings.sections import PlexPathMapping, PlexSettings

router = APIRouter(prefix="/plex", tags=["plex"])


def _errors(e: Exception) -> HTTPException:
    if isinstance(e, plex.PlexNotConfigured):
        return HTTPException(status.HTTP_409_CONFLICT, str(e))
    if isinstance(e, plex.LinkError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, str(e))


PLEX_ERRORS = (plex.PlexNotConfigured, plex.LinkError, PlexServerError, plextv.PlexTvError)


@router.get("/settings")
def get_settings(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return plex.public_settings(db)


class PlexOptionsIn(BaseModel):
    update_library: bool | None = None
    path_mappings: list[PlexPathMapping] | None = None


@router.put("/settings")
def update_settings(body: PlexOptionsIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    value = plex.plex_settings(db)
    plex.save(db, PlexSettings.model_validate({**value.model_dump(), **body.model_dump(exclude_none=True)}))
    return plex.public_settings(db)


class ServerIn(BaseModel):
    server_url: str | None = Field(None, max_length=2048)
    url_override: str | None = Field(None, max_length=2048)


@router.post("/server")
async def choose_server(body: ServerIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await plex.select_server(body.server_url, body.url_override)
    except PLEX_ERRORS as e:
        raise _errors(e) from e


@router.get("/servers")
async def list_servers(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    try:
        return await plex.servers()
    except PLEX_ERRORS as e:
        raise _errors(e) from e


class LinkIn(BaseModel):
    forward_url: str | None = Field(None, max_length=2048)


@router.post("/link")
async def start_link(body: LinkIn | None = None, user: User = Depends(current_user), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await plex.start_link(user.id, body.forward_url if body else None)
    except PLEX_ERRORS as e:
        raise _errors(e) from e


@router.get("/web/{media_type}/{title_id}")
def watch_on_plex(media_type: Literal["movie", "tv"], title_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, str | None]:
    """Watch on Plex: the library title's page on Plex Web, None until Plex has it."""
    return {"url": plex.title_web_url(db, media_type, title_id)}


@router.get("/link/{pin_id}")
async def poll_link(pin_id: int, user: User = Depends(current_user), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await plex.poll_link(user.id, pin_id)
    except PLEX_ERRORS as e:
        raise _errors(e) from e


@router.delete("/link", status_code=204)
def unlink(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> None:
    plex.unlink(db)


@router.post("/libraries/sync")
async def sync_libraries(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    try:
        return await plex.sync_libraries()
    except PLEX_ERRORS as e:
        raise _errors(e) from e


class LibraryIn(BaseModel):
    enabled: bool


@router.put("/libraries/{library_id}")
def set_library(library_id: str, body: LibraryIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    try:
        return plex.set_library_enabled(db, library_id, body.enabled)
    except KeyError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found") from e


class ScanIn(BaseModel):
    recent: bool = False


@router.get("/watchlist")
def watchlist_stats(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Spec: the last sync time and the counts (added, skipped with reasons) per user and feed."""
    return watchlist.stats(db)


@router.post("/watchlist/sync", status_code=202)
def watchlist_sync(_: Principal = Depends(require_admin)) -> dict[str, bool]:
    scheduler.run_now(watchlist.SYNC_TASK)
    scheduler.run_now(watchlist.RSS_TASK)
    scheduler.run_now(watchlist.FRIENDS_TASK)
    return {"started": True}


@router.get("/friends")
async def friends(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Settings > Requests' Friends' Watchlists: the people the server is shared with, and whose watchlists are read."""
    try:
        return await watchlist.friend_rows()
    except watchlist.FriendsError as e:
        raise HTTPException(e.status, str(e)) from e


class FollowIn(BaseModel):
    following: bool


@router.put("/friends/{plex_id}")
async def follow_friend(plex_id: int, body: FollowIn, _: Principal = Depends(require_admin)) -> dict[str, int]:
    """Read (or stop reading) a shared user's watchlist through the owner's Plex account, importing them if needed."""
    try:
        return {"user_id": await watchlist.follow(plex_id, body.following)}
    except watchlist.FriendsError as e:
        raise HTTPException(e.status, str(e)) from e


@router.delete("/watchlist/{owner}")
def watchlist_reset(owner: str, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, int]:
    """Forget what was processed for a user (user:<id>) or feed (rss:<id>), so every item is looked at again."""
    return {"reset": watchlist.reset(db, owner)}


@router.post("/scan")
async def start_scan(body: ScanIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """POST /settings/plex/sync: start a full (or recently added) scan now."""
    value = await db_call(plex.plex_settings)
    if not value.url or not any(lib.enabled for lib in value.libraries):
        raise HTTPException(status.HTTP_409_CONFLICT, "Choose a Plex server and at least one library first")
    scheduler.run_now(plex.RECENT_SCAN_TASK if body.recent else plex.FULL_SCAN_TASK)
    return scanner.status.to_dict()


@router.get("/scan")
def scan_status(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return scanner.status.to_dict()
