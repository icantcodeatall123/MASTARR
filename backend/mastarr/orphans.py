"""File Management > Orphaned Files (Mastarr's addition): files in the media folders that nothing in the library
points to, for an admin to look through and delete.

A file in a title's folder belongs to the library when it's the movie's or an episode's file, a subtitle the library
knows, or goes with one of those: named after it (subtitles, .nfo, Kodi's -thumb.jpg), or one of the artwork and info
files players keep in a title's folder (poster.jpg, fanart.jpg, tvshow.nfo, season01-poster.jpg, ...). Extras (Plex's
extras folders and suffixes) and Plex's optimized versions are left alone, and so is a video a disk scan would import
(for a movie without a file, or an episode without one) or that names an episode the library doesn't list (TMDB numbers
some series differently: CatDog's double episodes, a season of specials), with the files named after it. Everything
else in a title's folder is an orphan: other copies, samples, release notes, archives, partial downloads. A folder in a
root folder that isn't any title's, and a file lying in the root folder itself, are orphans too; one named for a title
in the library says so, and one named for a movie without a file is left out (it's waiting to be imported). A
hardlinked file frees no space when it goes (`linked`; `frees` counts only files with one link).

The scan is a background command over the root folders chosen on the page; its result is kept until the next scan.
Nothing is deleted unless it's picked on the page: a delete takes only paths the last scan found that still aren't
the library's, and sends each to the Recycle Bin.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import offline, recyclebin
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.core.paths import path_key
from mastarr.db import session_scope
from mastarr.mediafiles.models import is_video_file
from mastarr.mediafiles.service import EXCLUDED_EXTRA_FILES_REGEX, EXCLUDED_FILES_REGEX
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    RootFolderRow,
    SeriesMetadataRow,
    SeriesRow,
    SubtitleFileRow,
)
from mastarr.movies import rootfolders
from mastarr.parser.common import IGNORE_CASE, net_regex
from mastarr.parser.tv import parser as tv_parser
from mastarr.realtime import broker

log = logging.getLogger(__name__)

COMMAND = "find_orphans"
MIN_VIDEO = 50 * 1024**2  # smaller videos are samples, never what a disk scan imports
LIST_WORKERS = 8  # folders listed at once (a NAS answers several at a time)

# folders never looked in: the system's and the NAS's own, the Recycle Bin, Plex's optimized versions
_SKIPPED_FOLDERS = {"@eadir", "#recycle", "#snapshot", "$recycle.bin", "system volume information", "lost+found", "plex versions", ".@__thumb"}
# a title's extras (Plex's and Kodi's folders): kept as they are
_EXTRAS_FOLDER = net_regex(r"^(?:extras|extrafanart|extrathumbs|behind the scenes|deleted scenes|featurettes|interviews|other|scenes|shorts|trailers)$", IGNORE_CASE)
# artwork and info files players keep in a title's (or a season's) folder
_TITLE_FILES = net_regex(
    r"^(?:(?:poster|folder|cover|default|movie|show|fanart|backdrop|background|banner|clearart|clearlogo|logo|landscape|thumb|disc|discart|keyart|characterart|spine)\d*"
    r"|season(?:\d+|-specials|-all)(?:-(?:poster|banner|fanart|landscape|thumb))?)\.(?:jpe?g|png|webp|tbn|gif)$"
    r"|^(?:movie|tvshow|season)\.nfo$|^theme\.(?:mp3|flac|m4a)$|^\.plexmatch$",
    IGNORE_CASE,
)
_SAMPLE = net_regex(r"(?:\b|_)sample(?:\b|_)", IGNORE_CASE)

KINDS = {
    "subtitle": {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup", ".smi"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tbn"},
    "info": {".nfo", ".txt", ".xml", ".url", ".html", ".htm", ".md", ".sfv", ".md5", ".srr", ".log", ".json"},
    "archive": {".rar", ".zip", ".7z", ".tar", ".gz", ".par2", ".r00", ".001"},
    "partial": {".!qb", ".part", ".partial", ".!ut", ".crdownload", ".tmp"},
}

_last: dict[str, Any] | None = None  # the last scan: {"scanned_at", "folders", "skipped", "items": [...]}
progress: dict[str, Any] = {"running": False, "checked": 0, "total": 0}


def _kind(path: str) -> str:
    if is_video_file(path):
        return "video"
    ext = os.path.splitext(path)[1].lower()
    if ext[:2] == ".r" and ext[2:].isdigit():  # .r01, .r02, ...: RAR volumes
        return "archive"
    return next((kind for kind, extensions in KINDS.items() if ext in extensions), "other")


def _skipped_folder(name: str) -> bool:
    return name.startswith(".") or name.lower() in _SKIPPED_FOLDERS


def _modified(stamp: float) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat()


# -- what the library holds ------------------------------------------------------------------------------------------


def _load(db: Session, folders: list[str]) -> dict[str, Any]:
    """Everything the scan needs from the database, read at once so no session stays open while folders are listed."""
    roots = {path_key(p): (p, t) for p, t in db.query(RootFolderRow.path, RootFolderRow.media_type)}
    chosen = [roots[path_key(f)] for f in folders if path_key(f) in roots] if folders else list(roots.values())
    titles: list[dict[str, Any]] = []
    for movie_id, path, title, year, poster, relative in (
        db.query(MovieRow.id, MovieRow.path, MovieMetadataRow.title, MovieMetadataRow.year, MovieMetadataRow.poster_path, MovieFileRow.relative_path)
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .outerjoin(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id)
    ):
        titles.append({"media_type": "movie", "id": movie_id, "path": path, "title": title, "year": year, "poster_path": poster, "videos": [relative] if relative else [], "subtitles": []})
    shows: dict[int, dict[str, Any]] = {}
    for series_id, path, title, year, poster in db.query(SeriesRow.id, SeriesRow.path, SeriesMetadataRow.title, SeriesMetadataRow.year, SeriesMetadataRow.poster_path).join(
        SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id
    ):
        shows[series_id] = {"media_type": "tv", "id": series_id, "path": path, "title": title, "year": year, "poster_path": poster, "videos": [], "subtitles": [], "episodes": set(), "missing": set()}
    for series_id, relative in db.query(EpisodeFileRow.series_id, EpisodeFileRow.relative_path):
        if series_id in shows:
            shows[series_id]["videos"].append(relative)
    for series_id, season, number, file_id in db.query(EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number, EpisodeRow.episode_file_id):
        if series_id in shows:
            shows[series_id]["episodes"].add((season, number))
            if not file_id:  # 0 or None: no file
                shows[series_id]["missing"].add((season, number))
    titles += shows.values()
    by_id = {(t["media_type"], t["id"]): t for t in titles}
    for movie_id, series_id, relative in db.query(SubtitleFileRow.movie_id, SubtitleFileRow.series_id, SubtitleFileRow.relative_path):
        title = by_id.get(("movie", movie_id)) if movie_id else by_id.get(("tv", series_id)) if series_id else None
        if title is not None:
            title["subtitles"].append(relative)
    depth = {media_type: rootfolders.folder_depth(db, media_type) for media_type in ("movie", "tv")}
    return {"roots": chosen, "titles": titles, "depth": depth}


# -- one folder ------------------------------------------------------------------------------------------------------


def _walk(folder: str) -> list[tuple[str, int, float, int]]:
    """Every file under a folder (path, size, modified, hardlinks), leaving out extras and the folders never looked in."""
    out: list[tuple[str, int, float, int]] = []
    for current, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not _skipped_folder(d) and not _EXTRAS_FOLDER.search(d)]
        for name in files:
            if EXCLUDED_FILES_REGEX.search(name) or name.lower() == "desktop.ini":
                continue
            path = os.path.join(current, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            out.append((path, st.st_size, st.st_mtime, st.st_nlink))
    return out


def _wanted(title: dict[str, Any], path: str, size: int) -> bool:
    """A video that stays though the library doesn't point to it: one a disk scan would import (the movie has no file,
    or it's an episode that has none), or an episode of the series the library doesn't list."""
    if size < MIN_VIDEO or _SAMPLE.search(os.path.basename(path)):
        return False
    if title["media_type"] == "movie":
        return not title["videos"]
    info = tv_parser.parse_path(path)
    if info is None or not info.season_numbers or not info.episode_numbers:
        return False
    episodes = [(info.season_number, e) for e in info.episode_numbers]
    return any(e in title["missing"] for e in episodes) or not any(e in title["episodes"] for e in episodes)


def _video_note(title: dict[str, Any], path: str, size: int) -> str | None:
    if size < MIN_VIDEO or _SAMPLE.search(os.path.basename(path)):
        return "Sample"
    if title["media_type"] == "movie":
        return "Extra copy"
    info = tv_parser.parse_path(path)
    return "Not an episode" if info is None or not info.season_numbers or not info.episode_numbers else "Extra copy"


def title_orphans(title: dict[str, Any]) -> list[dict[str, Any]]:
    """The files in a title's folder that aren't the library's."""
    folder = title["path"]
    if not disk.folder_exists(folder):
        return []
    found = _walk(folder)
    videos = {path_key(os.path.normpath(os.path.join(folder, relative))) for relative in title["videos"]}
    kept = videos | {path_key(os.path.normpath(os.path.join(folder, relative))) for relative in title["subtitles"]}
    # the stems files are named after: the library's videos, and the videos that stay
    stems: dict[str, list[str]] = {}
    for path, size, _, _ in found:
        if path_key(path) in videos or (is_video_file(path) and _wanted(title, path, size)):
            kept.add(path_key(path))
            stems.setdefault(path_key(os.path.dirname(path)), []).append(os.path.splitext(os.path.basename(path))[0].casefold())
    out = []
    for path, size, mtime, links in found:
        name = os.path.basename(path)
        if path_key(path) in kept or EXCLUDED_EXTRA_FILES_REGEX.search(name) or _TITLE_FILES.search(name):
            continue
        if not is_video_file(path) and any(name.casefold().startswith((stem + ".", stem + "-")) for stem in stems.get(path_key(os.path.dirname(path)), [])):
            continue
        kind = _kind(path)
        out.append(
            {
                "path": path,
                "kind": kind,
                "size": size,
                "frees": size if links <= 1 else 0,
                "linked": links > 1,
                "files": 1,
                "modified": _modified(mtime),
                "note": _video_note(title, path, size) if kind == "video" else None,
                "match": None,
                "group": folder,
            }
        )
    return out


def _folder_item(path: str, root: str) -> dict[str, Any]:
    """A folder that isn't any title's, as one orphan."""
    found = _walk(path)
    return {
        "path": path,
        "kind": "folder",
        "size": sum(f[1] for f in found),
        "frees": sum(f[1] for f in found if f[3] <= 1),
        "linked": any(f[3] > 1 for f in found),
        "files": len(found),
        "modified": _modified(max((f[2] for f in found), default=_mtime(path))),
        "note": None,
        "match": None,
        "group": root,
    }


def _mtime(path: str) -> float:
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _loose_files(root: str) -> list[dict[str, Any]]:
    """Files lying in the root folder itself."""
    out = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return []
    for entry in entries:
        if entry.is_file() and not EXCLUDED_FILES_REGEX.search(entry.name) and not entry.name.startswith("."):
            st = os.stat(entry.path)  # scandir's stat has no link count on Windows
            out.append({"path": entry.path, "kind": _kind(entry.path), "size": st.st_size, "frees": st.st_size if st.st_nlink <= 1 else 0, "linked": st.st_nlink > 1, "files": 1, "modified": _modified(st.st_mtime), "note": None, "match": None, "group": root})
    return out


# -- the scan --------------------------------------------------------------------------------------------------------


def _publish() -> None:
    broker.publish("orphans.updated", dict(progress), audience="admin")


def _under(root: str, path: str) -> bool:
    root_key, key = path_key(root), path_key(path)
    return key.startswith(root_key.rstrip("/\\") + ("\\" if "\\" in root_key else "/"))


def scan(folders: list[str] | None = None) -> dict[str, Any]:
    """Look through the root folders (all of them unless some are chosen) for files the library doesn't know."""
    global _last
    progress.update(running=True, checked=0, total=0)
    _publish()
    try:
        with session_scope() as db:
            data = _load(db, folders or [])
        roots, skipped = [], []
        for root, media_type in data["roots"]:
            (skipped if offline.drive_down(root, fresh=True) or not disk.folder_exists(root) else roots).append((root, media_type))
        groups: dict[str, dict[str, Any]] = {}
        jobs: list[tuple[str, Any]] = []
        for root, media_type in roots:
            titles = [t for t in data["titles"] if t["media_type"] == media_type and _under(root, t["path"])]
            groups[root] = {"key": root, "title": None, "root": root}
            for t in titles:
                groups[t["path"]] = {"key": t["path"], "title": {k: t[k] for k in ("media_type", "id", "title", "year", "poster_path")}, "root": root}
                jobs.append(("title", t))
            taken = [t["path"] for t in data["titles"] if t["media_type"] == media_type]
            for unmapped in rootfolders.unmapped_folders(root, taken, data["depth"][media_type]):
                if not _skipped_folder(os.path.basename(unmapped.path.rstrip("\\/"))):
                    jobs.append(("folder", (unmapped.path, root)))
            jobs.append(("loose", root))
        progress["total"] = len(jobs)

        def run(job: tuple[str, Any]) -> list[dict[str, Any]]:
            kind, what = job
            try:
                if kind == "title":
                    return title_orphans(what)
                if kind == "folder":
                    return [_folder_item(*what)]
                return _loose_files(what)
            except OSError as e:
                log.debug("Couldn't list %s: %s", what, e)
                return []

        items: list[dict[str, Any]] = []
        last_publish = time.monotonic()
        with ThreadPoolExecutor(LIST_WORKERS) as pool:
            for found in pool.map(run, jobs):
                items += found
                progress["checked"] += 1
                if time.monotonic() - last_publish > 1:
                    _publish()
                    last_publish = time.monotonic()
        with session_scope() as db:
            items = _name_matches(db, items, dict(roots), data["titles"])
        used = {i["group"] for i in items}
        _last = {
            "scanned_at": datetime.now(UTC).isoformat(),
            "folders": [r for r, _ in roots],
            "skipped": [r for r, _ in skipped],
            "items": sorted(items, key=lambda i: -i["size"]),
            "groups": {k: g for k, g in groups.items() if k in used},
        }
        return _last
    finally:
        progress.update(running=False)
        _publish()


def _name_matches(db: Session, items: list[dict[str, Any]], roots: dict[str, str], titles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Folders and files in a root folder named for a title in the library: their `match` and a note saying so. One
    named for a movie without a file is left out: it's that movie, waiting to be imported."""
    from mastarr.duplicates import match_folders

    loose = [(i["path"], roots[i["group"]]) for i in items if i["group"] in roots and (i["kind"] in ("folder", "video"))]
    by_id = {(t["media_type"], t["id"]): t for t in titles}
    matched = match_folders(db, loose)
    out = []
    for item in items:
        found = matched.get(item["path"])
        title = by_id.get(found) if found else None
        if title is not None:
            if title["media_type"] == "movie" and not title["videos"]:
                continue
            item["match"] = {k: title[k] for k in ("media_type", "id", "title", "year")}
            item["note"] = f"Named for {title['title']} ({title['year']})" if title["year"] else f"Named for {title['title']}"
        out.append(item)
    return out


def last() -> dict[str, Any]:
    items = (_last or {}).get("items", [])
    return {
        "scanned_at": (_last or {}).get("scanned_at"),
        "folders": (_last or {}).get("folders", []),
        "skipped": (_last or {}).get("skipped", []),
        "items": items,
        "groups": list((_last or {}).get("groups", {}).values()),
        "size": sum(i["size"] for i in items),
        "frees": sum(i["frees"] for i in items),
        **progress,
    }


def reset() -> None:
    """Tests."""
    global _last
    _last = None
    progress.update(running=False, checked=0, total=0)


# -- deleting --------------------------------------------------------------------------------------------------------


class OrphanError(ValueError):
    pass


def _library_paths(db: Session) -> tuple[set[str], list[str]]:
    """The library's files and title folders now (it may have changed since the scan)."""
    files = {
        path_key(os.path.normpath(os.path.join(p, r)))
        for p, r in db.query(MovieRow.path, MovieFileRow.relative_path).join(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id)
    }
    files |= {path_key(os.path.normpath(os.path.join(p, r))) for p, r in db.query(SeriesRow.path, EpisodeFileRow.relative_path).join(EpisodeFileRow, EpisodeFileRow.series_id == SeriesRow.id)}
    folders = [p for (p,) in db.query(MovieRow.path)] + [p for (p,) in db.query(SeriesRow.path)]
    return files, folders


def _remove_empty_folders(path: str, stop: str) -> None:
    """The folders a deleted file leaves empty, up to (not including) its title's or root folder."""
    folder = os.path.dirname(path)
    while _under(stop, folder) and disk.folder_exists(folder) and disk.is_folder_empty(folder):
        disk.delete_folder(folder, recursive=True)
        folder = os.path.dirname(folder)


def delete(db: Session, paths: list[str]) -> dict[str, Any]:
    """Send the picked orphans to the Recycle Bin (or delete them when it's off). Only paths the last scan found,
    and only while they still aren't the library's."""
    found = {path_key(i["path"]): i for i in (_last or {}).get("items", [])}
    picked = [found.get(path_key(p)) for p in paths]
    if any(i is None for i in picked):
        raise OrphanError("Scan again: some of those files aren't in the last scan")
    groups = (_last or {}).get("groups", {})
    files, folders = _library_paths(db)
    moved, freed, done, errors = 0, 0, [], []
    for item in picked:
        assert item is not None
        path = item["path"]
        offline.check_writable(path)
        if path_key(path) in files or any(path_key(path) == path_key(f) or _under(path, f) for f in folders):
            errors.append(f"{path}: it's the library's now")
            continue
        group = groups.get(item["group"]) or {}
        title = group.get("title")
        name = (f"{title['title']} ({title['year']})" if title.get("year") else title["title"]) if title else os.path.basename(path.rstrip("\\/"))
        origin = recyclebin.Origin("Orphaned Files", title["media_type"] if title else None, title["id"] if title else None, name)
        try:
            recyclebin.discard(db, [path], origin)
        except OSError as e:
            errors.append(f"{path}: {e}")
            continue
        if title:
            _remove_empty_folders(path, item["group"])
        moved += item["size"]
        freed += item["frees"]
        done.append(path_key(path))
    if _last is not None:
        _last["items"] = [i for i in _last["items"] if path_key(i["path"]) not in set(done)]
        used = {i["group"] for i in _last["items"]}
        _last["groups"] = {k: g for k, g in _last["groups"].items() if k in used}
    _publish()
    return {"moved": moved, "freed": freed, "deleted": len(done), "errors": errors, "recycle_days": recyclebin.days(db)}


async def _command(body: dict[str, Any] | None = None) -> str:
    result = await asyncio.to_thread(scan, (body or {}).get("folders") or None)
    items = result["items"]
    if not items:
        return "No orphaned files found"
    size = sum(i["size"] for i in items)
    return f"{len(items):,} orphaned file{'s' if len(items) != 1 else ''} and folders, {size / 1024**3:.1f} GiB"


def register() -> None:
    commands.register(COMMAND, "Find orphaned files", _command, live="Looking for orphaned files")
