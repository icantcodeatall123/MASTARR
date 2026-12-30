"""Offline drive protection (Mastarr's addition, built on Radarr's disk scan failsafe).

When a NAS share drops or a disk is unplugged, its root folder looks missing or empty, and an *arr would mark every
file there missing, unmonitor them or search for them all again. Before anything that would act on files missing from
a folder (disk scans, imports, renames, moves, subtitles, the recycle bin's cleanup), ask `drive_down(path)`: it says
why the drive holding the path can't be trusted right now, or None when it's there.

A drive is down when its NAS share (Settings > NAS) isn't mounted, when its root folder is missing or answers with an
error (a share that went away mid-session answers EIO or EHOSTDOWN), or when the root folder is empty while the library
has files in it (Radarr's "Rescan will not update movies as a failsafe"). A path that doesn't exist inside a root
folder that's there is genuinely missing (`missing`).

`sweep()` (from the "check_nas" task) follows the root folders: it tells the admins when one goes offline and when it
comes back, and then processes the downloads waiting to import there.
"""

from __future__ import annotations

import errno
import logging
import os
import time
from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from mastarr import health, notifications
from mastarr.db import session_scope
from mastarr.health import HealthResult, HealthType

log = logging.getLogger(__name__)

# How long a drive's state is trusted before it's checked again: a disk scan of thousands of titles asks once per root
# folder instead of once per title. Tests set it to 0.
TTL = 20.0
LINK = "/system/status"

Kind = Literal["disconnected", "missing", "unreadable", "empty"]


@dataclass(frozen=True)
class Outage:
    folder: str  # the root folder (or NAS mount point) that's down
    kind: Kind
    reason: str

    def __str__(self) -> str:
        return self.reason


class DriveOffline(Exception):
    """Raised by actions a person asked for (deleting from the recycle bin, moving a title) on a drive that's down."""

    def __init__(self, outage: Outage) -> None:
        super().__init__(f"{outage.reason}: try again once it's back")
        self.outage = outage


_cache: dict[str, tuple[float, Outage | None]] = {}
_roots: tuple[float, list[str]] = (0.0, [])
_down: dict[str, Outage] = {}  # what the last sweep found, by root folder


def reset() -> None:
    """Forget what was checked (tests; a root folder added or removed)."""
    global _roots
    _cache.clear()
    _roots = (0.0, [])
    _down.clear()


def _norm(path: str) -> str:
    flat = path.replace("\\", "/").rstrip("/")
    return flat.casefold() if len(flat) >= 2 and flat[1] == ":" else flat


def _under(parent: str, path: str) -> bool:
    p, c = _norm(parent), _norm(path)
    return bool(p) and (c == p or c.startswith(p + "/"))


def _root_folders() -> list[str]:
    global _roots
    now = time.monotonic()
    if TTL and now - _roots[0] < TTL:
        return _roots[1]
    from mastarr.models import RootFolderRow

    with session_scope() as db:
        paths = [p for (p,) in db.query(RootFolderRow.path)]
    _roots = (now, paths)
    return paths


def _share_mount(path: str) -> str | None:
    """/nas/<letter> when the path is on a NAS share Mastarr mounts."""
    from mastarr import nas

    flat = path.replace("\\", "/")
    prefix = nas.MOUNT_ROOT + "/"
    if not flat.startswith(prefix):
        return None
    letter = flat[len(prefix) :].split("/", 1)[0]
    return prefix + letter if len(letter) == 1 and letter.isalpha() else None


def _has_files(root: str) -> bool:
    """Whether the library has files in the root folder (a new library's empty root folder isn't a drive gone)."""
    from mastarr.models import EpisodeFileRow, MovieFileRow, MovieRow, SeriesRow

    like = root.rstrip("\\/").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with session_scope() as db:
        if db.query(MovieFileRow.id).join(MovieRow, MovieRow.id == MovieFileRow.movie_id).filter(MovieRow.path.like(like, escape="\\")).first() is not None:
            return True
        return db.query(EpisodeFileRow.id).join(SeriesRow, SeriesRow.id == EpisodeFileRow.series_id).filter(SeriesRow.path.like(like, escape="\\")).first() is not None


def _probe(folder: str, root: bool) -> Outage | None:
    try:
        with os.scandir(folder) as entries:
            empty = next(entries, None) is None
    except FileNotFoundError:
        return Outage(folder, "missing", f"{folder} doesn't exist")
    except NotADirectoryError:
        return Outage(folder, "missing", f"{folder} isn't a folder")
    except OSError as e:
        return Outage(folder, "unreadable", f"{folder} can't be read ({e.strerror or errno.errorcode.get(e.errno or 0, e)})")
    if empty and root and _has_files(folder):
        return Outage(folder, "empty", f"{folder} is empty")
    return None


def _check(folder: str, root: bool, fresh: bool) -> Outage | None:
    now = time.monotonic()
    key = _norm(folder)
    if not fresh and TTL:
        hit = _cache.get(key)
        if hit is not None and now - hit[0] < TTL:
            return hit[1]
    outage = _probe(folder, root)
    _cache[key] = (now, outage)
    return outage


def drive_down(path: str | None, fresh: bool = False) -> Outage | None:
    """Why the drive holding `path` can't be trusted right now, or None when it's there (or Mastarr can't tell: a
    path outside every root folder and NAS share)."""
    if not path:
        return None
    from mastarr import nas

    mount = _share_mount(path)
    if mount is not None and nas.available() and not nas.is_mounted(mount):
        letter = mount.rsplit("/", 1)[1]
        return Outage(mount, "disconnected", f"{mount} isn't connected (NAS share {letter}:\\)")
    roots = [r for r in _root_folders() if _under(r, path)]
    if roots:
        return _check(max(roots, key=len), True, fresh)
    if mount is not None:
        return _check(mount, False, fresh)
    return None


def missing(path: str) -> bool:
    """Whether `path` is genuinely not there (as opposed to unreadable: an error isn't proof it's gone)."""
    try:
        os.stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def check_writable(path: str | None) -> None:
    """Raise DriveOffline when the drive holding `path` is down (actions a person asked for)."""
    outage = drive_down(path, fresh=True)
    if outage is not None:
        raise DriveOffline(outage)


def down() -> list[Outage]:
    """The root folders the last sweep found offline."""
    return list(_down.values())


async def sweep() -> None:
    """Check every root folder now: tell the admins when one goes offline or comes back, and import what was waiting
    for it once it's back."""
    import asyncio

    roots = await asyncio.to_thread(_root_folders)
    found: dict[str, Outage] = {}
    for root in roots:
        outage = await asyncio.to_thread(drive_down, root, True)
        if outage is not None:
            found[root] = outage
    gone = [r for r in found if r not in _down]
    back = [r for r in _down if r not in found and r in roots]
    _down.clear()
    _down.update(found)
    for root in gone:
        log.warning("Root folder %s is offline: %s. Scans, imports and file changes there are paused.", root, found[root])
        await notifications.alert(
            "drives",
            f"{root} is offline",
            f"{found[root]}. Mastarr has paused disk scans, imports and file changes there until it's back, so nothing is marked missing or downloaded again.",
            level="critical",
            link=LINK,
        )
    for root in back:
        log.info("Root folder %s is back", root)
        await notifications.alert("drives", f"{root} is back", "Disk scans, imports and file changes there have resumed.", level="success", link=LINK)
    if back:
        from mastarr.commands import commands
        from mastarr.downloadclients.processing import PROCESS_COMMAND

        try:
            commands.push(PROCESS_COMMAND, {}, trigger="system")
        except (RuntimeError, KeyError):
            pass


@health.register
def offline_check(db: Session) -> list[HealthResult]:
    from mastarr.models import RootFolderRow

    results = []
    for (root,) in db.query(RootFolderRow.path).order_by(RootFolderRow.path):
        outage = drive_down(root)
        if outage is not None and outage.kind != "missing":
            results.append(HealthResult("OfflineDriveCheck", HealthType.ERROR, f"{root} is offline: {outage}. Scans, imports and file changes there are paused.", LINK))
    return results
