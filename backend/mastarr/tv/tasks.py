"""TV commands and the scheduled series refresh.

Sonarr's RefreshSeriesCommand (RefreshSeriesService + RefreshEpisodeService + ShouldRefreshSeries + SeriesScannedHandler
for the "search on add" options), RescanSeriesCommand, SeriesSearch/SeasonSearch/EpisodeSearch/MissingEpisodeSearch/
CutoffUnmetEpisodeSearch commands and RenameSeriesCommand, registered on the command queue. RSS sync for TV runs with
the movie RSS sync; the refresh runs with the 12-hourly metadata refresh.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from mastarr import live, upgrades
from mastarr.commands import commands
from mastarr.core.aio import prefetch
from mastarr.indexers.base import db_call
from mastarr.core.config import get_env
from mastarr.metadata import lookup, tvmaze
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbNotFoundError
from mastarr.models import EpisodeRow, SeriesMetadataRow, SeriesRow
from mastarr.realtime import broker
from mastarr.tv import files, search
from mastarr.tv import service as tv_service

log = logging.getLogger(__name__)

# Series whose TMDB and TVmaze data is fetched while the ones before them are written and scanned.
PREFETCH = 4


def should_refresh(meta: SeriesMetadataRow, last_air: Any) -> bool:
    """ShouldRefreshSeries."""
    now = datetime.now(UTC)
    last = meta.last_info_sync.replace(tzinfo=UTC) if meta.last_info_sync and meta.last_info_sync.tzinfo is None else meta.last_info_sync
    if last is None or last < now - timedelta(days=30):
        return True
    if last >= now - timedelta(hours=6):
        return False
    if meta.status == "continuing":
        return True
    return last_air is not None and datetime(last_air.year, last_air.month, last_air.day, tzinfo=UTC) > now - timedelta(days=30)


async def refresh_series_info(tmdb_id: int) -> dict[int, list[dict[str, Any]]]:
    """Series details plus every season's episodes from TMDB (stores the metadata), with TVmaze air times added to the
    episodes as `air_stamp` where TVmaze knows the show."""
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    _, details = await lookup.fetch(tmdb, "tv", tmdb_id, country, full=True)
    seasons: dict[int, list[dict[str, Any]]] = {}
    for season in details.get("seasons") or []:
        number = season.get("season_number")
        if number is None:
            continue
        try:
            seasons[int(number)] = (await tmdb.tv_season(tmdb_id, int(number))).get("episodes") or []
        except TmdbNotFoundError:
            log.warning("Season %s of TMDB %s wasn't found", number, tmdb_id)
    if get_env().tvmaze and seasons:
        await _add_air_times(tmdb_id, seasons)
    return seasons


async def _add_air_times(tmdb_id: int, seasons: dict[int, list[dict[str, Any]]]) -> None:
    def ids(db: Session) -> tuple[int | None, int | None, str | None]:
        meta = db.query(SeriesMetadataRow).filter_by(tmdb_id=tmdb_id).first()
        return (meta.tvmaze_id, meta.tvdb_id, meta.imdb_id) if meta else (None, None, None)

    tvmaze_id, tvdb_id, imdb_id = await db_call(ids)
    show_id, times = await tvmaze.air_times(tvmaze_id, tvdb_id, imdb_id)
    if show_id is not None and show_id != tvmaze_id:

        def keep(db: Session) -> None:
            for meta in db.query(SeriesMetadataRow).filter_by(tmdb_id=tmdb_id):
                meta.tvmaze_id = show_id

        await db_call(keep)
    for number, episodes in seasons.items():
        for e in episodes:
            found = times.get((number, int(e.get("episode_number") or -1)))
            if found is not None:
                e["air_stamp"], e["tvmaze_air_date"] = found[1], found[0]


def _apply(db: Session, series_id: int, seasons: dict[int, list[dict[str, Any]]]) -> list[tuple[str, dict[str, Any]]]:
    """RefreshEpisodeService + EpisodeMonitoredService (when added) + scan + SeriesScannedHandler. Returns searches."""
    row = db.get(SeriesRow, series_id)
    meta = db.get(SeriesMetadataRow, row.series_metadata_id) if row is not None else None
    if row is None or meta is None:
        return []
    tv_service.refresh_seasons(db, row, meta)
    counts = tv_service.refresh_episodes(db, row, seasons)
    log.info("Finished episode refresh for series: %s (%s added, %s updated, %s removed)", meta.title, counts["added"], counts["updated"], counts["removed"])
    # The episodes are in: commit before the disk scan so it doesn't hold SQLite's write lock while it reads the folder.
    db.commit()
    files.scan_series(db, series_id)
    # SeriesScannedHandler: the add options apply after the first scan (so "existing" sees the files)
    options = row.add_options
    searches: list[tuple[str, dict[str, Any]]] = []
    if options is not None:
        tv_service.set_episode_monitored_status(db, row, str(options.get("monitor") or "all"))
        if options.get("search_for_missing_episodes"):
            searches.append(("missing_episode_search", {"series_id": series_id, "user_invoked": False}))
        if options.get("search_for_cutoff_unmet_episodes"):
            searches.append(("cutoff_unmet_episode_search", {"series_id": series_id, "user_invoked": False}))
        row.add_options = None
    tv_service.unmonitor_if_finished(db, series_id)
    return searches


async def refresh_series(body: dict[str, Any]) -> str:
    ids: list[int] = list(body.get("series_ids") or [])
    manual = bool(body.get("manual", True))

    def targets(db: Session) -> list[tuple[int, int, bool, str]]:
        query = db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        if ids:
            query = query.filter(SeriesRow.id.in_(ids))
        last_air = dict(db.query(EpisodeRow.series_id, func.max(EpisodeRow.air_date)).filter(EpisodeRow.air_date.is_not(None)).group_by(EpisodeRow.series_id))
        return [
            (row.id, meta.tmdb_id, bool(ids) or manual or row.add_options is not None or should_refresh(meta, last_air.get(row.id)), meta.title)
            for row, meta in query.order_by(SeriesRow.id)
        ]

    async def info(target: tuple[int, int, bool, str]) -> dict[int, list[dict[str, Any]]] | None:
        series_id, tmdb_id, refresh, _ = target
        if not refresh:
            return None
        try:
            return await refresh_series_info(tmdb_id)
        except TmdbNotFoundError:
            log.error("Series (TMDb %s) was not found, it may have been removed from The Movie Database.", tmdb_id)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't refresh info for series %s", series_id)
        return None

    refreshed = 0
    found = await db_call(targets)
    at = 0
    async for (series_id, _, _, label), fetched in prefetch(found, info, PREFETCH):
        seasons = fetched if fetched is not None else {}
        refreshed += fetched is not None
        at += 1
        if len(found) > 1:
            live.progress(at, len(found))
        # one series: "Refreshing Severance"; a batch names each under its own title
        with live.doing(label if len(found) > 1 else f"Refreshing {label}", headline=len(found) == 1):
            live.step("Updating episodes and scanning its folder")
            try:
                for name, search_body in await db_call(lambda db, i=series_id, s=seasons: _apply(db, i, s)):
                    commands.push(name, search_body, trigger="system")
                live.step("Up to date")
            except Exception:  # noqa: BLE001
                log.exception("Couldn't update series %s", series_id)
                live.step("Couldn't update it")
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    return f"{refreshed} refreshed"


async def rescan_series(body: dict[str, Any]) -> str:
    for series_id in body.get("series_ids") or []:
        await db_call(lambda db, i=series_id: files.scan_series(db, i))
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    return "Rescan complete"


async def episode_search(body: dict[str, Any]) -> str:
    """EpisodeSearchCommand / SeasonSearchCommand / SeriesSearchCommand (several series: the list's select mode)."""
    user_invoked = bool(body.get("user_invoked", True))
    if body.get("series_ids") and body.get("series_id") is None:

        def monitored(db: Session) -> dict[int, list[int]]:
            ids = [int(i) for i in body["series_ids"]]
            rows = db.query(EpisodeRow.series_id, EpisodeRow.id).filter(EpisodeRow.series_id.in_(ids), EpisodeRow.monitored.is_(True), EpisodeRow.season_number > 0)
            out: dict[int, list[int]] = {}
            for series_id, episode_id in rows:
                out.setdefault(series_id, []).append(episode_id)
            return out

        return await search.search_episodes(await db_call(monitored), user_invoked)
    series_id = int(body["series_id"])
    if body.get("episode_ids"):
        ids = [int(i) for i in body["episode_ids"]]
    else:

        def wanted(db: Session) -> list[int]:
            query = db.query(EpisodeRow.id).filter(EpisodeRow.series_id == series_id, EpisodeRow.monitored.is_(True), EpisodeRow.season_number > 0)
            if body.get("season_number") is not None:
                query = db.query(EpisodeRow.id).filter(EpisodeRow.series_id == series_id, EpisodeRow.season_number == int(body["season_number"]))
            return [i for (i,) in query]

        ids = await db_call(wanted)
    if body.get("quality_upgrades_only"):  # picked on Wanted > Cutoff Unmet: counted when nothing better comes
        return await upgrades.search_episodes({series_id: ids} if ids else {}, user_invoked)
    return await search.search_episodes({series_id: ids} if ids else {}, user_invoked)


async def missing_episode_search(body: dict[str, Any]) -> str:
    by_series = await db_call(lambda db: search.wanted_episodes(db, "missing"))
    if body.get("series_id"):
        by_series = {k: v for k, v in by_series.items() if k == int(body["series_id"])}
    return await search.search_episodes(by_series, bool(body.get("user_invoked", True)))


async def cutoff_unmet_episode_search(body: dict[str, Any]) -> str:
    by_series = await db_call(lambda db: search.wanted_episodes(db, "cutoff"))
    if body.get("series_id"):
        by_series = {k: v for k, v in by_series.items() if k == int(body["series_id"])}
    # but the episodes the searches stopped on
    by_series = await db_call(lambda db: {k: kept for k, v in by_series.items() if (kept := upgrades.still_searching(db, "tv", v))})
    return await upgrades.search_episodes(by_series, bool(body.get("user_invoked", True)))


async def rename_series(body: dict[str, Any]) -> str:
    count = 0
    for series_id in body.get("series_ids") or []:
        count += await db_call(lambda db, i=series_id: len(files.rename_series(db, i)))
    return f"{count} files renamed"


def register() -> None:
    commands.register("refresh_series", "Refresh series", refresh_series, live="Refreshing series")
    commands.register("rescan_series", "Rescan series", rescan_series, live="Rescanning series")
    commands.register("episode_search", "Episode search", episode_search, live="Searching for episodes")
    commands.register("missing_episode_search", "Search missing episodes", missing_episode_search, live="Searching for missing episodes")
    commands.register("cutoff_unmet_episode_search", "Search cutoff unmet episodes", cutoff_unmet_episode_search, live="Searching for better quality episodes")
    commands.register("rename_series", "Rename episode files", rename_series, live="Renaming episode files")
