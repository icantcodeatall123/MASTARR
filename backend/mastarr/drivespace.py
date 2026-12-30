"""Drive space (Mastarr's addition): the drives you choose to track, how full each is, and how much of that is the
library's movies and series. It only reports; nothing here changes anything.

Drives are the machine's drive letters on Windows (mapped network drives included) and its real mounts elsewhere (in
Docker, the volumes). A tracked path that isn't a drive root counts as the drive it's on.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from mastarr.models import (
    EpisodeFileRow,
    MovieFileRow,
    MovieRow,
    RootFolderRow,
    SeriesRow,
)

log = logging.getLogger(__name__)

WINDOWS = sys.platform == "win32"

# Linux filesystems that aren't storage (Docker also bind-mounts single files like /etc/hosts; those aren't folders)
_PSEUDO_FS = {
    "autofs", "binfmt_misc", "bpf", "cgroup", "cgroup2", "configfs", "debugfs", "devpts", "devtmpfs", "efivarfs", "fusectl",
    "hugetlbfs", "mqueue", "nsfs", "overlay", "proc", "pstore", "ramfs", "rpc_pipefs", "securityfs", "squashfs", "sysfs",
    "tmpfs", "tracefs", "shm",
}  # fmt: skip
_NETWORK_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "fuse.sshfs", "fuse.rclone", "9p"}
_SYSTEM_MOUNTS = ("/proc", "/sys", "/dev", "/run", "/etc", "/boot")


def _windows_drive(root: str) -> dict[str, Any] | None:
    """A drive letter's kind, volume label and, for a mapped network drive, the share it maps (None: an optical drive)."""
    import ctypes

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kind = {2: "removable", 3: "local", 4: "network", 6: "local"}.get(kernel32.GetDriveTypeW(root))
    if kind is None:
        return None
    label = ctypes.create_unicode_buffer(261)
    has_label = kernel32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0)
    remote = None
    if kind == "network":
        buffer, size = ctypes.create_unicode_buffer(1024), ctypes.c_ulong(1024)
        if ctypes.windll.mpr.WNetGetConnectionW(root.rstrip("\\"), buffer, ctypes.byref(size)) == 0:  # type: ignore[attr-defined]
            remote = buffer.value
    return {"path": root, "label": label.value if has_label else "", "kind": kind, "remote": remote}


def _windows_drives() -> list[dict[str, Any]]:
    return [d for root in os.listdrives() if (d := _windows_drive(root)) is not None]  # type: ignore[attr-defined]


def _posix_drives() -> list[dict[str, Any]]:
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return [{"path": "/", "label": "", "kind": "local", "remote": None}]
    out: dict[int, dict[str, Any]] = {}
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mount, fs = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fs in _PSEUDO_FS or any(mount == p or mount.startswith(p + "/") for p in _SYSTEM_MOUNTS) or not os.path.isdir(mount):
            continue
        try:
            dev = os.stat(mount).st_dev
        except OSError:
            continue
        network = fs in _NETWORK_FS
        if dev not in out or len(mount) < len(out[dev]["path"]):  # the same volume mounted twice: its shortest path
            out[dev] = {"path": mount, "label": "", "kind": "network" if network else "local", "remote": device if network else None}
    return sorted(out.values(), key=lambda d: d["path"])


def detected() -> list[dict[str, Any]]:
    """The drives this machine has, for choosing which to track."""
    try:
        drives = _windows_drives() if WINDOWS else _posix_drives()
    except Exception as e:  # noqa: BLE001 - a listing that fails shouldn't break the page
        log.warning("Couldn't list drives: %s", e)
        drives = []
    return [{**d, **_usage(d["path"])} for d in drives]


def _usage(path: str) -> dict[str, Any]:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return {"online": False, "total": None, "used": None, "free": None}
    return {"online": True, "total": usage.total, "used": usage.total - usage.free, "free": usage.free}


def _key(path: str) -> str:
    """Which drive a path is on, as text: its drive (or \\\\server\\share) on Windows, else the path itself."""
    if WINDOWS:
        return os.path.splitdrive(path)[0].rstrip("\\/").upper()
    return path


def _media_bytes(db: Session) -> list[tuple[str, str, int]]:
    """(movie|tv, title folder, bytes of its files) for every title with files."""
    movies = db.query(MovieRow.path, func.sum(MovieFileRow.size)).join(MovieFileRow, MovieFileRow.movie_id == MovieRow.id).group_by(MovieRow.id)
    series = db.query(SeriesRow.path, func.sum(EpisodeFileRow.size)).join(EpisodeFileRow, EpisodeFileRow.series_id == SeriesRow.id).group_by(SeriesRow.id)
    return [("movie", p, int(s or 0)) for p, s in movies] + [("tv", p, int(s or 0)) for p, s in series]


def drive_of(tracked: list[dict[str, Any]], roots: list[str]) -> Any:
    """A function from a title folder to the index of the tracked drive it's on (or None)."""
    if WINDOWS:
        keys: dict[str, int] = {}
        for i, drive in enumerate(tracked):
            keys.setdefault(_key(drive["path"]), i)
            if drive.get("remote"):  # M: and \\nas\media are the same place
                keys.setdefault(_key(drive["remote"]), i)
        return lambda path: keys.get(_key(path))
    # elsewhere by device: each root folder's, then each title by the root folder it's in
    devices: dict[int, int] = {}
    for i, drive in enumerate(tracked):
        try:
            devices.setdefault(os.stat(drive["path"]).st_dev, i)
        except OSError:
            continue
    root_owner: dict[str, int | None] = {}
    for root in roots:
        try:
            root_owner[root] = devices.get(os.stat(root).st_dev)
        except OSError:
            root_owner[root] = None
    ordered = sorted(root_owner, key=len, reverse=True)

    def owner(path: str) -> int | None:
        root = next((r for r in ordered if path == r or path.startswith(r.rstrip("/") + "/")), None)
        return root_owner[root] if root is not None else None

    return owner


def mark_suggested(drives: list[dict[str, Any]], roots: list[str]) -> list[dict[str, Any]]:
    """`suggested` on the drives that hold a root folder, the likely media drives."""
    owner = drive_of(drives, roots)
    holding = {owner(root) for root in roots}
    return [{**d, "suggested": i in holding} for i, d in enumerate(drives)]


def tracked_drives(db: Session, paths: list[str]) -> list[dict[str, Any]]:
    """The tracked drives: total, used and free, and how much of the used space is movies, series and everything else."""
    mounts = {d["path"]: d for d in _posix_drives()} if paths and not WINDOWS else {}
    tracked = []
    for path in paths:
        info = None
        try:
            if WINDOWS and len(_key(path)) == 2:  # a drive letter: only that drive is asked (a lost network drive is slow)
                info = _windows_drive(_key(path) + "\\")
            elif not WINDOWS:
                info = mounts.get(path)
        except Exception as e:  # noqa: BLE001 - the numbers still show without the label
            log.debug("Drive details for %s: %s", path, e)
        info = info or {"label": "", "kind": "local", "remote": None}
        tracked.append({"path": path, "label": info["label"], "kind": info["kind"], "remote": info["remote"], **_usage(path), "movies": 0, "tv": 0})
    if tracked:
        owner = drive_of(tracked, [r for (r,) in db.query(RootFolderRow.path)])
        for media_type, path, size in _media_bytes(db):
            i = owner(path)
            if i is not None:
                tracked[i]["movies" if media_type == "movie" else "tv"] += size
    for drive in tracked:
        drive["other"] = max(0, (drive["used"] or 0) - drive["movies"] - drive["tv"]) if drive["online"] else None
    return tracked
