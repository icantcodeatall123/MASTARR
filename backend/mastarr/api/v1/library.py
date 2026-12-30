"""Library helpers (admin): root folders, the blocklist, manual import and the folder browser.

Mirrors Radarr's /api/v3/rootfolder, /blocklist, /manualimport and /filesystem.
"""

from __future__ import annotations

import os
import string
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import pathview
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.mediafiles import manual, move
from mastarr.mediafiles.models import ImportMode
from mastarr.models import RootFolderRow
from mastarr.movies import blocklist, rootfolders
from mastarr.realtime import broker

router = APIRouter(tags=["library"])


# -- root folders ----------------------------------------------------------------------------------------------


class RootFolderIn(BaseModel):
    path: str
    media_type: Literal["movie", "tv"] = "movie"


@router.get("/rootfolder")
def list_root_folders(media_type: Literal["movie", "tv"] = Query("movie"), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    depth = rootfolders.folder_depth(db, media_type)
    return [rootfolders.details(db, r, depth).to_dict() for r in rootfolders.all_rows(db, media_type)]


@router.get("/rootfolder/{root_folder_id}")
def get_root_folder(root_folder_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Root folder not found")
    return rootfolders.details(db, row, rootfolders.folder_depth(db, row.media_type)).to_dict()


@router.post("/rootfolder", status_code=201)
def add_root_folder(body: RootFolderIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        folder = rootfolders.add(db, body.path, body.media_type)
    except rootfolders.RootFolderError as e:
        raise HTTPException(422, [{"field": "path", "message": str(e)}]) from e
    _changed(db, body.media_type)
    return folder.to_dict()


def _changed(db: Session, media_type: str) -> None:
    """Save, then tell open pages (root folder lists, and the titles' paths after a change)."""
    db.commit()
    broker.publish("rootfolder.updated", {"media_type": media_type}, audience="admin")


class RootFolderChange(BaseModel):
    path: str
    move_files: bool = False


@router.put("/rootfolder/{root_folder_id}")
def change_root_folder(root_folder_id: int, body: RootFolderChange, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Point a root folder at another folder; its titles follow, and with move_files their folders are moved there."""
    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Root folder not found")
    media_type = row.media_type
    try:
        folder, moves = rootfolders.change(db, root_folder_id, body.path)
    except rootfolders.RootFolderError as e:
        raise HTTPException(422, [{"field": "path", "message": str(e)}]) from e
    _changed(db, media_type)  # each move reverts its title's path on failure, so the moves run after this is saved
    if body.move_files:
        move.queue(media_type, moves)
    return {**folder.to_dict(), "titles": len(moves)}


@router.delete("/rootfolder/{root_folder_id}", status_code=204)
def delete_root_folder(root_folder_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Root folder not found")
    media_type = row.media_type
    rootfolders.remove(db, root_folder_id)
    _changed(db, media_type)
    return Response(status_code=204)


class UnmappedDeleteIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=1000)


@router.post("/rootfolder/{root_folder_id}/unmapped/delete")
def delete_unmapped_folders(root_folder_id: int, body: UnmappedDeleteIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, list[str]]:
    """Library Import: folders in the root folder that no title uses, to the Recycle Bin (or deleted for good when it's
    off). Folders that aren't unmapped come back in `errors`."""
    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Root folder not found")
    result = rootfolders.delete_unmapped(db, row, body.paths)
    _changed(db, row.media_type)
    return result


# -- blocklist ----------------------------------------------------------------------------------------------------



# -- late-night folder moves --------------------------------------------------------------------------------------------


@router.get("/moves/scheduled")
def scheduled_moves(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Folder moves waiting for the late-night slot (Settings > Media Management), and when the next slot is."""
    return {"moves": move.pending(db), "next_slot": move.late_slot(db)}


@router.delete("/moves/scheduled/{move_id}", status_code=204)
def cancel_scheduled_move(move_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    """The title stays in its folder."""
    if not move.cancel(db, move_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such move")
    return Response(status_code=204)


class FolderRenamesIn(BaseModel):
    media_type: Literal["movie", "tv"]
    ids: list[int] = Field(min_length=1, max_length=20_000)
    at: Literal["now", "late"] = "now"


@router.post("/folders/rename/preview")
def folder_rename_preview(body: FolderRenamesIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Rename folders: what each picked title's folder would be called under the folder format (only the ones that
    change), and which names are taken."""
    return {"renames": move.folder_renames(db, body.media_type, body.ids)}


@router.post("/folders/rename")
def rename_folders(body: FolderRenamesIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Rename the picked titles' folders where they are, now or at the late-night slot (Settings > Media
    Management)."""
    count, when = move.rename_folders(db, body.media_type, body.ids, body.at == "late")
    return {"renaming": count, "scheduled_at": when}


@router.post("/moves/scheduled/run")
def run_scheduled_moves(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, int]:
    """Every waiting move now, without waiting for the slot."""
    from datetime import UTC, datetime, timedelta

    db.commit()
    return {"moving": move.run_due(datetime.now(UTC) + timedelta(days=400))}

@router.get("/blocklist")
def get_blocklist(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    movie_id: int | None = Query(None),
    series_id: int | None = Query(None),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    return blocklist.page(db, page, page_size, movie_id, series_id)


@router.delete("/blocklist/{blocklist_id}", status_code=204)
def delete_blocklist_item(blocklist_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    if not blocklist.delete(db, [blocklist_id]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not in the blocklist")
    return Response(status_code=204)


class BlocklistBulk(BaseModel):
    ids: list[int]


@router.delete("/blocklist/bulk/delete", status_code=204)
def delete_blocklist_items(body: BlocklistBulk = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    blocklist.delete(db, body.ids)
    return Response(status_code=204)


@router.post("/blocklist/clear", status_code=204)
def clear_blocklist(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    blocklist.clear(db)
    return Response(status_code=204)


# -- manual import ------------------------------------------------------------------------------------------------


@router.get("/manualimport")
def manual_import_items(
    folder: list[str] = Query([]),
    download_id: str | None = Query(None, max_length=64),
    movie_id: int | None = Query(None),
    series_id: int | None = Query(None),
    media_type: Literal["movie", "tv"] | None = Query(None),
    filter_existing_files: bool = Query(True),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """GET /manualimport: movies, or episodes for a series, a TV download or media_type=tv. `folder` may repeat
    (Mastarr: Library Import's Analyze, a series gathered from several folders and files)."""
    from mastarr.downloadclients.tracking import tracked_downloads
    from mastarr.tv import manual as tv_manual

    folders = [f for f in folder if f][:50]
    if not folders and not download_id:
        raise HTTPException(422, [{"field": "folder", "message": "Choose a folder or a download"}])
    tracked = tracked_downloads.find(download_id) if download_id else None
    tv = media_type == "tv" or series_id is not None or (tracked is not None and tracked.media_type == "tv")
    out: list[dict[str, Any]] = []
    for path in folders or [None]:
        if tv:
            out += tv_manual.get_items(db, path, download_id, series_id, filter_existing_files)
        else:
            out += manual.get_items(db, path, download_id, movie_id, filter_existing_files)
    return out


class ManualImportFile(BaseModel):
    path: str
    movie_id: int | None = None
    series_id: int | None = None
    episode_ids: list[int] = []
    quality: dict[str, Any] | None = None
    languages: list[int] | None = None
    release_group: str | None = None
    download_id: str | None = None
    folder_name: str | None = None
    indexer_flags: int = 0


class ManualImportIn(BaseModel):
    files: list[ManualImportFile]
    import_mode: Literal["auto", "move", "copy"] = "auto"


@router.post("/manualimport")
def manual_import(body: ManualImportIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    from mastarr.tv import manual as tv_manual

    mode = ImportMode(body.import_mode)
    episodes = [f.model_dump() for f in body.files if f.series_id is not None]
    movies = [f.model_dump() for f in body.files if f.series_id is None and f.movie_id is not None]
    return manual.import_files(db, movies, mode) + tv_manual.import_files(db, episodes, mode)


# -- library import from any folder --------------------------------------------------------------------------------


@router.get("/folderimport/scan")
def folder_import_scan(
    folder: str = Query(..., min_length=1, max_length=4096),
    media_type: Literal["movie", "tv"] = Query(...),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    """Library Import from a folder: its folders and loose files, each with what to look its title up by."""
    from mastarr import folderimport, offline

    offline.check_writable(folder)
    try:
        return folderimport.scan(db, folder, media_type)
    except FileNotFoundError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Folder not found") from e
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Mastarr can't read this folder") from e


class FolderImportItem(BaseModel):
    tmdb_id: int = Field(ge=1)
    paths: list[str] = Field(min_length=1)
    name: str = ""


class FolderImportIn(BaseModel):
    media_type: Literal["movie", "tv"]
    mode: Literal["move", "copy"] = "move"
    # the Add New options for titles not in the library yet: a movie's or a series' fields as POST /movie or /series
    # take them (their folder is named in `root_folder_path`)
    add: dict[str, Any]
    items: list[FolderImportItem] = Field(min_length=1)


@router.post("/folderimport", status_code=201)
def folder_import(body: FolderImportIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Add the picked titles that are new and move (or copy) the files in: the `folder_import` command."""
    from pydantic import ValidationError

    from mastarr import folderimport, offline
    from mastarr.api.v1.movies import MovieIn
    from mastarr.api.v1.series import SeriesIn

    model = MovieIn if body.media_type == "movie" else SeriesIn
    try:
        fields = model.model_validate({**body.add, "tmdb_id": 1, "path": None}).model_dump(exclude={"tmdb_id", "path"})
    except ValidationError as e:
        raise HTTPException(422, [{"field": ".".join(str(x) for x in err["loc"]), "message": err["msg"]} for err in e.errors()]) from e
    if not fields.get("root_folder_path"):
        raise HTTPException(422, [{"field": "root_folder_path", "message": "Choose a root folder"}])
    offline.check_writable(fields["root_folder_path"])
    command = commands.push(folderimport.COMMAND, {"media_type": body.media_type, "mode": body.mode, "add": fields, "items": [i.model_dump() for i in body.items]})
    return command.to_dict()


# -- file system browser ------------------------------------------------------------------------------------------


@router.get("/filesystem")
def browse(path: str = Query("", max_length=4096), include_files: bool = Query(False), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """FileSystemController.GetContents: folders (and optionally files) under a path; the roots when it's empty."""
    if not path:
        if os.name == "nt":
            roots = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
        elif pathview.view() is not None:
            roots = [pathview.INSIDE, "/"]  # /data first, shown as its drive (DATA_SHOWN_AS)
        else:
            roots = ["/"]
        return {"parent": None, "directories": [{"name": r, "path": r} for r in roots], "files": []}
    if not os.path.isdir(path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Folder not found")
    directories, files = [], []
    try:
        for entry in sorted(os.scandir(path), key=lambda e: e.name.casefold()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir(follow_symlinks=True):
                directories.append({"name": entry.name, "path": entry.path})
            elif include_files and entry.is_file():
                files.append({"name": entry.name, "path": entry.path, "size": entry.stat().st_size})
    except PermissionError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Mastarr can't read this folder") from e
    parent = os.path.dirname(path.rstrip("\\/")) or None
    if parent == path:
        parent = ""
    return {"parent": parent, "directories": directories, "files": files}
