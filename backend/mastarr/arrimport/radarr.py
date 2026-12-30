"""Radarr import (spec addendum): preview what would come over, then bring it in as the `arr_import` command.

Reads Radarr.Api.V3 resources: /movie (with its MovieFileResource), /qualityprofile, /customformat, /tag, /rootfolder,
/config/naming, /config/mediamanagement, /history and /blocklist.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.arrimport import common
from mastarr.arrimport.common import ImportSession, PathMapping, map_path, quality_dict, snake
from mastarr.core import disk
from mastarr.db import utcnow
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.models import BlocklistRow, HistoryEventType, HistoryRow, MovieFileRow, MovieMetadataRow, MovieRow
from mastarr.movies import service as movies
from mastarr.realtime import broker
from mastarr.settings.sections import MediaManagementSettings, NamingSettings

log = logging.getLogger(__name__)

# MovieHistoryEventType -> Mastarr's history event types
EVENTS = {
    "grabbed": HistoryEventType.GRABBED,
    "downloadFolderImported": HistoryEventType.IMPORTED,
    "downloadFailed": HistoryEventType.FAILED,
    "movieFileDeleted": HistoryEventType.DELETED,
    "movieFolderImported": HistoryEventType.FOLDER_IMPORTED,
    "movieFileRenamed": HistoryEventType.RENAMED,
    "downloadIgnored": HistoryEventType.IGNORED,
}
AVAILABILITY = {"tba": "tba", "announced": "announced", "inCinemas": "inCinemas", "released": "released", "preDB": "released"}
NAMING_FIELDS = {
    "renameMovies": "rename_movies",
    "replaceIllegalCharacters": "replace_illegal_characters",
    "colonReplacementFormat": "colon_replacement_format",
    "standardMovieFormat": "standard_movie_format",
    "movieFolderFormat": "movie_folder_format",
}
MEDIA_FIELDS = {
    "autoUnmonitorPreviouslyDownloadedMovies": "auto_unmonitor_previously_downloaded_movies",
    "downloadPropersAndRepacks": "download_propers_and_repacks",
    "createEmptyMovieFolders": "create_empty_movie_folders",
    "deleteEmptyFolders": "delete_empty_folders",
    "skipFreeSpaceCheckWhenImporting": "skip_free_space_check_when_importing",
    "minimumFreeSpaceWhenImporting": "minimum_free_space_when_importing",
    "copyUsingHardlinks": "copy_using_hardlinks",
    "importExtraFiles": "import_extra_files",
    "extraFileExtensions": "extra_file_extensions",
}


async def fetch(client: common.ArrClient) -> dict[str, Any]:
    await client.status("radarr")
    names = ("movies", "profiles", "formats", "tags", "roots", "naming", "media", "definitions")
    paths = ("/movie", "/qualityprofile", "/customformat", "/tag", "/rootfolder", "/config/naming", "/config/mediamanagement", "/qualitydefinition")
    return dict(zip(names, await asyncio.gather(*(client.get(p) for p in paths)), strict=True))


def _file_path(movie: dict[str, Any], mappings: list[PathMapping]) -> str | None:
    file = movie.get("movieFile")
    if not file:
        return None
    folder = map_path(movie.get("path"), mappings)
    return os.path.join(folder, file["relativePath"]) if folder and file.get("relativePath") else map_path(file.get("path"), mappings)


def movie_status(db_tmdb_ids: set[int], movie: dict[str, Any], mappings: list[PathMapping]) -> str:
    """exists (already in Mastarr) | unreachable (its root folder isn't visible) | file_missing | ready."""
    if int(movie.get("tmdbId") or 0) in db_tmdb_ids:
        return "exists"
    root = map_path(movie.get("rootFolderPath") or os.path.dirname(str(movie.get("path") or "").rstrip("/\\")), mappings)
    if not root or not disk.folder_exists(root):
        return "unreachable"
    file_path = _file_path(movie, mappings)
    if movie.get("hasFile") and (not file_path or not disk.file_exists(file_path)):
        return "file_missing"
    return "ready"


def preview(db: Session, data: dict[str, Any], mappings: list[PathMapping]) -> dict[str, Any]:
    _, tags = common.import_tags(db, data["tags"], dry_run=True)
    _, formats = common.import_formats(db, "movie", data["formats"], dry_run=True)
    _, profiles = common.import_profiles(db, "movie", data["profiles"], {}, dry_run=True)
    app_roots = [r["path"] for r in data["roots"]]
    roots = common.import_root_folders(db, "movie", app_roots, mappings, dry_run=True)
    have = {tmdb for (tmdb,) in db.query(MovieMetadataRow.tmdb_id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)}
    items = []
    for m in data["movies"]:
        file = m.get("movieFile") or {}
        items.append(
            {
                "tmdb_id": m.get("tmdbId"),
                "title": m.get("title"),
                "year": m.get("year"),
                "path": m.get("path"),
                "target": map_path(m.get("path"), mappings),
                "has_file": bool(m.get("hasFile")),
                "quality": ((file.get("quality") or {}).get("quality") or {}).get("name"),
                "status": movie_status(have, m, mappings),
            }
        )
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "app": "radarr",
        "tags": tags,
        "formats": formats,
        "profiles": profiles,
        "root_folders": roots,
        "suggested_mappings": common.suggest_mappings(app_roots, db, "movie"),
        "items": items,
        "counts": counts,
    }


# -- the import ------------------------------------------------------------------------------------------------------


def _progress(token: str, stage: str, done: int, total: int) -> None:
    broker.publish("arrimport.progress", {"token": token, "stage": stage, "done": done, "total": total}, audience="admin")


def _apply_settings(db: Session, data: dict[str, Any]) -> None:
    for section, fields, source in ((NamingSettings, NAMING_FIELDS, data["naming"]), (MediaManagementSettings, MEDIA_FIELDS, data["media"])):
        current = settings.get(db, section).model_dump()
        values = {ours: source[theirs] for theirs, ours in fields.items() if source.get(theirs) is not None}
        try:
            settings.save(db, section.model_validate({**current, **values}))
        except ValueError as e:
            log.warning("Couldn't take Radarr's %s settings: %s", section.__name__, e)


def _add_movie(db: Session, m: dict[str, Any], profile_ids: dict[int, int], tag_ids: dict[int, int], mappings: list[PathMapping]) -> int:
    row = movies.add_movie(
        db,
        tmdb_id=int(m["tmdbId"]),
        quality_profile_id=profile_ids.get(int(m.get("qualityProfileId") or 0)) or 0,
        root_folder_path=map_path(m.get("rootFolderPath"), mappings),
        path=map_path(m.get("path"), mappings),
        monitored=bool(m.get("monitored")),
        minimum_availability=AVAILABILITY.get(str(m.get("minimumAvailability")), "released"),
        tags=[tag_ids[t] for t in m.get("tags") or [] if t in tag_ids],
    )
    row.add_options = None  # no search on add: the movie comes with its file
    if m.get("added"):
        row.added = datetime.fromisoformat(str(m["added"]).replace("Z", "+00:00"))
    file = m.get("movieFile")
    path = _file_path(m, mappings)
    if file and path and disk.file_exists(path):
        file_row = MovieFileRow(
            movie_id=row.id,
            relative_path=file["relativePath"],
            size=disk.get_file_size(path),
            date_added=datetime.fromisoformat(str(file.get("dateAdded") or utcnow().isoformat()).replace("Z", "+00:00")),
            original_file_path=file.get("originalFilePath"),
            scene_name=file.get("sceneName"),
            release_group=file.get("releaseGroup"),
            quality=quality_dict(file.get("quality")),
            indexer_flags=int(file.get("indexerFlags") or 0),
            edition=file.get("edition"),
            languages=[int(lang["id"]) for lang in file.get("languages") or [] if "id" in lang],
            media_info=file.get("mediaInfo"),
        )
        db.add(file_row)
        db.flush()
        row.movie_file_id = file_row.id
    return row.id


def _history_rows(records: list[dict[str, Any]], movie_ids: dict[int, int], seen: set[tuple[str, str, int | None]]) -> list[HistoryRow]:
    rows = []
    for r in records:
        event = EVENTS.get(str(r.get("eventType")))
        movie_id = movie_ids.get(int(r.get("movieId") or 0))
        if event is None or movie_id is None:
            continue
        date = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
        key = (date.isoformat(), str(r.get("sourceTitle")), movie_id)
        if key in seen:
            continue
        seen.add(key)
        data = {snake(k): v for k, v in (r.get("data") or {}).items()}
        data["imported_from"] = "radarr"
        rows.append(
            HistoryRow(
                date=date,
                event_type=event,
                media_type="movie",
                source_title=str(r.get("sourceTitle") or ""),
                quality=quality_dict(r.get("quality")),
                download_id=(r.get("downloadId") or None),
                movie_id=movie_id,
                data=data,
            )
        )
    return rows


def _blocklist_rows(records: list[dict[str, Any]], movie_ids: dict[int, int], seen: set[tuple[str, str, int | None]]) -> list[BlocklistRow]:
    rows = []
    for r in records:
        movie_id = movie_ids.get(int(r.get("movieId") or 0))
        if movie_id is None:
            continue
        date = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
        key = (date.isoformat(), str(r.get("sourceTitle")), movie_id)
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            BlocklistRow(
                media_type="movie",
                movie_id=movie_id,
                source_title=str(r.get("sourceTitle") or ""),
                quality=quality_dict(r.get("quality")),
                date=date,
                protocol=str(r.get("protocol") or "torrent"),
                indexer=r.get("indexer"),
                message=r.get("message"),
                languages=[int(lang["id"]) for lang in r.get("languages") or [] if "id" in lang],
            )
        )
    return rows


async def run(token: str, session: ImportSession) -> str:
    client, mappings, options = session.client, session.mappings, session.options
    data = await fetch(client)
    _progress(token, "settings", 0, 1)

    def prepare(db: Session) -> tuple[dict[int, int], dict[int, int], set[int]]:
        tag_ids, _ = common.import_tags(db, data["tags"])
        format_ids, _ = common.import_formats(db, "movie", data["formats"])
        profile_ids, _ = common.import_profiles(db, "movie", data["profiles"], format_ids)
        common.import_root_folders(db, "movie", [r["path"] for r in data["roots"]], mappings)
        if options.get("settings", True):
            _apply_settings(db, data)
            common.import_quality_definitions(db, "movie", data["definitions"])
        have = {tmdb for (tmdb,) in db.query(MovieMetadataRow.tmdb_id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)}
        return tag_ids, profile_ids, have

    tag_ids, profile_ids, have = await db_call(prepare)
    todo = [m for m in data["movies"] if movie_status(have, m, mappings) in ("ready", "file_missing")]
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    added: list[int] = []
    failed: list[str] = []
    semaphore = asyncio.Semaphore(4)

    async def one(m: dict[str, Any]) -> None:
        async with semaphore:
            try:
                await lookup.fetch(tmdb, "movie", int(m["tmdbId"]), country, full=True)
                added.append(await db_call(lambda db: _add_movie(db, m, profile_ids, tag_ids, mappings)))
            except movies.MovieValidationError as e:
                failed.append(f"{m.get('title')}: {'; '.join(err['message'] for err in e.errors)}")
            except Exception as e:  # noqa: BLE001 - one movie must not stop the import
                log.warning("Couldn't import %s from Radarr", m.get("title"), exc_info=True)
                failed.append(f"{m.get('title')}: {e}")
            _progress(token, "movies", len(added) + len(failed), len(todo))

    await asyncio.gather(*(one(m) for m in todo))

    # Radarr movie id -> Mastarr movie id, for every Radarr movie that's in the library now
    def id_map(db: Session) -> dict[int, int]:
        by_tmdb = dict(db.query(MovieMetadataRow.tmdb_id, MovieRow.id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id))
        return {int(m["id"]): by_tmdb[int(m["tmdbId"])] for m in data["movies"] if int(m.get("tmdbId") or 0) in by_tmdb}

    movie_ids = await db_call(id_map)
    history_count = blocklist_count = 0
    if options.get("history", True):
        _progress(token, "history", 0, 1)
        records = await client.paged("/history")

        def store_history(db: Session) -> int:
            seen = {(d.isoformat(), t, m) for d, t, m in db.query(HistoryRow.date, HistoryRow.source_title, HistoryRow.movie_id).filter(HistoryRow.movie_id.is_not(None))}
            rows = _history_rows(records, movie_ids, seen)
            db.add_all(rows)
            return len(rows)

        history_count = await db_call(store_history)
    if options.get("blocklist", True):
        records = await client.paged("/blocklist")

        def store_blocklist(db: Session) -> int:
            seen = {(d.isoformat(), t, m) for d, t, m in db.query(BlocklistRow.date, BlocklistRow.source_title, BlocklistRow.movie_id)}
            rows = _blocklist_rows(records, movie_ids, seen)
            db.add_all(rows)
            return len(rows)

        blocklist_count = await db_call(store_blocklist)

    # Movies whose file wasn't where Radarr said get a disk scan, which picks up whatever is in their folder.
    def without_file(db: Session) -> list[int]:
        return [i for (i,) in db.query(MovieRow.id).filter(MovieRow.id.in_(added), MovieRow.movie_file_id == 0)]

    rescan = await db_call(without_file)
    if rescan:
        from mastarr.commands import commands

        commands.push("rescan_movie", {"movie_ids": rescan}, trigger="system")
    broker.publish("movie.updated", {"id": 0}, audience="admin")
    _progress(token, "done", 1, 1)
    summary = f"{len(added)} movies imported, {len(failed)} failed, {history_count} history events, {blocklist_count} blocklisted releases"
    if failed:
        summary += ". Failed: " + "; ".join(failed[:20]) + ("…" if len(failed) > 20 else "")
    log.info("Radarr import: %s", summary)
    return summary
