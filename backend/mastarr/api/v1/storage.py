"""File Management (Mastarr's addition): Drive Space (what's on the drives you track), Downgrade (titles picked on the
Movies and TV pages replaced at a smaller quality profile), Duplicates (extra copies of titles in the library), Orphaned
Files (files in the media folders the library doesn't know) and the Recycle Bin (what those and other deletions sent
there, restored or deleted for good)."""

from __future__ import annotations

import asyncio
import os
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import downgrade, drivespace, duplicates, orphans, reclaim, recyclebin, settings
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.models import RootFolderRow
from mastarr.settings.sections import StorageSettings

router = APIRouter(tags=["storage"])


# -- drive space ------------------------------------------------------------------------------------------------------


class DrivesIn(BaseModel):
    drives: list[str] = Field(default_factory=list, max_length=64)


@router.get("/drivespace")
async def drive_space(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The tracked drives, with total, used and free space and how much is movies and series."""
    return {"drives": await db_call(lambda db: drivespace.tracked_drives(db, settings.get(db, StorageSettings).drives))}


@router.get("/drivespace/drives")
async def drive_choices(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """The machine's drives, to choose from; the ones holding a root folder are `suggested`."""
    drives = await asyncio.to_thread(drivespace.detected)
    roots = await db_call(lambda db: [path for (path,) in db.query(RootFolderRow.path)])
    return drivespace.mark_suggested(drives, roots)


@router.put("/drivespace")
async def track_drives(body: DrivesIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    paths = list(dict.fromkeys(p.strip() for p in body.drives if p.strip()))
    missing = [p for p in paths if not await asyncio.to_thread(os.path.isdir, p)]
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Not found: {', '.join(missing)}")

    def save(db: Session) -> list[dict[str, Any]]:
        settings.save(db, StorageSettings(drives=paths))
        return drivespace.tracked_drives(db, paths)

    return {"drives": await db_call(save)}


# -- what a delete frees ------------------------------------------------------------------------------------------------


class FreesIn(BaseModel):
    media_type: Literal["movie", "tv"]
    ids: list[int] = Field(default_factory=list, max_length=10_000)  # titles
    what: Literal["folders", "files"] = "folders"  # the titles deleted with their folders, or only their files (Downgrade)
    file_ids: list[int] = Field(default_factory=list, max_length=10_000)  # movie or episode files


@router.post("/library/frees")
def delete_frees(body: FreesIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What a delete would free, for its confirm dialog: these titles' folders or files, or these files. Only reads."""
    paths = reclaim.title_folders(db, body.media_type, body.ids) if body.what == "folders" else reclaim.title_files(db, body.media_type, body.ids)
    paths += reclaim.file_paths(db, body.media_type, body.file_ids)
    return {**reclaim.measure(paths), "recycle_days": recyclebin.days(db)}


# -- downgrade ----------------------------------------------------------------------------------------------------------


class DowngradeIn(BaseModel):
    media_type: Literal["movie", "tv"]
    ids: list[int] = Field(min_length=1, max_length=5000)
    profile_id: int
    # a series page: only this season, or only these episodes, of the one series in `ids`
    season_number: int | None = None
    episode_ids: list[int] = Field(default_factory=list, max_length=5000)


@router.post("/downgrade")
def downgrade_titles(body: DowngradeIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The Movies and TV pages' Downgrade: titles picked there (a 4K filter, say) switch to the profile chosen, their
    files go to the Recycle Bin and they're searched for again at that profile."""
    from mastarr import offline

    if (body.season_number is not None or body.episode_ids) and (body.media_type != "tv" or len(body.ids) != 1):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A season or episodes are of one series")
    chosen = downgrade.items(db, body.media_type, body.ids, body.season_number, body.episode_ids)
    if not chosen:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "None of these have files to replace")
    for (root,) in db.query(RootFolderRow.path).filter(RootFolderRow.media_type == body.media_type):
        offline.check_writable(root)
    try:
        freed = downgrade.replace(db, chosen, body.profile_id)
    except downgrade.DowngradeError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    db.commit()  # the searches read the new profile and the missing files
    movie_ids = [i.id for i in chosen if i.media_type == "movie"]
    if movie_ids:
        commands.push("movies_search", {"movie_ids": movie_ids})
    for item in chosen:
        if item.media_type == "tv" and item.episode_ids:
            commands.push("episode_search", {"series_id": item.id, "episode_ids": list(item.episode_ids)})
        elif item.media_type == "tv":
            commands.push("episode_search", {"series_id": item.id, "season_number": item.season_number})
    searching = sum(len(i.episode_ids) for i in chosen) if body.episode_ids else len(chosen)
    return {"freed": freed, "searching": searching, "recycle_days": recyclebin.days(db)}


# -- duplicates -------------------------------------------------------------------------------------------------------


class KeepIn(BaseModel):
    key: str
    keep: str


class ResolveIn(BaseModel):
    groups: list[KeepIn] = Field(min_length=1, max_length=5000)


@router.get("/duplicates")
def duplicate_files(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The last scan's groups (a title with more than one copy), and whether a scan is running."""
    return duplicates.last()


@router.post("/duplicates/scan")
def scan_duplicates(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return commands.push(duplicates.COMMAND).to_dict()


@router.post("/duplicates/resolve")
def resolve_duplicates(body: ResolveIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Keep one file of each group and delete the others; keeping a copy imports it in place of the library's file."""
    try:
        result = duplicates.resolve(db, [(g.key, g.keep) for g in body.groups])
    except duplicates.DuplicateError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    db.commit()  # a failed import put the library's file back: rescan so it's the library's again
    _rescan(result.pop("rescan"))
    return result


def _rescan(titles: list[tuple[str, int]]) -> None:
    movie_ids = sorted({i for t, i in titles if t == "movie"})
    series_ids = sorted({i for t, i in titles if t == "tv"})
    if movie_ids:
        commands.push("rescan_movie", {"movie_ids": movie_ids})
    if series_ids:
        commands.push("rescan_series", {"series_ids": series_ids})


# -- orphaned files ---------------------------------------------------------------------------------------------------


class OrphanScanIn(BaseModel):
    folders: list[str] = Field(default_factory=list, max_length=64)


class OrphanDeleteIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=20000)


@router.get("/orphans")
def orphaned_files(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The last scan's orphans (files and folders the library doesn't know), and whether a scan is running."""
    return orphans.last()


@router.post("/orphans/scan")
def scan_orphans(body: OrphanScanIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Look through these root folders (all of them when none are given)."""
    return commands.push(orphans.COMMAND, {"folders": body.folders} if body.folders else None).to_dict()


@router.post("/orphans/delete")
def delete_orphans(body: OrphanDeleteIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Send the picked orphans to the Recycle Bin."""
    try:
        return orphans.delete(db, body.paths)
    except orphans.OrphanError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e


# -- recycle bin ------------------------------------------------------------------------------------------------------


class RecycleSettingsIn(BaseModel):
    days: int = Field(ge=0, le=365)


@router.get("/recyclebin")
def recycle_bin(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What waits in the drives' recycle bins, newest first, and how long it's kept."""
    return recyclebin.listing(db)


@router.put("/recyclebin/settings")
def recycle_settings(body: RecycleSettingsIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    value = settings.get(db, StorageSettings)
    settings.save(db, value.model_copy(update={"recycle_days": body.days}))
    return {"days": body.days}


@router.post("/recyclebin/{entry_id}/restore")
def restore_recycled(entry_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Put it back where it was; the title is rescanned so the library has it again."""
    from mastarr import library_hooks

    try:
        row = recyclebin.restore(db, entry_id)
    except recyclebin.RestoreError as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    if row.media_type:
        library_hooks.moved(db, row.media_type, [os.path.dirname(row.original_path) if not row.is_folder else row.original_path])
    db.commit()
    if row.media_type and row.title_id:
        _rescan([(row.media_type, row.title_id)])
    return {"restored": row.original_path}


@router.delete("/recyclebin/{entry_id}")
def delete_recycled(entry_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"freed": recyclebin.delete(db, entry_id)}


@router.post("/recyclebin/empty")
def empty_recycle_bin(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"freed": recyclebin.empty(db)}
