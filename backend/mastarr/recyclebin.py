"""File Management > Recycle Bin. After Radarr's RecycleBinProvider (DeleteFile, DeleteFolder, Empty, Cleanup), with
one bin per drive instead of one folder for everything, so recycling is a rename on the same drive (a 40 GB file on a
NAS moves instantly), and each deletion recorded so it can be put back where it was.

What goes in: files deleted by File Management's tools (Duplicates) and Downgrade, a movie's or episode's file
deleted on its page, and a movie or series deleted with its files. Each waits `StorageSettings.recycle_days` days
(0: deleted straight away, as before) in a hidden `.mastarr-recycle` folder at the root of its drive, else of its
root folder. A restore moves everything back and rescans the title.
TODO(ref): Radarr also recycles the file an upgrade replaces; Mastarr still deletes it (upgrades are routine and big).
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import sys
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings as app_settings
from mastarr import offline
from mastarr.core import disk
from mastarr.db import utcnow
from mastarr.models import RecycledRow, RootFolderRow
from mastarr.settings.sections import StorageSettings

log = logging.getLogger(__name__)

FOLDER = ".mastarr-recycle"
WINDOWS = sys.platform == "win32"


@dataclass(frozen=True)
class Origin:
    """What a deletion was: shown on the Recycle Bin page, and the title rescanned after a restore."""

    source: str  # "Duplicates", "Downgrade", "Library Import", "Deleted in Mastarr"
    media_type: str | None = None
    title_id: int | None = None
    title: str = ""


class RestoreError(Exception):
    pass


def volume_root(path: str) -> str:
    """The root of the drive (or share, or mount) a path is on."""
    path = os.path.abspath(path)
    if WINDOWS:
        drive = os.path.splitdrive(path)[0]
        return drive + "\\" if drive else path
    probe = path
    while not os.path.ismount(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    return probe


def _hide(folder: str) -> None:
    if WINDOWS:
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.windll.kernel32.SetFileAttributesW(folder, 0x2)  # type: ignore[attr-defined]  # FILE_ATTRIBUTE_HIDDEN


def bin_for(db: Session, path: str) -> str | None:
    """The bin for a path: at its drive's root, else at its root folder's (when the drive root is read-only)."""
    roots = [r for (r,) in db.query(RootFolderRow.path) if path.casefold().startswith(r.casefold().rstrip("\\/"))]
    for base in [volume_root(path), *sorted(roots, key=len, reverse=True)]:
        folder = os.path.join(base, FOLDER)
        try:
            created = not os.path.isdir(folder)
            os.makedirs(folder, exist_ok=True)
            if created:
                _hide(folder)
            return folder
        except OSError as e:
            log.debug("No recycle bin at %s: %s", folder, e)
    return None


def days(db: Session) -> int:
    return app_settings.get(db, StorageSettings).recycle_days


def _size(path: str) -> int:
    if os.path.isfile(path):
        return disk.file_size_if_exists(path) or 0
    total = 0
    for folder, _, names in os.walk(path):
        total += sum(disk.file_size_if_exists(os.path.join(folder, n)) or 0 for n in names)
    return total


MOVE_ATTEMPTS = 5  # a file just read (media info, a virus scan) can be held open for a moment on Windows


def _move(source: str, target: str) -> None:
    """A rename on the same drive; a copy and delete otherwise (the root-folder fallback on another drive)."""
    for attempt in range(MOVE_ATTEMPTS):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == MOVE_ATTEMPTS - 1:
                break
            time.sleep(0.2 * (attempt + 1))
        except OSError:
            break
    shutil.move(source, target)


def _delete(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
    elif os.path.lexists(path):
        disk.delete_file(path)


def discard(db: Session, paths: list[str], origin: Origin) -> RecycledRow | None:
    """Recycle the paths as one deletion (a file and its subtitles, or a folder), or delete them for good when the bin
    is off or can't be made. Returns the bin entry, or None when nothing was recycled."""
    paths = [p for p in dict.fromkeys(paths) if os.path.lexists(p)]
    if not paths:
        return None
    from mastarr.movies import rootfolders

    for path in paths:
        rootfolders.mark_stale(path)
    folder = bin_for(db, paths[0]) if days(db) > 0 else None
    if folder is None:
        for path in paths:
            log.info("Deleting %s", path)
            _delete(path)
        return None
    entry = os.path.join(folder, f"{utcnow():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:8]}")
    os.makedirs(entry)
    items, size = [], 0
    for path in paths:
        size += _size(path)
        target = os.path.join(entry, os.path.basename(path.rstrip("\\/")))
        log.info("Recycling %s", path)
        _move(path, target)
        items.append({"original": path, "recycled": target})
    row = RecycledRow(
        source=origin.source,
        media_type=origin.media_type,
        title_id=origin.title_id,
        title=origin.title,
        original_path=paths[0],
        folder=entry,
        items=items,
        size=size,
        is_folder=os.path.isdir(items[0]["recycled"]),
    )
    db.add(row)
    db.flush()
    return row


def restore(db: Session, entry_id: int) -> RecycledRow:
    """Put everything back where it was. Raises RestoreError (nothing is moved when anything is in the way)."""
    row = db.get(RecycledRow, entry_id)
    if row is None:
        raise RestoreError("It's not in the recycle bin any more")
    missing = [i["recycled"] for i in row.items if not os.path.lexists(i["recycled"])]
    if missing:
        raise RestoreError(f"It's gone from the recycle bin folder: {missing[0]}")
    taken = [i["original"] for i in row.items if os.path.lexists(i["original"])]
    if taken:
        raise RestoreError(f"Something is already at {taken[0]}")
    for item in row.items:
        os.makedirs(os.path.dirname(item["original"]), exist_ok=True)
        _move(item["recycled"], item["original"])
    shutil.rmtree(row.folder, ignore_errors=True)
    db.delete(row)
    db.flush()
    return row


def delete(db: Session, entry_id: int) -> int:
    """Delete one entry for good. Returns the bytes freed."""
    row = db.get(RecycledRow, entry_id)
    if row is None:
        return 0
    offline.check_writable(row.folder)
    shutil.rmtree(row.folder, ignore_errors=True)
    db.delete(row)
    db.flush()
    return row.size


def empty(db: Session) -> int:
    """Empty: every entry, for good."""
    return sum(delete(db, entry_id) for (entry_id,) in db.query(RecycledRow.id).all())


def cleanup(db: Session) -> int:
    """Cleanup: entries older than the days kept. Returns how many went."""
    keep = days(db)
    cutoff = utcnow() - timedelta(days=keep)
    old = [(entry_id, folder) for (entry_id, folder) in db.query(RecycledRow.id, RecycledRow.folder).filter(RecycledRow.deleted_at < cutoff)] if keep > 0 else []
    old = [entry_id for entry_id, folder in old if offline.drive_down(folder) is None]
    for entry_id in old:
        delete(db, entry_id)
    return len(old)


def listing(db: Session) -> dict[str, Any]:
    keep = days(db)
    rows = db.query(RecycledRow).order_by(RecycledRow.deleted_at.desc(), RecycledRow.id.desc()).all()
    bins: dict[str, int] = {}
    for row in rows:
        root = os.path.dirname(row.folder)
        bins[root] = bins.get(root, 0) + row.size
    return {
        "days": keep,
        "total_size": sum(r.size for r in rows),
        "bins": [{"path": path, "size": size} for path, size in sorted(bins.items())],
        "items": [
            {
                "id": r.id,
                "deleted_at": r.deleted_at,
                "expires_at": r.deleted_at + timedelta(days=keep) if keep > 0 else None,
                "source": r.source,
                "media_type": r.media_type,
                "title_id": r.title_id,
                "title": r.title,
                "original_path": r.original_path,
                "files": len(r.items),
                "is_folder": r.is_folder,
                "size": r.size,
            }
            for r in rows
        ],
    }


CLEANUP_TASK = "recycle_bin_cleanup"


async def cleanup_task() -> None:
    """The scheduled cleanup (Settings > Schedules)."""
    from mastarr.indexers.base import db_call

    removed = await db_call(cleanup)
    if removed:
        log.info("Emptied %d old item%s from the recycle bin", removed, "s" if removed != 1 else "")


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    scheduler.register(CLEANUP_TASK, "Empty old files from the recycle bin", schedules.interval("recycle_cleanup"), cleanup_task, live="Emptying old files from the recycle bin")
