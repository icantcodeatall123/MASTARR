"""FastAPI application factory and lifecycle."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import anyio.to_thread
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import APIKeyHeader
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from mastarr import (
    __version__,
    achievements,
    arrimport,
    availability,
    backups,
    duplicates,
    folderimport,
    kodi,
    library_cache,
    live,
    mcp,
    nas,
    notifications,
    offline,
    orphans,
    people,
    profiles,
    recyclebin,
    serverstats,
    settings,
    summary,
    throughput,
    updates,
    upgrades,
)
from mastarr.api import arrcompat
from mastarr.api.v1 import router as api_router
from mastarr.commands import commands
from mastarr.core.config import get_env
from mastarr.core.logging import set_level, setup_logging
from mastarr.core.security import generate_api_key
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import upgrade_to_head
from mastarr.downloadclients import processing as download_processing
from mastarr.downloadclients.monitor import monitor as queue_monitor
from mastarr.indexers import announce
from mastarr.indexers.cardigann import store as cardigann_store
from mastarr.jellyfin import service as jellyfin_service
from mastarr.mediafiles import mediainfo_job
from mastarr.mediafiles import move as media_move
from mastarr.metadata import service as metadata_service
from mastarr.movies import collections as movie_collections
from mastarr.movies import rootfolders
from mastarr.movies import service as movie_service
from mastarr.movies import tasks as movie_tasks
from mastarr.pathview import PathViewMiddleware
from mastarr.plex import service as plex_service
from mastarr.posters import service as posters
from mastarr.realtime import broker
from mastarr.requests import lists as import_lists
from mastarr.requests import watchlist
from mastarr.scheduler import scheduler
from mastarr.scheduler.builtin import register_builtin_tasks
from mastarr.settings.sections import GeneralSettings
from mastarr.subtitles import service as subtitles
from mastarr.tv import service as tv_service
from mastarr.tv import tasks as tv_tasks

log = logging.getLogger("mastarr")

THREADS = 12  # asyncio.to_thread: commands (3 at a time), scheduled jobs and the queue monitor's work
ROUTE_THREADS = 16  # sync API routes running at once

# Declared only so the OpenAPI docs offer an "Authorize" box for X-Api-Key; auth is enforced per route.
api_key_header = APIKeyHeader(name="X-Api-Key", auto_error=False)


def _bootstrap_settings() -> None:
    with session_scope() as db:
        general = settings.get(db, GeneralSettings)
        if not general.api_key:
            general.api_key = generate_api_key()
            settings.save(db, general)
            log.info("Generated a new API key")
        plex_service.plex_settings(db)  # creates Seerr's client id before the Plex tasks can race to create it
        set_level(general.log_level)
        # QualityDefinitionService / QualityProfileService ApplicationStartedEvent handlers
        profiles.seed_quality_definitions(db)
        profiles.seed_default_profiles(db)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    # Bounded thread pools: asyncio sizes its default one from the host's cores (24 threads on a 20-core PC, each kept
    # once made) and AnyIO lets 40 sync routes run at once; a single-user server never needs that many
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=THREADS, thread_name_prefix="mastarr"))
    anyio.to_thread.current_default_thread_limiter().total_tokens = ROUTE_THREADS
    env = get_env()
    env.ensure_dirs()
    # nobody sees the Windows app's console: there, only the log file (System > Logs) is written
    setup_logging(env.log_level, env.logs_dir, console=not env.desktop)
    log.info("Starting Mastarr %s (config: %s)", __version__, env.config_dir)

    restored = await asyncio.to_thread(backups.apply_staged)
    await asyncio.to_thread(upgrade_to_head, env.db_path, env.backups_dir)
    init_engine(env.db_path)
    await asyncio.to_thread(_bootstrap_settings)

    broker.bind_loop(asyncio.get_running_loop())
    commands.bind_loop(asyncio.get_running_loop())
    live.bind_loop(asyncio.get_running_loop())
    register_builtin_tasks()
    # NAS shares first: the library may live on one (Settings > NAS)
    await asyncio.to_thread(nas.mount_all)
    nas.register()
    rootfolders.warm()
    metadata_service.register_tasks()
    await asyncio.to_thread(movie_tasks.register)
    download_processing.register()
    media_move.register()
    arrimport.register()
    tv_tasks.register()
    folderimport.register()
    plex_service.register()
    jellyfin_service.register()
    watchlist.register()
    import_lists.register()
    availability.register()
    cardigann_store.register()
    duplicates.register()
    orphans.register()
    serverstats.register()
    recyclebin.register()
    upgrades.register()
    kodi.register()
    summary.register()
    movie_collections.register()
    mediainfo_job.register()
    people.register()
    subtitles.register()
    posters.register()
    updates.register()
    achievements.register()
    scheduler.start()
    if restored:
        await notifications.alert("system", "Restored from a backup", restored, level="success", link="/system/backups")
    if env.queue_monitor:
        queue_monitor.start()
        throughput.sampler.start()  # the dashboard's Live graph; off with the queue monitor (tests)
        library_cache.start_warming({"movie": movie_service.list_resources, "tv": tv_service.all_resources})
    await announce.start()
    try:
        yield
    finally:
        log.info("Shutting down")
        await announce.stop_all()
        library_cache.stop_warming()
        await throughput.sampler.stop()
        await queue_monitor.stop()
        await scheduler.shutdown()


class FrameGuard:
    """Only Mastarr may show Mastarr in a frame (clickjacking). Pure ASGI: it must not buffer the event stream."""

    POLICY = (b"content-security-policy", b"frame-ancestors 'self'")

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def guarded(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), self.POLICY]
            await send(message)

        await self.app(scope, receive, guarded)


class _AssetFiles(StaticFiles):
    """The built UI's code and styles: their names change with their contents, so browsers keep them for good instead
    of asking again on every load."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def _mount_frontend(app: FastAPI, dist: Path) -> None:
    index = dist / "index.html"
    if not index.exists():
        log.warning("Frontend build not found at %s; only the API is served", dist)
        return
    if (dist / "assets").is_dir():
        app.mount("/assets", _AssetFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str, request: Request) -> FileResponse:
        if path.startswith(("api/", "radarr/api/", "sonarr/api/")):
            raise HTTPException(404, "Not found")
        candidate = (dist / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(dist.resolve()):
            return FileResponse(candidate)
        # SPA fallback: client-side routing handles every other path.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


def create_app() -> FastAPI:
    env = get_env()
    app = FastAPI(
        title="Mastarr",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/v1/docs",
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
    )
    app.include_router(api_router, dependencies=[Depends(api_key_header)])
    # Radarr's and Sonarr's v3 API for apps made for them (Overseerr, Homepage): /radarr/api/v3, /sonarr/api/v3
    app.include_router(arrcompat.radarr, dependencies=[Depends(api_key_header)])
    app.include_router(arrcompat.sonarr, dependencies=[Depends(api_key_header)])

    @app.exception_handler(offline.DriveOffline)
    async def drive_offline(_request: Request, exc: offline.DriveOffline) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    # Model Context Protocol at /mcp (API key): Claude and other MCP clients control Mastarr (mastarr/mcp.py)
    app.include_router(mcp.router)

    _mount_frontend(app, env.frontend_dist)
    # Inside GZip: paths are shown as DATA_SHOWN_AS before the response is compressed.
    app.add_middleware(PathViewMiddleware)
    # Library lists run to megabytes on large libraries; Starlette leaves event streams and images alone.
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=5)
    app.add_middleware(FrameGuard)
    return app
