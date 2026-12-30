"""Settings > Jellyfin (admin): connect the server, choose its libraries, run availability scans.

Seerr's /settings/jellyfin routes (settings, library sync) plus Mastarr's connect: an administrator's login
(Mastarr makes its own API key on the server) or an API key.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, current_user, require_admin
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.jellyfin import scanner
from mastarr.jellyfin import service as jellyfin
from mastarr.jellyfin.client import JellyfinError
from mastarr.models import User
from mastarr.scheduler import scheduler
from mastarr.settings.sections import PlexPathMapping

router = APIRouter(prefix="/jellyfin", tags=["jellyfin"])


def _errors(e: Exception) -> HTTPException:
    if isinstance(e, jellyfin.JellyfinNotConfigured):
        return HTTPException(status.HTTP_409_CONFLICT, str(e))
    if isinstance(e, jellyfin.ConnectError):
        return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, str(e))


ERRORS = (jellyfin.JellyfinNotConfigured, jellyfin.ConnectError, JellyfinError)


@router.get("/settings")
def get_settings(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return jellyfin.public_settings(db)


class SettingsIn(BaseModel):
    external_url: str | None = None
    update_library: bool | None = None
    path_mappings: list[PlexPathMapping] | None = None


@router.put("/settings")
def put_settings(body: SettingsIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    value = jellyfin.jellyfin_settings(db)
    changes = body.model_dump(exclude_none=True)
    if "external_url" in changes:
        changes["external_url"] = changes["external_url"].strip().rstrip("/")
    jellyfin.save(db, value.model_copy(update=changes))
    return jellyfin.public_settings(db)


class ConnectIn(BaseModel):
    url: str = Field(min_length=1, max_length=1024)
    username: str = Field("", max_length=256)
    password: str = Field("", max_length=1024)
    api_key: str = Field("", max_length=256)


@router.post("/connect")
async def connect(body: ConnectIn, request: Request, user: User = Depends(current_user), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    if not body.api_key and not body.username:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Sign in with an administrator's username and password, or enter an API key")
    try:
        return await jellyfin.connect(
            body.url, username=body.username, password=body.password, api_key=body.api_key.strip(), acting_user_id=user.id, client_ip=request.client.host if request.client else None
        )
    except ERRORS as e:
        raise _errors(e) from e


@router.delete("/connect", status_code=204)
def disconnect(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> None:
    jellyfin.disconnect(db)


@router.get("/web/{media_type}/{title_id}")
def watch_on_jellyfin(media_type: Literal["movie", "tv"], title_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, str | None]:
    """Watch on Jellyfin: the library title's page in Jellyfin's web app, None until Jellyfin has it."""
    return {"url": jellyfin.title_web_url(db, media_type, title_id)}


@router.post("/libraries/sync")
async def sync_libraries(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    try:
        return await jellyfin.sync_libraries()
    except ERRORS as e:
        raise _errors(e) from e


class LibraryIn(BaseModel):
    enabled: bool


@router.put("/libraries/{library_id}")
def set_library(library_id: str, body: LibraryIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    try:
        return jellyfin.set_library_enabled(db, library_id, body.enabled)
    except KeyError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Library not found") from e


class ScanIn(BaseModel):
    recent: bool = False


@router.post("/scan")
async def start_scan(body: ScanIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    value = await db_call(jellyfin.jellyfin_settings)
    if not jellyfin.connected(value) or not any(lib.enabled for lib in value.libraries):
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect Jellyfin and turn on at least one library first")
    scheduler.run_now(jellyfin.RECENT_SCAN_TASK if body.recent else jellyfin.FULL_SCAN_TASK)
    return scanner.status.to_dict()


@router.get("/scan")
def scan_status(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return scanner.status.to_dict()



class ImportIn(BaseModel):
    ids: list[str] = Field(min_length=1)


@router.post("/users/import")
async def import_users(body: ImportIn, _: Principal = Depends(require_admin)) -> dict[str, int]:
    try:
        return {"imported": len(await jellyfin.import_users(body.ids))}
    except ERRORS as e:
        raise _errors(e) from e
