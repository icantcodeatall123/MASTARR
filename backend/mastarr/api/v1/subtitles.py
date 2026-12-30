"""Subtitles (mastarr.subtitles): a file's subtitles, a manual search and download, deleting one, and the sites'
status for Settings > Subtitles."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_admin
from mastarr.core import languages as iso639
from mastarr.db import get_db
from mastarr.subtitles import service

router = APIRouter(prefix="/subtitles", tags=["subtitles"])

Kind = Literal["movie", "episode"]


@router.get("/languages")
def all_languages(_: Principal = Depends(require_admin)) -> list[dict[str, str]]:
    """Every language subtitles can be wanted in (ISO 639-1)."""
    return [{"code": l.two, "name": l.name} for l in sorted(iso639.LANGUAGES, key=lambda l: l.name)]


@router.get("/providers")
def providers(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return service.provider_status(service.config(db))


@router.get("/{kind}/{file_id}")
def file_subtitles(kind: Kind, file_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    found = service.file_subtitles(db, service.FileRef(kind, file_id))
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such file")
    return found


@router.post("/{kind}/{file_id}/search")
async def manual_search(kind: Kind, file_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        return await service.manual_search(service.FileRef(kind, file_id))
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e


class DownloadIn(BaseModel):
    id: str


@router.post("/download")
async def manual_download(body: DownloadIn, _: Principal = Depends(require_admin)) -> dict[str, str]:
    try:
        path = await service.manual_download(body.id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return {"path": path}


@router.delete("/file/{subtitle_id}", status_code=204)
def delete(subtitle_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> None:
    service.delete_file(db, subtitle_id)
