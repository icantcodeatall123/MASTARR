"""Sonarr import (spec addendum): preview what would come over, then bring it in as the `arr_import` command.

Reads Sonarr.Api.V3 resources: /series, /episode, /episodefile, /qualityprofile, /customformat, /tag, /rootfolder,
/config/naming, /config/mediamanagement, /history and /blocklist. Episodes are Mastarr's own (from TMDB); Sonarr's
monitoring, files and history attach to them by season and episode number. Series without a TMDB id in Sonarr are
found by their TVDB id (TMDB /find).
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
from mastarr.metadata import service as metadata_service
from mastarr.models import BlocklistRow, EpisodeFileRow, EpisodeRow, HistoryEventType, HistoryRow, SeriesMetadataRow, SeriesRow
from mastarr.realtime import broker
from mastarr.settings.sections import MediaManagementSettings, TvNamingSettings
from mastarr.tv import service as tv_service
from mastarr.tv.tasks import refresh_series_info

log = logging.getLogger(__name__)

EVENTS = {
    "grabbed": HistoryEventType.GRABBED,
    "downloadFolderImported": HistoryEventType.IMPORTED,
    "downloadFailed": HistoryEventType.FAILED,
    "episodeFileDeleted": HistoryEventType.DELETED,
    "seriesFolderImported": HistoryEventType.FOLDER_IMPORTED,
    "episodeFileRenamed": HistoryEventType.RENAMED,
    "downloadIgnored": HistoryEventType.IGNORED,
}
COLON = {0: "delete", 1: "dash", 2: "spaceDash", 3: "spaceDashSpace", 4: "smart", 5: "smart"}
STYLES = {0: "extend", 1: "duplicate", 2: "repeat", 3: "scene", 4: "range", 5: "prefixedRange"}
MEDIA_FIELDS = {
    "autoUnmonitorPreviouslyDownloadedEpisodes": "auto_unmonitor_previously_downloaded_episodes",
    "createEmptySeriesFolders": "create_empty_series_folders",
}


async def fetch(client: common.ArrClient) -> dict[str, Any]:
    await client.status("sonarr")
    names = ("series", "profiles", "formats", "tags", "roots", "naming", "media", "definitions")
    paths = ("/series", "/qualityprofile", "/customformat", "/tag", "/rootfolder", "/config/naming", "/config/mediamanagement", "/qualitydefinition")
    return dict(zip(names, await asyncio.gather(*(client.get(p) for p in paths)), strict=True))


def series_status(have_tmdb: set[int], have_tvdb: set[int], series: dict[str, Any], mappings: list[PathMapping]) -> str:
    """exists | unreachable | ready."""
    if int(series.get("tmdbId") or 0) in have_tmdb or int(series.get("tvdbId") or 0) in have_tvdb:
        return "exists"
    root = map_path(series.get("rootFolderPath") or os.path.dirname(str(series.get("path") or "").rstrip("/\\")), mappings)
    return "ready" if root and disk.folder_exists(root) else "unreachable"


def _have(db: Session) -> tuple[set[int], set[int]]:
    rows = db.query(SeriesMetadataRow.tmdb_id, SeriesMetadataRow.tvdb_id).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).all()
    return {t for t, _ in rows}, {v for _, v in rows if v}


def preview(db: Session, data: dict[str, Any], mappings: list[PathMapping]) -> dict[str, Any]:
    _, tags = common.import_tags(db, data["tags"], dry_run=True)
    _, formats = common.import_formats(db, "tv", data["formats"], dry_run=True)
    _, profiles = common.import_profiles(db, "tv", data["profiles"], {}, dry_run=True)
    app_roots = [r["path"] for r in data["roots"]]
    roots = common.import_root_folders(db, "tv", app_roots, mappings, dry_run=True)
    have_tmdb, have_tvdb = _have(db)
    items = []
    for s in data["series"]:
        stats = s.get("statistics") or {}
        items.append(
            {
                "tmdb_id": s.get("tmdbId") or None,
                "tvdb_id": s.get("tvdbId"),
                "title": s.get("title"),
                "year": s.get("year"),
                "path": s.get("path"),
                "target": map_path(s.get("path"), mappings),
                "has_file": int(stats.get("episodeFileCount") or 0) > 0,
                "quality": f"{stats.get('episodeFileCount') or 0} files" if stats else None,
                "status": series_status(have_tmdb, have_tvdb, s, mappings),
            }
        )
    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {"app": "sonarr", "tags": tags, "formats": formats, "profiles": profiles, "root_folders": roots, "suggested_mappings": common.suggest_mappings(app_roots, db, "tv"), "items": items, "counts": counts}


# -- the import ------------------------------------------------------------------------------------------------------


def _progress(token: str, stage: str, done: int, total: int) -> None:
    broker.publish("arrimport.progress", {"token": token, "stage": stage, "done": done, "total": total}, audience="admin")


def _apply_settings(db: Session, data: dict[str, Any]) -> None:
    naming = data["naming"]
    values = {
        "rename_episodes": naming.get("renameEpisodes"),
        "replace_illegal_characters": naming.get("replaceIllegalCharacters"),
        "colon_replacement_format": COLON.get(int(naming.get("colonReplacementFormat", 4))),
        "multi_episode_style": STYLES.get(int(naming.get("multiEpisodeStyle", 5))),
        "standard_episode_format": naming.get("standardEpisodeFormat"),
        "daily_episode_format": naming.get("dailyEpisodeFormat"),
        "series_folder_format": naming.get("seriesFolderFormat"),
        "season_folder_format": naming.get("seasonFolderFormat"),
        "specials_folder_format": naming.get("specialsFolderFormat"),
    }
    media = {ours: data["media"][theirs] for theirs, ours in MEDIA_FIELDS.items() if data["media"].get(theirs) is not None}
    for section, changes in ((TvNamingSettings, values), (MediaManagementSettings, media)):
        current = settings.get(db, section).model_dump()
        try:
            settings.save(db, section.model_validate({**current, **{k: v for k, v in changes.items() if v is not None}}))
        except ValueError as e:
            log.warning("Couldn't take Sonarr's %s settings: %s", section.__name__, e)


async def _tmdb_id(series: dict[str, Any]) -> int | None:
    if series.get("tmdbId"):
        return int(series["tmdbId"])
    if not series.get("tvdbId"):
        return None
    tmdb = await metadata_service.client()
    found = await tmdb.find(str(series["tvdbId"]), "tvdb_id")
    results = found.get("tv_results") or []
    return int(results[0]["id"]) if results else None


def _add(
    db: Session, s: dict[str, Any], tmdb_id: int, seasons: dict[int, list[dict[str, Any]]], episodes: list[dict[str, Any]], files: list[dict[str, Any]],
    profile_ids: dict[int, int], tag_ids: dict[int, int], mappings: list[PathMapping],
) -> tuple[int, dict[int, int]]:
    """Add the series, its TMDB episodes, Sonarr's monitoring and files. Returns (series id, Sonarr episode id -> ours)."""
    row = tv_service.add_series(
        db,
        tmdb_id=tmdb_id,
        quality_profile_id=profile_ids.get(int(s.get("qualityProfileId") or 0)) or 0,
        root_folder_path=map_path(s.get("rootFolderPath"), mappings),
        path=map_path(s.get("path"), mappings),
        monitored=bool(s.get("monitored")),
        series_type=str(s.get("seriesType") or "standard"),
        season_folder=bool(s.get("seasonFolder", True)),
        tags=[tag_ids[t] for t in s.get("tags") or [] if t in tag_ids],
        monitor="skip",
        monitor_new_items=str(s.get("monitorNewItems") or "all"),
    )
    if s.get("added"):
        row.added = datetime.fromisoformat(str(s["added"]).replace("Z", "+00:00"))
    meta = db.get(SeriesMetadataRow, row.series_metadata_id)
    assert meta is not None
    tv_service.refresh_seasons(db, row, meta)
    tv_service.refresh_episodes(db, row, seasons)
    monitored_seasons = {int(x["seasonNumber"]): bool(x.get("monitored")) for x in s.get("seasons") or []}
    row.seasons = [{**x, "monitored": monitored_seasons.get(x["season_number"], x["monitored"])} for x in row.seasons or []]
    ours = {(e.season_number, e.episode_number): e for e in db.query(EpisodeRow).filter_by(series_id=row.id)}
    id_map: dict[int, int] = {}
    for e in episodes:
        mine = ours.get((int(e["seasonNumber"]), int(e["episodeNumber"])))
        if mine is not None:
            mine.monitored = bool(e.get("monitored"))
            id_map[int(e["id"])] = mine.id
    by_file: dict[int, list[int]] = {}
    for e in episodes:
        if e.get("episodeFileId") and int(e["id"]) in id_map:
            by_file.setdefault(int(e["episodeFileId"]), []).append(id_map[int(e["id"])])
    for f in files:
        path = os.path.join(row.path, f["relativePath"]) if f.get("relativePath") else map_path(f.get("path"), mappings)
        linked = by_file.get(int(f["id"]))
        if not linked or not path or not disk.file_exists(path):
            continue
        file_row = EpisodeFileRow(
            series_id=row.id,
            season_number=int(f.get("seasonNumber") or 0),
            relative_path=f.get("relativePath") or os.path.relpath(path, row.path),
            size=disk.get_file_size(path),
            date_added=datetime.fromisoformat(str(f.get("dateAdded") or utcnow().isoformat()).replace("Z", "+00:00")),
            scene_name=f.get("sceneName"),
            release_group=f.get("releaseGroup"),
            quality=quality_dict(f.get("quality")),
            indexer_flags=int(f.get("indexerFlags") or 0),
            languages=[int(lang["id"]) for lang in f.get("languages") or [] if "id" in lang],
            media_info=f.get("mediaInfo"),
            original_file_path=f.get("originalFilePath"),
        )
        db.add(file_row)
        db.flush()
        db.query(EpisodeRow).filter(EpisodeRow.id.in_(linked)).update({"episode_file_id": file_row.id}, synchronize_session=False)
    row.add_options = None
    db.flush()
    return row.id, id_map


def _history_rows(records: list[dict[str, Any]], episode_ids: dict[int, int], series_ids: dict[int, int], seen: set[tuple[str, str, int | None]]) -> list[HistoryRow]:
    rows = []
    for r in records:
        event = EVENTS.get(str(r.get("eventType")))
        episode_id = episode_ids.get(int(r.get("episodeId") or 0))
        if event is None or episode_id is None:
            continue
        date = datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00"))
        key = (date.isoformat(), str(r.get("sourceTitle")), episode_id)
        if key in seen:
            continue
        seen.add(key)
        data = {snake(k): v for k, v in (r.get("data") or {}).items()}
        data["imported_from"] = "sonarr"
        rows.append(
            HistoryRow(
                date=date,
                event_type=event,
                media_type="tv",
                source_title=str(r.get("sourceTitle") or ""),
                quality=quality_dict(r.get("quality")),
                download_id=r.get("downloadId") or None,
                series_id=series_ids.get(int(r.get("seriesId") or 0)),
                episode_id=episode_id,
                data=data,
            )
        )
    return rows


async def run(token: str, session: ImportSession) -> str:
    client, mappings, options = session.client, session.mappings, session.options
    data = await fetch(client)

    def prepare(db: Session) -> tuple[dict[int, int], dict[int, int], set[int], set[int]]:
        tag_ids, _ = common.import_tags(db, data["tags"])
        format_ids, _ = common.import_formats(db, "tv", data["formats"])
        profile_ids, _ = common.import_profiles(db, "tv", data["profiles"], format_ids)
        common.import_root_folders(db, "tv", [r["path"] for r in data["roots"]], mappings)
        if options.get("settings", True):
            _apply_settings(db, data)
            common.import_quality_definitions(db, "tv", data["definitions"])
        have_tmdb, have_tvdb = _have(db)
        return tag_ids, profile_ids, have_tmdb, have_tvdb

    tag_ids, profile_ids, have_tmdb, have_tvdb = await db_call(prepare)
    todo = [s for s in data["series"] if series_status(have_tmdb, have_tvdb, s, mappings) == "ready"]
    episode_map: dict[int, int] = {}
    series_map: dict[int, int] = {}
    added: list[int] = []
    failed: list[str] = []
    semaphore = asyncio.Semaphore(3)

    async def one(s: dict[str, Any]) -> None:
        async with semaphore:
            try:
                tmdb_id = await _tmdb_id(s)
                if tmdb_id is None:
                    raise ValueError("not found on TMDB")
                seasons = await refresh_series_info(tmdb_id)
                episodes, files = await asyncio.gather(client.get("/episode", seriesId=s["id"]), client.get("/episodefile", seriesId=s["id"]))
                series_id, ids = await db_call(lambda db: _add(db, s, tmdb_id, seasons, episodes, files, profile_ids, tag_ids, mappings))
                added.append(series_id)
                series_map[int(s["id"])] = series_id
                episode_map.update(ids)
            except tv_service.SeriesValidationError as e:
                failed.append(f"{s.get('title')}: {'; '.join(err['message'] for err in e.errors)}")
            except Exception as e:  # noqa: BLE001
                log.warning("Couldn't import %s from Sonarr", s.get("title"), exc_info=True)
                failed.append(f"{s.get('title')}: {e}")
            _progress(token, "series", len(added) + len(failed), len(todo))

    await asyncio.gather(*(one(s) for s in todo))
    history_count = blocklist_count = 0
    if options.get("history", True) and episode_map:
        _progress(token, "history", 0, 1)
        records = await client.paged("/history")

        def store_history(db: Session) -> int:
            seen = {(d.isoformat(), t, e) for d, t, e in db.query(HistoryRow.date, HistoryRow.source_title, HistoryRow.episode_id).filter(HistoryRow.episode_id.is_not(None))}
            rows = _history_rows(records, episode_map, series_map, seen)
            db.add_all(rows)
            return len(rows)

        history_count = await db_call(store_history)
    if options.get("blocklist", True) and series_map:
        records = await client.paged("/blocklist")

        def store_blocklist(db: Session) -> int:
            seen = {(d.isoformat(), t, s) for d, t, s in db.query(BlocklistRow.date, BlocklistRow.source_title, BlocklistRow.series_id).filter(BlocklistRow.series_id.is_not(None))}
            rows = [
                BlocklistRow(
                    media_type="tv",
                    series_id=series_map[int(r["seriesId"])],
                    episode_ids=[episode_map[i] for i in r.get("episodeIds") or [] if i in episode_map],
                    source_title=str(r.get("sourceTitle") or ""),
                    quality=quality_dict(r.get("quality")),
                    date=datetime.fromisoformat(str(r["date"]).replace("Z", "+00:00")),
                    protocol=str(r.get("protocol") or "torrent"),
                    indexer=r.get("indexer"),
                    message=r.get("message"),
                    languages=[int(lang["id"]) for lang in r.get("languages") or [] if "id" in lang],
                )
                for r in records
                if int(r.get("seriesId") or 0) in series_map
            ]
            rows = [b for b in rows if (b.date.isoformat(), b.source_title, b.series_id) not in seen]
            db.add_all(rows)
            return len(rows)

        blocklist_count = await db_call(store_blocklist)
    for series_id in added:
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    _progress(token, "done", 1, 1)
    summary = f"{len(added)} series imported, {len(failed)} failed, {history_count} history events, {blocklist_count} blocklisted releases"
    if failed:
        summary += ". Failed: " + "; ".join(failed[:20]) + ("…" if len(failed) > 20 else "")
    log.info("Sonarr import: %s", summary)
    return summary
