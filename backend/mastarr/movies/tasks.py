"""Movie commands and scheduled tasks.

Radarr's MoviesSearchCommand, MissingMoviesSearchCommand, CutoffUnmetMoviesSearchCommand, RefreshMovieCommand
(RefreshMovieService + ShouldRefreshMovie + MovieScannedHandler), RescanMovieCommand, RenameMovieCommand and
RssSyncCommand, registered on the command queue; RSS sync and the movie refresh also run on the scheduler.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import live, settings, upgrades
from mastarr.commands import commands
from mastarr.core.aio import prefetch
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbNotFoundError
from mastarr.models import MovieMetadataRow, MovieRow
from mastarr.movies import search
from mastarr.realtime import broker
from mastarr.scheduler import scheduler
from mastarr.settings.sections import IndexerOptions

log = logging.getLogger(__name__)

# Movies whose TMDB details are fetched while the ones before them are scanned.
PREFETCH = 8

RSS_TASK = "rss_sync"
REFRESH_TASK = "refresh_movies"
RESEARCH_TASK = "research_missing"


def should_refresh(meta: MovieMetadataRow) -> bool:
    """ShouldRefreshMovie.ShouldRefresh."""
    now = datetime.now(UTC)
    last = meta.last_info_sync.replace(tzinfo=UTC) if meta.last_info_sync and meta.last_info_sync.tzinfo is None else meta.last_info_sync
    if last is None or last < now - timedelta(days=180):
        return True
    if last >= now - timedelta(hours=12):
        return False
    if meta.status in ("announced", "inCinemas"):
        return True
    physical = meta.physical_release
    return meta.status == "released" and physical is not None and datetime(physical.year, physical.month, physical.day, tzinfo=UTC) >= now - timedelta(days=30)


async def refresh_movie_info(tmdb_id: int) -> None:
    """RefreshMovieService.RefreshMovieInfo: full TMDB details into movie_metadata (and alternative titles)."""
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    try:
        await lookup.fetch(tmdb, "movie", tmdb_id, country, full=True)
    except TmdbNotFoundError:
        def deleted(db: Session) -> None:
            meta = db.query(MovieMetadataRow).filter_by(tmdb_id=tmdb_id).one_or_none()
            if meta is not None and meta.status != "deleted":
                meta.status = "deleted"
                log.debug("Movie marked as deleted on TMDb for %s", meta.title)

        await db_call(deleted)
        raise


async def refresh_movies(body: dict[str, Any]) -> str:
    """RefreshMovieCommand: refresh metadata, rescan, then the post-add actions of new movies."""
    from mastarr.mediafiles import service as media

    ids: list[int] = list(body.get("movie_ids") or [])
    manual = bool(body.get("manual", True))

    def targets(db: Session) -> list[tuple[int, int, bool, str]]:
        query = db.query(MovieRow, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        if ids:
            query = query.filter(MovieRow.id.in_(ids))
        return [(m.id, meta.tmdb_id, bool(ids) or manual or should_refresh(meta), f"{meta.title} ({meta.year})" if meta.year else meta.title) for m, meta in query.order_by(MovieRow.id)]

    async def info(target: tuple[int, int, bool, str]) -> bool:
        movie_id, tmdb_id, refresh, _ = target
        if not refresh:
            return False
        try:
            await refresh_movie_info(tmdb_id)
            return True
        except TmdbNotFoundError:
            log.error("Movie (TMDb %s) was not found, it may have been removed from The Movie Database.", tmdb_id)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't refresh info for movie %s", movie_id)
        return False

    refreshed = 0
    found = await db_call(targets)
    at = 0
    async for (movie_id, _, _, label), ok in prefetch(found, info, PREFETCH):
        refreshed += ok
        at += 1
        if len(found) > 1:
            live.progress(at, len(found))
        # one movie: "Refreshing Heat (1995)"; a batch names each under its own title
        with live.doing(label if len(found) > 1 else f"Refreshing {label}", headline=len(found) == 1):
            live.step("Scanning its folder")
            try:
                await db_call(lambda db, i=movie_id: media.scan_movie(db, i))
                live.step("Up to date")
            except Exception:  # noqa: BLE001
                log.exception("Couldn't rescan movie %s", movie_id)
                live.step("Couldn't scan its folder")
        search_ids = await db_call(lambda db, i=movie_id: _post_add_actions(db, i))
        if search_ids:
            commands.push("movies_search", {"movie_ids": search_ids, "user_invoked": False}, trigger="system")
        broker.publish("movie.updated", {"id": movie_id}, audience="admin")
    return f"{refreshed} refreshed"


def _post_add_actions(db: Session, movie_id: int) -> list[int]:
    """MovieScannedHandler.HandleScanEvents."""
    row = db.get(MovieRow, movie_id)
    if row is None or row.add_options is None:
        return []
    search_for_movie = bool(row.add_options.get("search_for_movie"))
    row.add_options = None
    return [movie_id] if search_for_movie else []


async def rescan_movie(body: dict[str, Any]) -> str:
    from mastarr.mediafiles import service as media

    for movie_id in body.get("movie_ids") or []:
        await db_call(lambda db, i=movie_id: media.scan_movie(db, i))
        broker.publish("movie.updated", {"id": movie_id}, audience="admin")
    return "Rescan complete"


async def movies_search(body: dict[str, Any]) -> str:
    ids, user_invoked = list(body.get("movie_ids") or []), bool(body.get("user_invoked", True))
    if body.get("quality_upgrades_only"):  # picked on Wanted > Cutoff Unmet: counted when nothing better comes
        return await upgrades.search_movies(ids, user_invoked)
    return await search.search_movies(ids, user_invoked)


async def missing_movies_search(body: dict[str, Any]) -> str:
    """Missing's Search all; `available_only`: only the movies out on digital or disc (Mastarr)."""
    from mastarr.movies import wanted

    ids = await db_call(search.missing_movie_ids)
    if body.get("available_only"):
        ids = await db_call(wanted.out_at_home, ids)
    return await search.search_movies(ids, bool(body.get("user_invoked", True)))


async def cutoff_unmet_movies_search(body: dict[str, Any]) -> str:
    """Cutoff Unmet's Search all: every movie below its cutoff, but the ones the searches stopped on."""
    ids = await db_call(search.cutoff_unmet_movie_ids)
    ids = await db_call(lambda db: upgrades.still_searching(db, "movie", ids))
    return await upgrades.search_movies(ids, bool(body.get("user_invoked", True)))


async def rename_movies(body: dict[str, Any]) -> str:
    from mastarr.mediafiles import rename

    count = 0
    for movie_id in body.get("movie_ids") or []:
        count += await db_call(lambda db, i=movie_id: len(rename.rename_movie(db, i)))
    return f"{count} files renamed"


async def rss_sync(_body: dict[str, Any] | None = None) -> str:
    interval = await db_call(lambda db: settings.get(db, IndexerOptions).rss_sync_interval)
    if interval == 0 and _body is None:
        return "RSS sync is disabled"
    from mastarr.tv import search as tv_search

    movies = await search.rss_sync()
    return f"{movies} {await tv_search.rss_sync()}"


async def _rss_task() -> None:
    await rss_sync(None)


async def research_missing(_body: dict[str, Any] | None = None) -> str:
    """Mastarr's addition (Settings > Schedules): search again for monitored titles that are out, past the movie and
    episode delays, and not downloaded yet, within the window in Settings > Indexers > Options. Automatic searches, so
    the delays and the rest of the decision engine apply as they do to RSS sync."""
    from mastarr.tv import search as tv_search

    options: IndexerOptions = await db_call(lambda db: settings.get(db, IndexerOptions))
    movie_ids = await db_call(lambda db: search.recently_released_missing_ids(db, options.availability_delay, options.research_window))
    episodes = await db_call(lambda db: tv_search.recently_aired_missing(db, options.episode_search_delay, options.research_window))
    results = []
    if movie_ids:
        results.append(await search.search_movies(movie_ids, False))
    if episodes:
        results.append(await tv_search.search_episodes(episodes, False))
    return "; ".join(results) or "Nothing released is missing"


async def _research_task() -> None:
    await research_missing()


async def _refresh_task() -> None:
    from mastarr.tv.tasks import refresh_series

    await refresh_movies({"manual": False})
    await refresh_series({"manual": False})


def register() -> None:
    commands.register("movies_search", "Movie search", movies_search, live="Searching for movies")
    commands.register("missing_movies_search", "Search missing movies", missing_movies_search, live="Searching for missing movies")
    commands.register("cutoff_unmet_movies_search", "Search cutoff unmet movies", cutoff_unmet_movies_search, live="Searching for better quality movies")
    commands.register("refresh_movie", "Refresh movie", refresh_movies, live="Refreshing movies")
    commands.register("rescan_movie", "Rescan movie", rescan_movie, live="Rescanning movies")
    commands.register("rename_movie", "Rename movie files", rename_movies, live="Renaming movie files")
    commands.register("rss_sync", "RSS sync", rss_sync, live="Syncing RSS feeds")

    from mastarr import schedules

    scheduler.register(RSS_TASK, "RSS sync", schedules.interval("rss_sync"), _rss_task, live="Syncing RSS feeds")
    scheduler.register(REFRESH_TASK, "Refresh movies and series", schedules.interval("refresh_library"), _refresh_task, live="Refreshing movies and series")
    commands.register("research_missing", "Search again for released titles", research_missing, live="Searching again for released titles")
    scheduler.register(RESEARCH_TASK, "Search again for released titles", schedules.interval("research_missing"), _research_task, live="Searching again for released titles")


def reschedule_rss(db: Session) -> None:
    from mastarr import schedules

    schedules.apply(db, ["rss_sync"])


# -- health (Radarr HealthCheck/Checks/{RootFolderCheck,ImportMechanismCheck}.cs; disk space is Mastarr's) ----------

from mastarr import health  # noqa: E402
from mastarr.core import disk  # noqa: E402
from mastarr.health import HealthResult, HealthType  # noqa: E402
from mastarr.movies import rootfolders  # noqa: E402
from mastarr.settings.sections import DownloadClientsConfig  # noqa: E402

LOW_DISK_SPACE = 1024**3


@health.register
def root_folder_check(db: Session) -> list[HealthResult]:
    from mastarr.models import SeriesRow

    movie_roots = [r.path for r in rootfolders.all_rows(db, "movie")]
    tv_roots = [r.path for r in rootfolders.all_rows(db, "tv")]
    folders = sorted(
        {rootfolders.best_root_folder_path(db, path, roots=movie_roots) for (path,) in db.query(MovieRow.path)}
        | {rootfolders.best_root_folder_path(db, path, "tv", tv_roots) for (path,) in db.query(SeriesRow.path)}
    )
    from mastarr import offline

    gone = {o.folder for o in (offline.drive_down(f) for f in folders) if o is not None and o.kind != "missing"}
    missing = [f for f in folders if not disk.folder_exists(f) and f not in gone and not any(f.startswith(g) for g in gone)]
    if len(missing) == 1:
        return [HealthResult("RootFolderCheck", HealthType.ERROR, f"Missing root folder: {missing[0]}", "/settings/media-management")]
    if missing:
        return [HealthResult("RootFolderCheck", HealthType.ERROR, f"Multiple root folders are missing: {' | '.join(missing)}", "/settings/media-management")]
    return []


@health.register
def disk_space_check(db: Session) -> list[HealthResult]:
    """Spec: System > health checks include disk space (root folders with less than 1 GB free)."""
    low = []
    for row in rootfolders.all_rows(db) + rootfolders.all_rows(db, "tv"):
        free = disk.get_available_space(row.path) if disk.folder_exists(row.path) else None
        if free is not None and free < LOW_DISK_SPACE:
            low.append(f"{row.path} ({free // (1024 * 1024)} MB free)")
    if low:
        return [HealthResult("DiskSpaceCheck", HealthType.WARNING, f"Low disk space: {', '.join(low)}", "/settings/media-management")]
    return []


@health.register
def import_mechanism_check(db: Session) -> list[HealthResult]:
    if not settings.get(db, DownloadClientsConfig).enable_completed_download_handling:
        return [
            HealthResult(
                "ImportMechanismCheck",
                HealthType.WARNING,
                "Enable Completed Download Handling if possible (multi computer unsupported)",
                "/settings/download-client",
            )
        ]
    return []
