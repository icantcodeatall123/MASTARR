"""Library Import from any folder (Mastarr's): scan a folder, say which movie or series each of its folders and loose
files is, then, once the user has checked the matches, add the titles that aren't in the library yet and move (or
copy) their files in, renamed, as a finished download is imported.

The scan is Radarr's/Sonarr's Library Import turned on a folder outside the root folders, with the title parsed from
release names. The import is their DownloadedMoviesScan / DownloadedEpisodesScan for a path with the title chosen
(`process_path(..., movie=)`, `tv.files.process_path(..., series=)`): the import decisions, the renaming, and in move
mode the clean-up of a folder left with only samples.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr import live
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.core.paths import path_equals
from mastarr.indexers.base import db_call
from mastarr.mediafiles.models import ImportMode, ImportResultType
from mastarr.mediafiles.service import filter_paths, get_video_files
from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.tv import parser as tv_parser

log = logging.getLogger(__name__)

COMMAND = "folder_import"
MAX_ITEMS = 1000

# a season's folder inside a series folder: its series comes from the files' names instead
_SEASON_FOLDER = regex.compile(r"^(?:season|series|saison|staffel|s)[\s._-]*\d+$|^specials?$", regex.IGNORECASE)
_SEPARATORS = regex.compile(r"[._]+")
_KEY = regex.compile(r"[^\p{L}\p{N}]+")


def _clean(name: str) -> str:
    return _SEPARATORS.sub(" ", name).strip()


def movie_term(name: str) -> str | None:
    """What to look the movie up by: "Title (Year)" from a folder or release name."""
    info = movie_parser.parse_movie_title(name)
    if info is None or not info.primary_movie_title:
        return None
    return f"{info.primary_movie_title} ({info.year})" if info.year else info.primary_movie_title


def series_term(name: str) -> str | None:
    """What to look the series up by: its title from a release name (with its year, when the name has one), or a
    "Title (Year)" folder name as it is. None for a season's folder."""
    if _SEASON_FOLDER.match(name.strip()):
        return None
    parsed = tv_parser.parse_title(name)
    if parsed is not None and parsed.series_title:
        info = parsed.series_title_info
        title = info.title_without_year if info is not None and info.title_without_year else parsed.series_title
        return f"{title} ({info.year})" if info is not None and info.year else title
    return None


# what marks a name as a series' (stricter than the parser, which reads a movie's "2001" as an episode): S01E02,
# S01, 1x02, Season 2, a whole series, a daily show's date
_EPISODE_MARK = regex.compile(
    r"(?:^|[\s._\-\[(])(?:s\d{1,4}(?:[\s._-]?e\d{1,4})?|\d{1,2}x\d{2,4}|season[\s._-]*\d+|complete[\s._-]*series|(?:19|20)\d{2}[.\-]\d{2}[.\-]\d{2})(?:$|[\s._\-\])])",
    regex.IGNORECASE,
)


def _episodes(name: str) -> bool:
    """Whether a name is an episode's or a season's."""
    return _EPISODE_MARK.search(name) is not None


def _belongs(media_type: str, name: str, videos: list[str]) -> bool:
    """Whether a folder or file goes on this tab: a series' episodes stay off the movies' list, and a movie (a year
    in its name and no episodes in it) off the series'."""
    stems = [name] + [os.path.splitext(os.path.basename(v))[0] for v in videos[:3]]
    episodes = any(_episodes(n) for n in stems)
    if media_type == "movie":
        return not episodes or movie_term(name) is not None and not _episodes(name)
    return episodes or not any(movie_term(n) for n in stems)


def _library_paths(db: Session, media_type: str) -> list[str]:
    row = MovieRow if media_type == "movie" else SeriesRow
    return [p for (p,) in db.query(row.path)]


def scan(db: Session, folder: str, media_type: str) -> list[dict[str, Any]]:
    """The folder's subfolders and loose video files, each with what to look its title up by. Series gather what
    belongs to one show (its season folders, loose episodes) into one item; library folders are left out, and so
    are the other kind's (episodes on the movies' tab, movies on the series')."""
    if not disk.folder_exists(folder):
        raise FileNotFoundError(folder)
    mapped = _library_paths(db, media_type)
    units: list[tuple[str, str, list[str]]] = []  # path, name, video files
    for sub in filter_paths(folder, disk.get_directories(folder)):
        if any(path_equals(sub, p) for p in mapped):
            continue
        videos = filter_paths(sub, get_video_files(sub))
        if videos:
            units.append((sub, os.path.basename(sub.rstrip("\\/")), videos))
    for file in filter_paths(folder, get_video_files(folder, False)):
        units.append((file, os.path.splitext(os.path.basename(file))[0], [file]))
    units = units[:MAX_ITEMS]

    term_for = movie_term if media_type == "movie" else series_term
    items: dict[str, dict[str, Any]] = {}
    for path, name, videos in units:
        if not _belongs(media_type, name, videos):
            continue
        biggest = max(videos, key=disk.get_file_size)
        term = term_for(name) or term_for(os.path.splitext(os.path.basename(biggest))[0]) or _clean(name)
        size = sum(disk.get_file_size(v) for v in videos)
        # a movie per folder or file (Radarr's rule); a series gathers everything with its name
        key = path if media_type == "movie" else _KEY.sub("", term.casefold())
        item = items.get(key)
        if item is None:
            items[key] = {"key": key, "name": name if media_type == "movie" else term, "term": term, "paths": [path], "files": len(videos), "size": size}
        else:
            item["paths"].append(path)
            item["files"] += len(videos)
            item["size"] += size
    return sorted(items.values(), key=lambda i: i["name"].casefold())


# -- the import ---------------------------------------------------------------------------------------------------


def _title_id(db: Session, media_type: str, tmdb_id: int) -> int | None:
    if media_type == "movie":
        row = db.query(MovieRow.id).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id == tmdb_id).first()
    else:
        row = db.query(SeriesRow.id).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesMetadataRow.tmdb_id == tmdb_id).first()
    return row[0] if row else None


async def _ensure_title(media_type: str, tmdb_id: int, add: dict[str, Any]) -> tuple[int, bool]:
    """The library's movie or series for `tmdb_id`, added with the page's options (its folder named in the chosen
    root folder) when it isn't there yet. Returns its id and whether it was added."""
    from mastarr.metadata import lookup
    from mastarr.metadata import service as metadata_service

    found = await db_call(lambda db: _title_id(db, media_type, tmdb_id))
    if found is not None:
        return found, False
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    await lookup.fetch(tmdb, media_type, tmdb_id, country, full=True)

    def add_row(db: Session) -> int:
        if media_type == "movie":
            from mastarr.movies import service as movies

            return movies.add_movie(db, tmdb_id=tmdb_id, **add).id
        from mastarr.tv import service as tv

        return tv.add_series(db, tmdb_id=tmdb_id, **add).id

    return await db_call(add_row), True


def _import(db: Session, media_type: str, title_id: int, paths: list[str], mode: ImportMode) -> list[Any]:
    results: list[Any] = []
    if media_type == "movie":
        from mastarr.mediafiles.service import process_path
        from mastarr.movies.library import MovieLibrary

        movie = MovieLibrary(db).get(title_id)
        for path in paths:
            results += process_path(db, path, mode, movie=movie)
    else:
        from mastarr.tv import files
        from mastarr.tv.library import SeriesLibrary

        series = SeriesLibrary(db).get(title_id)
        for path in paths:
            results += files.process_path(db, path, mode, series=series)
    return results


def _errors(error: Any) -> str:
    if isinstance(error, list):
        return ", ".join(str(e.get("message", e)) if isinstance(e, dict) else str(e) for e in error)
    return str(error)


async def run(body: dict[str, Any]) -> str:
    """The `folder_import` command: each picked item's title (added when it's new), then its files moved or copied
    in. The library's pages follow over SSE (movie.updated / series.updated); the outcome is the command's message."""
    from mastarr.movies.service import MovieValidationError
    from mastarr.realtime import broker
    from mastarr.tv.service import SeriesValidationError

    media_type: str = body["media_type"]
    mode = ImportMode(body.get("mode") or "move")
    add: dict[str, Any] = body.get("add") or {}
    items: list[dict[str, Any]] = body.get("items") or []
    imported = 0
    problems: list[str] = []
    added: list[int] = []
    for at, item in enumerate(items, start=1):
        name = item.get("name") or os.path.basename(item["paths"][0])
        if len(items) > 1:
            live.progress(at, len(items))
        with live.doing(f"Importing {name}", headline=len(items) == 1):
            try:
                title_id, new = await _ensure_title(media_type, int(item["tmdb_id"]), add)
            except (MovieValidationError, SeriesValidationError) as e:
                problems.append(f"{name}: {_errors(e.errors)}")
                continue
            except Exception as e:  # noqa: BLE001
                log.warning("Couldn't add %s for a folder import", name, exc_info=True)
                problems.append(f"{name}: {e}")
                continue
            if new:
                added.append(title_id)
            if media_type == "tv" and new:
                from mastarr.tv import tasks as tv_tasks

                live.step("Getting its episodes")
                await tv_tasks.refresh_series({"series_ids": [title_id]})
            live.step("Moving its files in" if mode == ImportMode.MOVE else "Copying its files in")
            try:
                results = await db_call(lambda db, i=title_id, p=list(item["paths"]): _import(db, media_type, i, p, mode))
            except Exception as e:  # noqa: BLE001
                log.exception("Folder import of %s failed", name)
                problems.append(f"{name}: {e}")
                continue
            done = sum(1 for r in results if r.result == ImportResultType.Imported)
            imported += done
            if done == 0:
                reasons = sorted({m for r in results for m in (r.errors or [])})
                problems.append(f"{name}: {', '.join(reasons) or 'no video files to import'}")
            broker.publish("movie.updated" if media_type == "movie" else "series.updated", {"id": title_id}, audience="admin")
    if added and media_type == "movie":
        commands.push("refresh_movie", {"movie_ids": added}, trigger="system")
    noun = "file" if imported == 1 else "files"
    summary = f"{imported} {noun} imported" + (f", {len(added)} added to the library" if added else "")
    if problems:
        summary += ". Not imported: " + "; ".join(problems)
    return summary


def register() -> None:
    commands.register(COMMAND, "Import from a folder", run, live="Importing from a folder")
