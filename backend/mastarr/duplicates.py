"""File Management > Duplicates (Mastarr's addition): extra copies of titles already in the library. They take space
and Plex shows them as a second version.

A copy is a video file in a movie's folder other than its file, a video in a series folder for an episode that already
has a different file, or a video in a folder of a root folder that isn't in the library but is named for a movie or
series that is. Extras (Plex's extras folders and suffixes), samples, multi-part files and Plex's optimized versions
aren't copies. An episode file nobody has imported, for an episode without a file, isn't a copy either (a disk scan
imports it).

The scan is a background command because it lists every title folder, which takes a while on a NAS. Its result is
kept until the next scan. Resolving a group keeps one file: the library's own, or a copy, which is imported in its
place (the library's file is deleted, as an upgrade would). Every other file in the group is deleted.
"""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import recyclebin
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.db import session_scope
from mastarr.mediafiles import importer
from mastarr.mediafiles.models import ImportMode
from mastarr.mediafiles.service import filter_paths, get_video_files
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    RootFolderRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.movies import rootfolders
from mastarr.movies.library import MovieLibrary
from mastarr.parser.common import IGNORE_CASE, net_regex
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.quality_parser import parse_quality as movie_quality
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.quality_parser import parse_quality as tv_quality
from mastarr.realtime import broker
from mastarr.tv import files as tv_files
from mastarr.tv.library import SeriesLibrary

log = logging.getLogger(__name__)

COMMAND = "find_duplicates"
MIN_SIZE = 50 * 1024**2  # smaller videos are samples or extras
LIST_WORKERS = 8  # folders listed at once (a NAS answers several at a time)
SUBTITLE_EXTENSIONS = {".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".sup"}
_SAMPLE = net_regex(r"(?:\b|_)sample(?:\b|_)", IGNORE_CASE)
_PART = net_regex(r"(?:\b|_)(?:cd|dvd|part|pt|dis[ck])[ ._-]?\d(?:\b|_)", IGNORE_CASE)
_FOLDER_YEAR = net_regex(r"^(?<title>.+?)\s*\((?<year>\d{4})\)")

_last: dict[str, Any] | None = None  # the last scan: {"scanned_at", "groups": [...]}
progress: dict[str, Any] = {"running": False, "checked": 0, "total": 0}


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def _skip(path: str) -> bool:
    name = os.path.basename(path)
    return bool(_SAMPLE.search(name) or _PART.search(name))


def _quality_name(value: dict[str, Any] | None) -> str | None:
    return ((value or {}).get("quality") or {}).get("name")


def _copy_quality(kind: str, path: str) -> str:
    """The quality a copy's name says; when the file name only gives it away by extension, its folder's name (as
    Radarr's AggregateQuality prefers the more certain source)."""
    parse = movie_quality if kind == "movie" else tv_quality
    quality = parse(os.path.basename(path))
    if quality.source_detection_source != 1:  # QualityDetectionSource.Name
        folder = parse(os.path.basename(os.path.dirname(path)))
        if folder.source_detection_source == 1:
            quality = folder
    return quality.quality.name


# -- the scan --------------------------------------------------------------------------------------------------------


def _load(db: Session) -> dict[str, Any]:
    """Everything the scan needs from the database, read at once so no session stays open while folders are listed."""
    movies = []
    for movie_id, path, title, year, poster, file_id, relative, size, quality in (
        db.query(MovieRow.id, MovieRow.path, MovieMetadataRow.title, MovieMetadataRow.year, MovieMetadataRow.poster_path, MovieFileRow.id, MovieFileRow.relative_path, MovieFileRow.size, MovieFileRow.quality)
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .outerjoin(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id)
    ):
        tracked = {"id": file_id, "path": os.path.normpath(os.path.join(path, relative)), "size": size, "quality": _quality_name(quality)} if file_id else None
        movies.append({"id": movie_id, "path": path, "title": title, "year": year, "poster_path": poster, "tracked": tracked})
    series = [
        {"id": i, "path": p, "title": t, "year": y, "poster_path": poster}
        for i, p, t, y, poster in db.query(SeriesRow.id, SeriesRow.path, SeriesMetadataRow.title, SeriesMetadataRow.year, SeriesMetadataRow.poster_path).join(
            SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id
        )
    ]
    series_paths = {s["id"]: s["path"] for s in series}
    episode_files = {
        file_id: {"id": file_id, "series_id": sid, "path": os.path.normpath(os.path.join(series_paths.get(sid, ""), relative)), "size": size, "quality": _quality_name(quality)}
        for file_id, sid, relative, size, quality in db.query(EpisodeFileRow.id, EpisodeFileRow.series_id, EpisodeFileRow.relative_path, EpisodeFileRow.size, EpisodeFileRow.quality)
    }
    episodes: dict[tuple[int, int, int], tuple[int, int]] = {}  # (series, season, episode) -> (episode id, its file id)
    for episode_id, sid, season, number, file_id in db.query(EpisodeRow.id, EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number, EpisodeRow.episode_file_id):
        episodes[(sid, season, number)] = (episode_id, file_id)
    roots = [(p, t) for p, t in db.query(RootFolderRow.path, RootFolderRow.media_type)]
    return {"movies": movies, "series": series, "episode_files": episode_files, "episodes": episodes, "roots": roots}


def match_folders(db: Session, folders: list[tuple[str, str]]) -> dict[str, tuple[str, int]]:
    """Folders that aren't in the library but are named for a title that is: path -> (movie|tv, title id)."""
    out: dict[str, tuple[str, int]] = {}
    movie_library = MovieLibrary(db).preload() if any(t == "movie" for _, t in folders) else None
    series_library = SeriesLibrary(db) if any(t == "tv" for _, t in folders) else None
    for path, media_type in folders:
        name = os.path.basename(path.rstrip("\\/"))
        if media_type == "movie" and movie_library is not None:
            parsed = movie_parser.parse_movie_title(name, is_dir=True)
            if parsed is None or not parsed.movie_titles:
                continue
            candidates, other_titles = movie_library.find_by_title_candidates(parsed.movie_titles)
            movie = movie_library.find_by_title(parsed.movie_titles, parsed.year or None, other_titles, candidates)
            if movie is not None:
                out[path] = ("movie", movie.id)
        elif media_type == "tv" and series_library is not None:
            match = _FOLDER_YEAR.match(name)
            title, year = (match.group("title"), int(match.group("year"))) if match else (name, None)
            found = series_library.find_by_title(title, year)
            if found is not None:
                out[path] = ("tv", found.id)
    return out


def _list(path: str) -> list[str]:
    try:
        return filter_paths(path, get_video_files(path)) if disk.folder_exists(path) else []
    except OSError as e:
        log.debug("Couldn't list %s: %s", path, e)
        return []


def _publish() -> None:
    broker.publish("duplicates.updated", dict(progress), audience="admin")


def scan() -> dict[str, Any]:
    """Look through every title folder (and the root folders' other folders) for extra copies."""
    global _last
    progress.update(running=True, checked=0, total=0)
    _publish()
    try:
        with session_scope() as db:
            data = _load(db)
        taken = {"movie": [m["path"] for m in data["movies"]], "tv": [s["path"] for s in data["series"]]}
        others = [(u.path, media_type) for root, media_type in data["roots"] for u in rootfolders.unmapped_folders(root, taken.get(media_type, []))]
        with session_scope() as db:
            matched = match_folders(db, others)

        jobs = [("movie", m["id"], m["path"]) for m in data["movies"]] + [("tv", s["id"], s["path"]) for s in data["series"]]
        jobs += [(media_type, title_id, path) for path, (media_type, title_id) in matched.items()]
        progress["total"] = len(jobs)
        listed: dict[str, list[str]] = {}
        last_publish = time.monotonic()
        with ThreadPoolExecutor(LIST_WORKERS) as pool:
            for path, videos in zip([j[2] for j in jobs], pool.map(_list, [j[2] for j in jobs]), strict=True):
                listed[path] = videos
                progress["checked"] += 1
                if time.monotonic() - last_publish > 1:
                    _publish()
                    last_publish = time.monotonic()
        groups = _groups(data, jobs, listed, set(matched))
        _last = {"scanned_at": datetime.now(UTC).isoformat(), "groups": groups}
        return _last
    finally:
        progress.update(running=False)
        _publish()


def _groups(data: dict[str, Any], jobs: list[tuple[str, int, str]], listed: dict[str, list[str]], other_folders: set[str]) -> list[dict[str, Any]]:
    movies = {m["id"]: m for m in data["movies"]}
    series = {s["id"]: s for s in data["series"]}
    tracked_paths = {_norm(m["tracked"]["path"]) for m in data["movies"] if m["tracked"]} | {_norm(f["path"]) for f in data["episode_files"].values()}
    copies: dict[tuple[str, int], list[tuple[str, str | None]]] = {}  # group -> [(path, other folder or None)]
    episodes_of: dict[int, list[int]] = {}  # tracked episode file -> its episode ids
    for episode_id, file_id in data["episodes"].values():
        if file_id:
            episodes_of.setdefault(file_id, []).append(episode_id)
    for media_type, title_id, folder in jobs:
        other = folder if folder in other_folders else None
        for path in listed.get(folder, []):
            if _norm(path) in tracked_paths or _skip(path):
                continue
            if media_type == "movie":
                copies.setdefault(("movie", title_id), []).append((path, other))
                continue
            info = tv_parser.parse_path(path)
            if info is None or info.full_season or not info.episode_numbers or not info.season_numbers:
                continue
            file_ids = sorted({fid for e in info.episode_numbers if (fid := data["episodes"].get((title_id, info.season_number, e), (0, 0))[1])})
            if file_ids:  # an episode that has a file: this is another copy of it
                copies.setdefault(("tv-file", file_ids[0]), []).append((path, other))

    groups = []
    for (kind, ident), found in copies.items():
        files = []
        for path, other in found:
            size = disk.file_size_if_exists(path)
            if size is None or size < MIN_SIZE:
                continue
            files.append({"path": path, "size": size, "quality": _copy_quality(kind, path), "tracked": False, "other_folder": other})
        if not files:
            continue
        if kind == "movie":
            movie = movies[ident]
            if movie["tracked"] is None and len(files) < 2:
                continue  # one unimported file of a movie without one: not a copy
            tracked = [movie["tracked"]] if movie["tracked"] else []
            head = {"key": f"movie:{ident}", "media_type": "movie", "id": ident, "title": movie["title"], "year": movie["year"], "poster_path": movie["poster_path"], "label": None, "episode_ids": []}
        else:
            episode_file = data["episode_files"][ident]
            show = series[episode_file["series_id"]]
            tracked = [episode_file]
            info = tv_parser.parse_path(episode_file["path"])
            label = f"S{info.season_number:02d}" + "".join(f"E{e:02d}" for e in info.episode_numbers) if info and info.season_numbers and info.episode_numbers else None
            head = {"key": f"tv-file:{ident}", "media_type": "tv", "id": show["id"], "title": show["title"], "year": show["year"], "poster_path": show["poster_path"], "label": label, "episode_ids": episodes_of.get(ident, [])}
        listed_files = [{"path": t["path"], "size": t["size"] or 0, "quality": t["quality"], "tracked": True, "other_folder": None} for t in tracked] + files
        keep = listed_files[0]["path"] if tracked else max(files, key=lambda f: f["size"])["path"]
        groups.append({**head, "files": listed_files, "keep": keep, "wasted": sum(f["size"] for f in listed_files if f["path"] != keep)})
    groups.sort(key=lambda g: -g["wasted"])
    return groups


def last() -> dict[str, Any]:
    groups = (_last or {}).get("groups", [])
    return {
        "scanned_at": (_last or {}).get("scanned_at"),
        "groups": groups,
        "wasted": sum(g["wasted"] for g in groups),
        **progress,
    }


def reset() -> None:
    """Tests."""
    global _last
    _last = None
    progress.update(running=False, checked=0, total=0)


# -- resolving -------------------------------------------------------------------------------------------------------


class DuplicateError(ValueError):
    pass


def _delete_untracked(db: Session, path: str, origin: recyclebin.Origin) -> None:
    """A copy and the subtitles named after it, to the Recycle Bin."""
    folder, stem = os.path.dirname(path), os.path.splitext(os.path.basename(path))[0]
    try:
        siblings = os.listdir(folder)
    except OSError:
        siblings = []
    subtitles = [os.path.join(folder, n) for n in siblings if n.startswith(stem + ".") and os.path.splitext(n)[1].lower() in SUBTITLE_EXTENSIONS]
    recyclebin.discard(db, [path, *subtitles], origin)


def resolve(db: Session, choices: list[tuple[str, str]]) -> dict[str, Any]:
    """Keep one file in each group (key, path to keep) and delete the rest. Returns bytes freed and any errors."""
    from mastarr import library_hooks
    from mastarr.mediafiles import manual
    from mastarr.tv import manual as tv_manual

    by_key = {g["key"]: g for g in (_last or {}).get("groups", [])}
    freed, done, errors = 0, [], []
    rescan: list[tuple[str, int]] = []
    for key, keep in choices:
        group = by_key.get(key)
        if group is None:
            raise DuplicateError("Scan again: that group isn't in the last scan")
        kept = next((f for f in group["files"] if f["path"] == keep), None)
        if kept is None:
            raise DuplicateError(f"{keep} isn't one of the files found for {group['title']}")
        name = f"{group['title']} · {group['label']}" if group.get("label") else (f"{group['title']} ({group['year']})" if group.get("year") else group["title"])
        origin = recyclebin.Origin("Duplicates", group["media_type"], group["id"], name)
        if not kept["tracked"]:  # the copy becomes the library's file: the library's own goes to the bin first
            entries = [e for f in group["files"] if f["tracked"] and (e := _delete_tracked(db, group, f["path"], origin)) is not None]
            if group["media_type"] == "movie":
                result = manual.import_files(db, [{"path": keep, "movie_id": group["id"]}], ImportMode.MOVE)
            else:
                result = tv_manual.import_files(db, [{"path": keep, "series_id": group["id"], "episode_ids": group["episode_ids"]}], ImportMode.MOVE)
            if not result or not result[0]["imported"]:
                for entry in entries:  # put the library's file back; the rescan makes it the library's again
                    recyclebin.restore(db, entry.id)
                rescan.append((group["media_type"], group["id"]))
                errors.append(f"{group['title']}: {'; '.join(result[0]['errors']) if result else 'not imported'}")
                continue
            db.flush()
        for file in group["files"]:
            if file["path"] == keep:
                continue
            if file["tracked"] and not kept["tracked"]:
                freed += file["size"]  # recycled before the import
                continue
            if file["tracked"]:
                _delete_tracked(db, group, file["path"], origin)
            else:
                _delete_untracked(db, file["path"], origin)
            freed += file["size"]
        for folder in {f["other_folder"] for f in group["files"] if f["other_folder"]}:  # a leftover folder, now empty
            if disk.folder_exists(folder) and disk.is_folder_empty(folder):
                disk.delete_folder(folder, recursive=True)  # only empty sub folders are left
        path = _title_path(db, group)
        if path:
            library_hooks.deleted(db, group["media_type"], group["id"], path)
        broker.publish("movie.updated" if group["media_type"] == "movie" else "series.updated", {"id": group["id"]}, audience="admin")
        done.append(key)
    if _last is not None:
        _last["groups"] = [g for g in _last["groups"] if g["key"] not in done]
    broker.publish("duplicates.updated", dict(progress), audience="admin")
    return {"freed": freed, "resolved": len(done), "errors": errors, "rescan": rescan, "recycle_days": recyclebin.days(db)}


def _delete_tracked(db: Session, group: dict[str, Any], path: str, origin: recyclebin.Origin) -> Any:
    """The library's file (and its subtitles) to the Recycle Bin; returns the bin entry."""
    if group["media_type"] == "movie":
        movie = MovieLibrary(db).get(group["id"])
        row = db.get(MovieRow, group["id"])
        file_row = db.get(MovieFileRow, row.movie_file_id) if row is not None and row.movie_file_id else None
        if movie is not None and file_row is not None and _norm(os.path.join(movie.path, file_row.relative_path)) == _norm(path):
            return importer.delete_movie_file(db, movie, file_row, "manual", recycle=origin)
        return None
    series_row = db.get(SeriesRow, group["id"])
    if series_row is None:
        return None
    for file_row in db.query(EpisodeFileRow).filter_by(series_id=group["id"]).all():
        if _norm(os.path.join(series_row.path, file_row.relative_path)) == _norm(path):
            return tv_files.delete_episode_file(db, file_row, "manual", recycle=origin)
    return None


def _title_path(db: Session, group: dict[str, Any]) -> str | None:
    row = db.get(MovieRow if group["media_type"] == "movie" else SeriesRow, group["id"])
    return row.path if row is not None else None


async def _command(_body: dict[str, Any] | None = None) -> str:
    import asyncio

    result = await asyncio.to_thread(scan)
    groups = result["groups"]
    if not groups:
        return "No duplicates found"
    wasted = sum(g["wasted"] for g in groups)
    return f"{len(groups)} title{'s' if len(groups) != 1 else ''} with extra copies, {wasted / 1024**3:.1f} GiB"


def register() -> None:
    commands.register(COMMAND, "Find duplicate files", _command, live="Looking for duplicate files")
