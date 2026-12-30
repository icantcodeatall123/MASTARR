"""Settings > Jellyfin: connecting a server, its libraries, availability scans, library refreshes after imports, Watch on
Jellyfin links, users to import, and the health check.

Connecting follows Seerr's first Jellyfin sign-in (server/routes/auth.ts POST /auth/jellyfin): an administrator's login
makes Mastarr an API key on the server (createApiToken) and links that Jellyfin account to the Mastarr admin, so they
can sign in with it too. An existing API key works as well. Scans mirror mastarr.plex.service.run_scan.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.commands import commands
from mastarr.core.paths import get_relative_path, is_parent_path, path_equals
from mastarr.health import HealthResult, HealthType
from mastarr.health import register as register_health
from mastarr.indexers.base import db_call
from mastarr.jellyfin import scanner
from mastarr.jellyfin.client import JellyfinAuthError, JellyfinError, JellyfinServer, device_id
from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow, User
from mastarr.models.media import MediaRow
from mastarr.realtime import broker
from mastarr.scheduler import scheduler
from mastarr.settings.sections import JellyfinLibrary, JellyfinSettings

log = logging.getLogger(__name__)

RECENT_SCAN_TASK = "jellyfin_recently_added_scan"
FULL_SCAN_TASK = "jellyfin_full_scan"
UPDATE_LIBRARY_COMMAND = "jellyfin_update_library"

last_error: str | None = None


class JellyfinNotConfigured(Exception):
    pass


class ConnectError(Exception):
    pass


def jellyfin_settings(db: Session) -> JellyfinSettings:
    return settings.get(db, JellyfinSettings)


def save(db: Session, value: JellyfinSettings) -> JellyfinSettings:
    settings.save(db, value)
    broker.publish("settings.updated", {"key": "jellyfin"}, audience="admin")
    return value


def connected(value: JellyfinSettings) -> bool:
    return bool(value.base and value.api_key)


def server_for(db: Session, value: JellyfinSettings | None = None, timeout: float = 20.0) -> JellyfinServer:
    value = value or jellyfin_settings(db)
    if not connected(value):
        raise JellyfinNotConfigured("Connect a Jellyfin server in Settings > Jellyfin")
    return JellyfinServer(value.base, value.api_key, timeout=timeout)


def public_settings(db: Session) -> dict[str, Any]:
    value = jellyfin_settings(db)
    owner = db.get(User, value.owner_user_id) if value.owner_user_id else None
    return {
        **value.model_dump(mode="json", exclude={"api_key"}),
        "connected": connected(value),
        "account": {"user_id": owner.id, "username": owner.jellyfin_username} if owner is not None and owner.jellyfin_user_id else None,
        "last_error": last_error,
        "scan": scanner.status.to_dict(),
    }


def _libraries(found: list[dict[str, str]], current: list[JellyfinLibrary], enable_new: bool) -> list[JellyfinLibrary]:
    known = {lib.id: lib for lib in current}
    return [JellyfinLibrary(id=f["id"], name=f["name"], type=f["type"], enabled=known[f["id"]].enabled if f["id"] in known else enable_new) for f in found]  # type: ignore[arg-type]


async def connect(url: str, *, username: str = "", password: str = "", api_key: str = "", acting_user_id: int | None = None, client_ip: str | None = None) -> dict[str, Any]:
    """Connect a server with an administrator's login (Mastarr makes its own API key) or an API key."""
    global last_error
    url = url.strip().rstrip("/")
    if not url:
        raise ConnectError("Enter the server's address")
    if not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    login = None
    try:
        if api_key:
            await JellyfinServer(url, api_key).system_info()
            key = api_key
        else:
            login = await JellyfinServer(url, device=device_id()).login(username, password, client_ip)
            if not login.is_admin:
                raise ConnectError("That Jellyfin account isn't an administrator")
            key = await JellyfinServer(url, login.token).create_api_key("Mastarr")
        info = await JellyfinServer(url).public_info()
        found = await JellyfinServer(url, key).libraries()
    except JellyfinAuthError as e:
        raise ConnectError("Jellyfin didn't accept that username and password" if not api_key else "Jellyfin didn't accept that API key") from e
    except JellyfinError as e:
        raise ConnectError(str(e)) from e

    def store(db: Session) -> dict[str, Any]:
        current = jellyfin_settings(db)
        value = current.model_copy(
            update={
                "url": url,
                "api_key": key,
                "name": str(info.get("ServerName") or ""),
                "server_id": (login.server_id if login else "") or str(info.get("Id") or ""),
                "libraries": _libraries(found, current.libraries if current.base == url else [], enable_new=True),
                "owner_user_id": acting_user_id if login else current.owner_user_id,
            }
        )
        save(db, value)
        if login and acting_user_id:
            # the admin's own Jellyfin account, so they can sign in with it too
            taken = db.query(User).filter(User.jellyfin_user_id == login.user_id, User.id != acting_user_id).first()
            user = db.get(User, acting_user_id)
            if user is not None and taken is None:
                user.jellyfin_user_id, user.jellyfin_username = login.user_id, login.username
        return public_settings(db)

    last_error = None
    return await db_call(store)


def disconnect(db: Session) -> None:
    value = jellyfin_settings(db)
    save(db, value.model_copy(update={"api_key": "", "name": "", "server_id": "", "owner_user_id": None, "libraries": []}))


async def sync_libraries() -> list[dict[str, Any]]:
    value = await db_call(jellyfin_settings)
    found = await (await db_call(lambda db: server_for(db, value))).libraries()

    def store(db: Session) -> list[dict[str, Any]]:
        current = jellyfin_settings(db)
        updated = save(db, current.model_copy(update={"libraries": _libraries(found, current.libraries, enable_new=False)}))
        return [lib.model_dump(mode="json") for lib in updated.libraries]

    return await db_call(store)


def set_library_enabled(db: Session, library_id: str, enabled: bool) -> list[dict[str, Any]]:
    value = jellyfin_settings(db)
    if not any(lib.id == library_id for lib in value.libraries):
        raise KeyError(library_id)
    updated = save(db, value.model_copy(update={"libraries": [lib.model_copy(update={"enabled": enabled}) if lib.id == library_id else lib for lib in value.libraries]}))
    return [lib.model_dump(mode="json") for lib in updated.libraries]


# -- availability scans -------------------------------------------------------------------------------------------------


async def run_scan(recent_only: bool) -> str:
    """JellyfinScanner.run (full or recently added) over the enabled libraries."""
    global last_error
    status = scanner.status
    if status.running:
        return "A Jellyfin scan is already running"
    value = await db_call(jellyfin_settings)
    libraries = [lib for lib in value.libraries if lib.enabled]
    if not connected(value) or not libraries:
        return "Jellyfin isn't set up"
    from mastarr.plex.scanner import tmdb_client

    owner = await db_call(lambda db: db.get(User, value.owner_user_id) if value.owner_user_id else None)
    scan = scanner.JellyfinScanner(JellyfinServer(value.base, value.api_key), await tmdb_client(), (owner.jellyfin_user_id or "") if owner else "")
    status.running, status.recent_only, status.started, status.finished = True, recent_only, datetime.now(UTC), None
    status.processed = status.failed = status.progress = status.total = 0
    status.last_error = None
    broker.publish("jellyfin.scan", status.to_dict(), audience="admin")
    try:
        for library in libraries:
            status.current_library = library.name
            log.info("Beginning to process %slibrary: %s", "recently added for " if recent_only else "", library.name)
            await (scan.scan_recent(library.id) if recent_only else scan.scan_library(library.id))
        last_error = None
        log.info("%s", "Recently Added Scan Complete" if recent_only else "Full Scan Complete")
        return f"{status.processed} titles processed, {status.failed} failed"
    except JellyfinError as e:
        last_error = status.last_error = str(e)
        log.error("Jellyfin scan interrupted: %s", e)
        raise
    finally:
        status.running, status.current_library, status.finished = False, None, datetime.now(UTC)
        broker.publish("jellyfin.scan", status.to_dict(), audience="admin")


async def recent_scan() -> None:
    await run_scan(True)


async def full_scan() -> None:
    await run_scan(False)


# -- Watch on Jellyfin ----------------------------------------------------------------------------------------------------


def web_url(value: JellyfinSettings, jellyfin_id: str | None) -> str | None:
    """A title's page in Jellyfin's web app, with Play on it."""
    base = (value.external_url or value.url).strip().rstrip("/")
    if not base or not jellyfin_id:
        return None
    server = f"&serverId={quote(value.server_id, safe='')}" if value.server_id else ""
    return f"{base}/web/index.html#!/details?id={quote(jellyfin_id, safe='')}{server}"


def title_web_url(db: Session, media_type: str, title_id: int) -> str | None:
    if media_type == "movie":
        tmdb = db.query(MovieMetadataRow.tmdb_id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieRow.id == title_id).scalar()
    else:
        tmdb = db.query(SeriesMetadataRow.tmdb_id).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id == title_id).scalar()
    if tmdb is None:
        return None
    jellyfin_id = db.query(MediaRow.jellyfin_id).filter_by(media_type=media_type, tmdb_id=tmdb).scalar()
    value = jellyfin_settings(db)
    return web_url(value, jellyfin_id) if connected(value) else None


# -- library refreshes after imports ----------------------------------------------------------------------------------------


def mapped(path: str, mappings: list[Any]) -> str:
    """A folder as Jellyfin sees it: the longest mapping whose source holds it (Radarr/Sonarr's Map Paths From/To)."""
    best = None
    for m in mappings:
        if (path_equals(m.source, path) or is_parent_path(m.source, path)) and (best is None or len(m.source) > len(best.source)):
            best = m
    if best is None:
        return path
    if path_equals(best.source, path):
        return best.target
    rest = get_relative_path(best.source, path)
    separator = "\\" if "\\" in best.target else "/"
    return best.target.rstrip("\\/") + separator + rest.replace("\\", separator).replace("/", separator)


def queue_update(db: Session, media_type: str, path: str | list[str]) -> None:
    """After an import, upgrade, rename or move: tell Jellyfin the title folders changed (if it's connected)."""
    value = jellyfin_settings(db)
    paths = [path] if isinstance(path, str) else list(path)
    if not value.update_library or not connected(value) or not paths:
        return
    try:
        commands.push(UPDATE_LIBRARY_COMMAND, {"media_type": media_type, "paths": paths}, trigger="system")
    except RuntimeError:  # the command queue isn't running (tests that import directly)
        log.debug("Not telling Jellyfin about %s: the command queue isn't running", ", ".join(paths))


async def update_library(body: dict[str, Any]) -> str:
    global last_error
    value = await db_call(jellyfin_settings)
    paths = [mapped(str(p), value.path_mappings) for p in body.get("paths") or [] if p]
    if not value.update_library or not connected(value) or not paths:
        return "Jellyfin library updates are off"
    try:
        await JellyfinServer(value.base, value.api_key).media_updated(paths)
    except JellyfinError as e:
        last_error = str(e)
        log.warning("Failed to update Jellyfin library for %s: %s", ", ".join(paths), e)
        raise
    last_error = None
    return f"Jellyfin is scanning {len(paths)} folder{'s' if len(paths) != 1 else ''}"



# -- registration and health ------------------------------------------------------------------------------------------------


def register() -> None:
    from mastarr import schedules

    scheduler.register(RECENT_SCAN_TASK, "Jellyfin recently added scan", schedules.interval("jellyfin_recent_scan"), recent_scan, live="Scanning what's new on Jellyfin")
    scheduler.register(FULL_SCAN_TASK, "Jellyfin full library scan", schedules.interval("jellyfin_full_scan"), full_scan, live="Scanning the Jellyfin library")
    commands.register(UPDATE_LIBRARY_COMMAND, "Update Jellyfin library", update_library, live="Updating the Jellyfin library")


@register_health
def jellyfin_check(db: Session) -> list[HealthResult]:
    """Connected but failing (the last scan or library update)."""
    if not connected(jellyfin_settings(db)):
        return []
    if last_error:
        return [HealthResult("JellyfinCheck", HealthType.ERROR, f"Jellyfin: {last_error}", "/settings/jellyfin")]
    return []
