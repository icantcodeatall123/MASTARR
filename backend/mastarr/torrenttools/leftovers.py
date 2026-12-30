"""Download folder leftovers.

Ported from QBitTools DownloadJanitor.cs: finds what torrents leave behind in qBittorrent's save folders once they
are removed: .nfo / .txt / .exe / .url / checksum and image files, sample videos, unfinished ".!qB" parts, and
folders left with nothing else in them. Anything inside a torrent qBittorrent still has (seeding or
downloading) is never listed, and the save folders themselves are never listed. Real videos and archives are
left alone. Scanning only reads; `delete` removes what the user confirmed, checking the torrent list again first.

Differences: paths are the Mastarr container's (qBittorrent's paths go through remote path mappings), names
compare case-sensitively except on Windows, and deleting is permanent.
TODO(ref): QBitTools moves to the Recycle Bin when the drive has one; Mastarr's recycling bin setting arrives with
media management in phase 8.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import PurePath

JUNK_EXTENSIONS = frozenset(
    {
        ".nfo", ".txt", ".exe", ".url", ".lnk", ".sfv", ".md5", ".sha1", ".nzb", ".par2", ".srr", ".srs", ".html", ".htm",
        ".jpg", ".jpeg", ".png", ".gif", ".db", ".ini", ".website", ".torrent",
    }
)  # fmt: skip
VIDEO_EXTENSIONS = frozenset({".mkv", ".mp4", ".m4v", ".avi", ".ts", ".m2ts", ".mov", ".wmv", ".mpg", ".mpeg", ".webm"})
MAX_SAMPLE_BYTES = 500 * 1024 * 1024


@dataclass(frozen=True)
class LeftoverItem:
    path: str
    root: str
    size: int
    reason: str
    is_folder: bool

    @property
    def display(self) -> str:
        return self.path[len(self.root) + 1 :] if len(self.path) > len(self.root) + 1 else self.path


@dataclass
class LeftoverScan:
    roots: list[str]
    items: list[LeftoverItem]
    protected_torrents: int
    skipped_roots: list[str] = field(default_factory=list)


def normal(path: str) -> str:
    return os.path.normpath(os.path.abspath(path)).rstrip("\\/") or os.sep


def _key(path: str) -> str:
    return os.path.normcase(normal(path))


def classify(path: str, size: int) -> str | None:
    """Why a file is a leftover, or None when it isn't one (videos and archives never are)."""
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    if name.lower().endswith(".!qb"):
        return "unfinished download part (not in qBittorrent)"
    if ext in VIDEO_EXTENSIONS:
        folders = {p.lower() for p in PurePath(path).parts[:-1]}
        sample = "sample" in name.lower() or "sample" in folders or "samples" in folders
        return "sample video" if sample and size < MAX_SAMPLE_BYTES else None
    return f"leftover {ext} file" if ext in JUNK_EXTENSIONS else None


def too_broad(root: str) -> bool:
    """A save folder like "/" or "/data" would reach into the library; those are never scanned."""
    return len(PurePath(normal(root)).parts) < 3


def protected_paths(torrents: list[tuple[str | None, str | None, str]]) -> set[str]:
    """The content of every torrent qBittorrent still has: (content_path, save_path, name), already local."""
    paths: set[str] = set()
    for content_path, save_path, name in torrents:
        if content_path:
            paths.add(_key(content_path))
        if save_path and name:
            joined = _key(os.path.join(save_path, name))
            paths.add(joined)
            paths.add(joined + os.path.normcase(".!qB"))
    return paths


def _is_protected(path: str, protected: set[str]) -> bool:
    p = _key(path)
    if p in protected:
        return True
    # Inside a torrent's folder, or a folder that holds a torrent's content.
    return any(p.startswith(g + os.sep) or g.startswith(p + os.sep) for g in protected)


def find(roots: list[str], protected: set[str]) -> list[LeftoverItem]:
    """Walks the roots. Folders are checked bottom-up: a folder whose files are all leftovers and whose subfolders
    are all removable goes as one item; otherwise its leftover files are listed one by one."""
    items: list[LeftoverItem] = []
    root_keys = {_key(r) for r in roots}
    for root in (normal(r) for r in roots):
        if os.path.isdir(root):
            _visit(root, root, protected, items, root_keys)
    return items


def _visit(folder: str, root: str, protected: set[str], items: list[LeftoverItem], root_keys: set[str]) -> int | None:
    """The removable size of the folder, or None when it holds something to keep."""
    is_root = _key(folder) == _key(root)
    # Mastarr: another save folder inside this one is scanned on its own and never listed (QBitTools could list a
    # category folder under the default save path twice, or offer an empty one for deletion).
    if not is_root and (_key(folder) in root_keys or _is_protected(folder, protected)):
        return None
    try:
        with os.scandir(folder) as it:
            entries = list(it)
    except OSError:
        return None

    keep = False
    total = 0
    pending: list[LeftoverItem] = []
    for entry in entries:
        path = os.path.join(folder, entry.name)
        if entry.is_symlink():
            keep = True
            continue
        try:
            if entry.is_dir(follow_symlinks=False):
                size = _visit(path, root, protected, pending, root_keys)
                if size is None:
                    keep = True
                else:
                    total += size
                continue
            length = entry.stat(follow_symlinks=False).st_size
        except OSError:
            keep = True
            continue
        reason = None if _is_protected(path, protected) else classify(path, length)
        if reason is None:
            keep = True
            continue
        pending.append(LeftoverItem(path, root, length, reason, False))
        total += length

    if not keep and not is_root:
        # The whole folder goes; its own items are folded into it.
        removed_inside = len(pending)
        prefix = _key(folder) + os.sep
        items.extend(p for p in pending if not _key(p.path).startswith(prefix))
        items.append(LeftoverItem(folder, root, total, "empty folder" if removed_inside == 0 else f"folder with only leftovers ({removed_inside:,} inside)", True))
        return total
    items.extend(pending)
    return None


@dataclass
class DeleteResult:
    deleted: int = 0
    bytes: int = 0
    errors: list[str] = field(default_factory=list)


def delete(items: list[LeftoverItem], protected_now: set[str]) -> DeleteResult:
    """Deletes the confirmed items. Items inside a torrent qBittorrent now has (added since the scan), or outside
    the save folders, are skipped."""
    result = DeleteResult()
    for item in sorted(items, key=lambda i: len(i.path), reverse=True):
        path, root = normal(item.path), normal(item.root)
        if not _key(path).startswith(_key(root) + os.sep) or _is_protected(path, protected_now):
            result.errors.append(f"{item.display}: skipped (now part of a torrent in qBittorrent, or outside the save folders)")
            continue
        if not (os.path.isdir(path) if item.is_folder else os.path.isfile(path)):
            continue  # already gone (its folder went first)
        try:
            if item.is_folder:
                shutil.rmtree(path)
            else:
                os.remove(path)
        except OSError as e:
            result.errors.append(f"{item.display}: {e.strerror or e}")
            continue
        result.deleted += 1
        result.bytes += item.size
    return result
