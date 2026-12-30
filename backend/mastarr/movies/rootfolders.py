"""Root folders.

Ported from Radarr src/NzbDrone.Core/RootFolders/RootFolderService.cs: Add (rooted, existing, unique, writable),
free and total space, unmapped folders (folders not used by a movie, honouring the folder format's depth and
skipping special folders) and GetBestRootFolderPath. Changing a root folder's path is Mastarr's (`change`), and so are
the snapshots: what each root folder looks like on disk, kept in memory and measured again in the background.
"""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from mastarr.core import disk
from mastarr.core.ospath import OsPath
from mastarr.core.paths import get_clean_path, get_relative_path, is_parent_path, join, path_equals, path_key
from mastarr.models import MovieRow, RootFolderRow

log = logging.getLogger(__name__)

SPECIAL_FOLDERS = {"$recycle.bin", "system volume information", "recycler", "lost+found", ".appledb", ".appledesktop", ".appledouble", "@eadir", ".grab"}


class RootFolderError(ValueError):
    pass


@dataclass
class UnmappedFolder:
    name: str
    path: str
    relative_path: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "path": self.path, "relative_path": self.relative_path}


@dataclass
class RootFolder:
    id: int
    path: str
    accessible: bool = False
    free_space: int | None = None
    total_space: int | None = None
    unmapped_folders: list[UnmappedFolder] = field(default_factory=list)
    # its folders haven't been read yet (a snapshot is being made): `unmapped_folders` is empty for now
    scanning: bool = False

    def to_dict(self, include_unmapped: bool = True) -> dict[str, Any]:
        data: dict[str, Any] = {"id": self.id, "path": self.path, "accessible": self.accessible, "free_space": self.free_space, "total_space": self.total_space}
        if include_unmapped:
            data["unmapped_folders"] = [u.to_dict() for u in self.unmapped_folders]
            data["scanning"] = self.scanning
        return data


def all_rows(db: Session, media_type: str = "movie") -> list[RootFolderRow]:
    return db.query(RootFolderRow).filter_by(media_type=media_type).order_by(RootFolderRow.path).all()


def movie_paths(db: Session) -> list[str]:
    return [p for (p,) in db.query(MovieRow.path)]


def startup_folder() -> str:
    """AppFolderInfo.StartUpFolder: the folder Mastarr runs from."""
    return str(Path(__file__).resolve().parents[2])


def system_folders() -> list[str]:
    """SystemFolders.GetSystemFolders."""
    if os.name == "nt":
        return [os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"]
    if sys.platform == "darwin":
        return ["/System"]
    return ["/bin", "/boot", "/lib", "/sbin", "/proc", "/usr/bin"]


def _relationship(folder: str, path: str) -> str | None:
    return "set to" if path_equals(folder, path) else "child of" if is_parent_path(folder, path) else None


def _validate(db: Session, path: str, media_type: str, root_folder_id: int | None = None) -> str:
    """RootFolderService.Add's checks and the controller's path validators (StartupFolderValidator,
    SystemFolderValidator) in Radarr's order. TODO(ref): MappedNetworkDriveValidator (Windows services only) and
    RecycleBinValidator (no recycle bin yet) are skipped."""
    path = (path or "").strip()
    if not path or not OsPath(path).is_rooted:
        raise RootFolderError("Invalid path")
    if any(path_equals(r.path, path) for r in all_rows(db, media_type) if r.id != root_folder_id):
        raise RootFolderError("Root folder already exists.")
    if relationship := _relationship(startup_folder(), path):
        raise RootFolderError(f"Path '{path}' cannot be {relationship} the start up folder")
    if not disk.folder_exists(path):
        raise RootFolderError("Can't add root directory that doesn't exist." if root_folder_id is None else "That folder doesn't exist. Create it first.")
    for system in system_folders():
        if relationship := _relationship(system, path):
            raise RootFolderError(f"Path '{path}' is {relationship} system folder {system}")
    if not disk.folder_writable(path):
        raise RootFolderError(f"Root folder path '{path}' is not writable by the Mastarr user")
    return get_clean_path(path) or path


def add(db: Session, path: str, media_type: str = "movie") -> RootFolder:
    row = RootFolderRow(media_type=media_type, path=_validate(db, path, media_type))
    forget(row.path)
    db.add(row)
    db.flush()
    return details(db, row, folder_depth(db, media_type))


def change(db: Session, root_folder_id: int, path: str) -> tuple[RootFolder, list[tuple[int, str, str]]]:
    """Mastarr: point a root folder at another folder (Radarr only adds and removes them). Its titles keep their
    folder below the root. Returns the moves (title id, old folder, new folder) for `mediafiles.move.queue` when the
    files should follow; without them only the paths change (the files were moved outside Mastarr)."""
    from mastarr.models import SeriesRow

    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise LookupError("Root folder not found")
    old, new = row.path, _validate(db, path, row.media_type, row.id)
    moves: list[tuple[int, str, str]] = []
    if not path_equals(old, new):
        titles = db.query(MovieRow if row.media_type == "movie" else SeriesRow).all()
        # Moving a title's folder into itself can't work, and a title folder isn't a root folder.
        if any(path_equals(t.path, new) or is_parent_path(t.path, new) for t in titles):
            raise RootFolderError(f"Path '{new}' is inside the folder of an existing {'movie' if row.media_type == 'movie' else 'series'}")
        for title in titles:
            if is_parent_path(old, title.path):
                destination = join(new, get_relative_path(old, title.path))
                moves.append((title.id, title.path, destination))
                title.path = destination
            if path_equals(old, title.root_folder_path):
                title.root_folder_path = new
            elif is_parent_path(old, title.root_folder_path):
                title.root_folder_path = join(new, get_relative_path(old, title.root_folder_path))
        row.path = new
        db.flush()
        forget(old)
    return details(db, row, folder_depth(db, row.media_type)), moves


def remove(db: Session, root_folder_id: int) -> None:
    row = db.get(RootFolderRow, root_folder_id)
    if row is None:
        raise LookupError("Root folder not found")
    db.delete(row)
    db.flush()
    forget(row.path)


def folder_depth(db: Session, media_type: str = "movie") -> int:
    """The number of sub folders the movie (or series) folder format adds (Path.DirectorySeparatorChar count)."""
    from mastarr import settings
    from mastarr.settings.sections import NamingSettings, TvNamingSettings

    fmt = settings.get(db, NamingSettings).movie_folder_format if media_type == "movie" else settings.get(db, TvNamingSettings).series_folder_format
    return fmt.count("/") + fmt.count("\\")


def details(db: Session, row: RootFolderRow, depth: int = 0, with_unmapped: bool = True, fresh: bool = False) -> RootFolder:
    """The root folder as its snapshot has it. A missing or old snapshot is measured again in the background (the
    first look reads the free space in line and the folders in the background: `scanning` until they're in);
    `fresh` reads everything now."""
    want = depth if with_unmapped else None
    snap = _snapshots.get(path_key(row.path))
    if fresh or not background:
        snap = _measure(row.path, want)
    else:
        if snap is None:
            snap = _measure(row.path, None)
        now = time.monotonic()
        listing_due = want is not None and snap.accessible and (want not in snap.listed or snap.stale or now - snap.listed[want] > LISTING_TTL)
        if listing_due or now - snap.measured > SPACE_TTL:
            _refresh(row.path, want if listing_due else None, row.media_type)
    folder = RootFolder(row.id, row.path, snap.accessible, snap.free_space, snap.total_space)
    if want is not None and snap.accessible:
        if want in snap.folders:
            from mastarr.models import SeriesRow

            taken = movie_paths(db) if row.media_type == "movie" else [p for (p,) in db.query(SeriesRow.path)]
            folder.unmapped_folders = _unmapped(row.path, snap.folders[want], taken)
        else:
            folder.scanning = True
    return folder


def unmapped_folders(path: str, movie_folders: list[str], depth: int = 0) -> list[UnmappedFolder]:
    """GetUnmappedFolders, read from disk now. The library's folders are looked up by `path_key` (Radarr compares each
    folder with each movie: thousands by thousands took seconds on a big library, and every Add dialog asks for the
    root folders)."""
    if not disk.folder_exists(path):
        log.debug("Path supplied does not exist: %s", path)
        return []
    return _unmapped(path, _listing(path, depth), movie_folders)


def _listing(path: str, depth: int) -> list[str]:
    """The folders `depth` levels below the root folder (the folder format's sub folders)."""
    possible = disk.get_directories(path)
    for _ in range(depth):
        possible = [d for p in possible for d in disk.get_directories(p)]
    return possible


def _unmapped(path: str, possible: list[str], movie_folders: list[str]) -> list[UnmappedFolder]:
    taken = {path_key(m) for m in movie_folders}
    results = []
    for folder in possible:
        if path_key(folder) in taken:
            continue
        name = os.path.basename(folder.rstrip("\\/"))
        if name.startswith(".") or name.lower() in SPECIAL_FOLDERS:
            continue  # hidden (Unix) or a special folder
        results.append(UnmappedFolder(name=name, path=folder, relative_path=get_relative_path(path, folder) if is_parent_path(path, folder) else name))
    return sorted(results, key=lambda u: u.name.casefold())


def delete_unmapped(db: Session, row: RootFolderRow, paths: list[str]) -> dict[str, list[str]]:
    """Library Import (Mastarr's addition): send folders no title uses, ones that can't be matched, to the Recycle Bin.
    Only folders the root folder lists as unmapped right now; anything else (a title's folder, a path elsewhere) is
    refused. Raises DriveOffline when the root folder's drive is down."""
    from mastarr import offline, recyclebin

    offline.check_writable(row.path)
    unmapped = {path_key(u.path): u for u in details(db, row, folder_depth(db, row.media_type)).unmapped_folders}
    deleted, errors = [], []
    for path in dict.fromkeys(paths):
        folder = unmapped.get(path_key(path))
        if folder is None:
            errors.append(f"{path} isn't an unmapped folder in {row.path}")
            continue
        try:
            recyclebin.discard(db, [folder.path], recyclebin.Origin("Library Import", row.media_type, None, folder.name))
        except OSError as e:
            errors.append(f"{folder.name}: {e}")
            continue
        deleted.append(folder.path)
    _drop(row.path, deleted)
    return {"deleted": deleted, "errors": errors}


def best_root_folder_path(db: Session, path: str, media_type: str = "movie", roots: list[str] | None = None) -> str:
    """GetBestRootFolderPath: the longest root folder containing the path, else the path's parent. `roots` saves the
    query when asking for many paths."""
    candidates = [r for r in (roots if roots is not None else [row.path for row in all_rows(db, media_type)]) if is_parent_path(r, path)]
    if not candidates:
        directory = OsPath(path).directory
        return directory.path_without_trailing_slash if not directory.is_empty else path
    return get_clean_path(max(candidates, key=len)) or path



# -- snapshots (Mastarr) -------------------------------------------------------------------------------------------
# A root folder on a network share answers slowly: free space is a round trip, and listing 3,000 movie folders on a
# busy NAS took 30 seconds, while every Add dialog, Settings > Media Management and Library Import ask for root
# folders. Requests read the last snapshot; one older than these (or marked stale by an import or a delete) is
# measured again in a background thread, one at a time per folder, and a changed listing tells open pages through
# "rootfolder.scanned" (only root folders are fetched again; "rootfolder.updated" is for edits). Tests read from disk
# in line (`background = False`).

SPACE_TTL = 60.0  # seconds free space is good for
LISTING_TTL = 600.0  # seconds a listing is good for, unless something marked it stale
background = True


@dataclass(frozen=True)
class _Snapshot:
    path: str
    accessible: bool = False
    free_space: int | None = None
    total_space: int | None = None
    measured: float = 0.0
    folders: dict[int, list[str]] = field(default_factory=dict)  # folder format depth -> the folders that deep
    listed: dict[int, float] = field(default_factory=dict)
    stale: bool = False


_snapshots: dict[str, _Snapshot] = {}
_busy: set[str] = set()
_lock = threading.Lock()


def _measure(path: str, depth: int | None) -> _Snapshot:
    """Read the root folder from disk now: its space, and its folders `depth` deep unless that's None."""
    key = path_key(path)
    old = _snapshots.get(key) or _Snapshot(path)
    accessible = disk.folder_exists(path)
    space = disk.get_space(path) if accessible else None
    folders, listed, stale = dict(old.folders), dict(old.listed), old.stale
    if not accessible:
        folders, listed = {}, {}
    elif depth is not None:
        folders[depth] = _listing(path, depth)
        listed[depth] = time.monotonic()
        stale = False
    snap = _Snapshot(path, accessible, space[0] if space else None, space[1] if space else None, time.monotonic(), folders, listed, stale)
    with _lock:
        _snapshots[key] = snap
    return snap


def _refresh(path: str, depth: int | None, media_type: str) -> None:
    """Measure the root folder again in a background thread, unless that's already happening."""
    key = path_key(path)
    with _lock:
        if key in _busy:
            return
        _busy.add(key)

    def run() -> None:
        from mastarr.realtime import broker

        try:
            before = _snapshots.get(key)
            after = _measure(path, depth)
            if before is None or before.accessible != after.accessible or (depth is not None and before.folders.get(depth) != after.folders.get(depth)):
                broker.publish("rootfolder.scanned", {"media_type": media_type}, audience="admin")
        except Exception:
            log.exception("Couldn't read the root folder %s", path)
        finally:
            with _lock:
                _busy.discard(key)

    threading.Thread(target=run, name=f"rootfolder {path}", daemon=True).start()


def warm() -> None:
    """At start: read every root folder in the background, so the first page that asks has it."""
    if not background:
        return

    def run() -> None:
        from mastarr.db import session_scope

        try:
            with session_scope() as db:
                depths = {media_type: folder_depth(db, media_type) for media_type in ("movie", "tv")}
                rows = [(r.path, r.media_type) for r in db.query(RootFolderRow)]
        except Exception:
            log.exception("Couldn't list the root folders")
            return
        for path, media_type in rows:
            _refresh(path, depths[media_type], media_type)

    threading.Thread(target=run, name="rootfolder warm", daemon=True).start()


def mark_stale(path: str) -> None:
    """Something changed folders under `path` (an import, a move, a delete): the root folder holding it is listed again
    the next time it's asked for."""
    with _lock:
        for key, snap in _snapshots.items():
            if path_equals(snap.path, path) or is_parent_path(snap.path, path):
                _snapshots[key] = replace(snap, stale=True)


def forget(path: str) -> None:
    """A root folder was added, moved or removed: no snapshot of that path."""
    with _lock:
        _snapshots.pop(path_key(path), None)


def _drop(path: str, gone: list[str]) -> None:
    """Folders Mastarr just deleted from the root folder leave its snapshot at once (and it's listed again later)."""
    keys = {path_key(g) for g in gone}
    with _lock:
        snap = _snapshots.get(path_key(path))
        if snap is not None:
            folders = {depth: [f for f in found if path_key(f) not in keys] for depth, found in snap.folders.items()}
            _snapshots[path_key(path)] = replace(snap, folders=folders, stale=True)

# -- the library editors (Radarr MovieEditorController, Sonarr SeriesEditorController) ---------------------------------


def apply_tags(current: list[int] | None, tags: list[int], how: str) -> list[int]:
    """ApplyTags: add the tags, remove them, or replace the title's tags with them."""
    if how == "remove":
        return sorted(set(current or []) - set(tags))
    if how == "replace":
        return sorted(set(tags))
    return sorted(set(current or []) | set(tags))


def paths_in_root(db: Session, media_type: str, root: str, titles: list[tuple[int, str, str | None]], others: list[tuple[int, str]]) -> tuple[dict[int, str], list[str]]:
    """MoviePathBuilder/SeriesPathBuilder.BuildPath for the editors' new root folder. `titles` is (id, current path,
    built folder name or None): with a built name (the files move) the title goes there, else it keeps its folder
    relative to its current root folder (useExistingRelativeFolder). Returns the new paths, and the paths that would
    clash with a title that stays put (`others`: every title's id and path) or with each other."""
    roots = [r.path for r in all_rows(db, media_type)]
    moving = {i for i, _, _ in titles}
    taken = {path_key(p) for i, p in others if i not in moving}
    out: dict[int, str] = {}
    clashes: list[str] = []
    for title_id, path, built in titles:
        if built is None:
            current = [r for r in roots if is_parent_path(r, path)]
            built = get_relative_path(max(current, key=len), path) if current else os.path.basename(path.rstrip("\\/"))
        new_path = join(root.rstrip("\\/"), built)
        key = path_key(new_path)
        if key in taken:
            clashes.append(new_path)
        taken.add(key)
        out[title_id] = new_path
    return out, clashes
