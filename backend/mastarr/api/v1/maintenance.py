"""System > Backups and System > Updates (Mastarr's additions): mastarr.backups and mastarr.updates."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse
from mastarr import backups, desktop, settings, updates
from mastarr.auth.deps import Principal, require_admin
from mastarr.core.config import get_env
from mastarr.db import get_db
from mastarr.settings.sections import UpdateSettings
from pydantic import BaseModel
from sqlalchemy.orm import Session

router = APIRouter(prefix="/system", tags=["system"])

MAX_UPLOAD = 4 * 1024**3  # bytes: far more than any library's database


class Restoring(BaseModel):
    message: str
    restarting: bool = True


def _listing() -> dict[str, Any]:
    return {"backups": backups.listing(), "restore_pending": backups.staged(), "folder": str(get_env().backups_dir)}


@router.get("/backups")
def list_backups(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _listing()


@router.post("/backups")
def back_up_now(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    backups.create()
    return _listing()


@router.get("/backups/download")
def download_now(_: Principal = Depends(require_admin)) -> FileResponse:
    """One click: back up now and download it."""
    path = backups.create()
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)


@router.get("/backups/{name}/download")
def download_backup(name: str, _: Principal = Depends(require_admin)) -> FileResponse:
    try:
        path = backups.path_of(name)
    except backups.BackupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return FileResponse(path, media_type="application/vnd.sqlite3", filename=path.name)


@router.delete("/backups/restore", status_code=status.HTTP_204_NO_CONTENT)
def cancel_restore(_: Principal = Depends(require_admin)) -> None:
    backups.cancel()


@router.delete("/backups/{name}")
def delete_backup(name: str, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        backups.delete(name)
    except backups.BackupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return _listing()


@router.post("/backups/{name}/restore", response_model=Restoring)
def restore_backup(name: str, _: Principal = Depends(require_admin)) -> Restoring:
    try:
        backups.stage_file(backups.path_of(name))
    except backups.BackupError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    backups.restart()
    return Restoring(message=f"Restoring {name}: Mastarr is restarting")


@router.post("/backups/restore", response_model=Restoring)
async def restore_upload(request: Request, _: Principal = Depends(require_admin)) -> Restoring:
    """Restore from a file: the request body is the backup itself (application/octet-stream)."""
    partial = backups.upload_path()
    written = 0
    try:
        with open(partial, "wb") as f:
            async for chunk in request.stream():
                written += len(chunk)
                if written > MAX_UPLOAD:
                    raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "That file is too big to be a Mastarr backup")
                f.write(chunk)
        if not written:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a backup file")
        await asyncio.to_thread(backups.stage_uploaded, partial)
    except backups.BackupError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    finally:
        partial.unlink(missing_ok=True)
    backups.restart()
    return Restoring(message="Restoring the uploaded backup: Mastarr is restarting")


# -- updates ---------------------------------------------------------------------------------------------------------


class UpdateSettingsIn(BaseModel):
    repository: str = ""
    prereleases: bool = False


@router.get("/updates")
def update_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return updates.status(settings.get(db, UpdateSettings))


@router.put("/updates")
async def save_update_settings(body: UpdateSettingsIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    from mastarr.indexers.base import db_call

    try:
        repository = updates.repository(body.repository)
    except updates.UpdateError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e

    def save(db: Session) -> None:
        value = settings.get(db, UpdateSettings)
        if desktop.enabled():  # it only updates from the repository it was built from
            value.prereleases = body.prereleases
            settings.save(db, value)
            return
        changed = value.repository != repository
        value.repository, value.prereleases = repository, body.prereleases
        if changed:
            value.latest_version = value.latest_name = value.latest_url = value.latest_notes = value.error = value.notified_version = ""
            value.latest_published_at = value.checked_at = None
        settings.save(db, value)

    await db_call(save)
    return await updates.check()


class Installing(BaseModel):
    version: str
    restarting: bool = True


@router.post("/updates/install", response_model=Installing)
def install_update(_: Principal = Depends(require_admin)) -> Installing:
    """The Windows app: restart into the update that's downloaded."""
    try:
        return Installing(version=updates.install())
    except updates.UpdateError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e


@router.post("/updates/check")
async def check_for_updates(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await updates.check()
