"""Plex: linking the admin's account, choosing the server and libraries, availability scans, and the partial library
update after imports.

Ported from Seerr server/routes/settings/index.ts (the /plex, /plex/devices/servers, /plex/library and /plex/sync
routes), server/job/schedule.ts (the Plex jobs and their default intervals), and Radarr/Sonarr
Notifications/Plex/Server/{PlexServer,PlexServerService}.cs (UpdateLibrary: the title's folder in each section whose
location matches, through the path mapping, else in every section of that type).
"""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.commands import commands
from mastarr.core import crypto
from mastarr.core.paths import get_relative_path, is_parent_path, path_equals
from mastarr.health import HealthResult, HealthType
from mastarr.health import register as register_health
from mastarr.indexers.base import db_call
from mastarr.models import (
    MovieMetadataRow,
    MovieRow,
    RootFolderRow,
    SeriesMetadataRow,
    SeriesRow,
    User,
)
from mastarr.models.media import MediaRow
from mastarr.models.user import UserType
from mastarr.plex import plextv, scanner
from mastarr.plex.server import PlexServer, PlexServerError
from mastarr.realtime import broker
from mastarr.scheduler import scheduler
from mastarr.settings.sections import PlexLibrary, PlexSettings

log = logging.getLogger(__name__)

RECENT_SCAN_TASK = "plex_recently_added_scan"
FULL_SCAN_TASK = "plex_full_scan"
REFRESH_TOKEN_TASK = "plex_refresh_token"
UPDATE_LIBRARY_COMMAND = "plex_update_library"

# The scans' intervals are in Settings > Schedules (Seerr: recently added every 5 minutes, the full scan daily); the
# token ping stays daily.
REFRESH_TOKEN_INTERVAL = timedelta(days=1)

last_error: str | None = None


class PlexNotConfigured(Exception):
    pass


# -- settings and the linked account ----------------------------------------------------------------------------------


def plex_settings(db: Session) -> PlexSettings:
    """The Plex section, with a client identifier generated on first use (Seerr's settings.clientId)."""
    value = settings.get(db, PlexSettings)
    if not value.client_id:
        value = value.model_copy(update={"client_id": str(uuid.uuid4())})
        settings.save(db, value)
    return value


def save(db: Session, value: PlexSettings) -> PlexSettings:
    settings.save(db, value)
    broker.publish("settings.updated", {"key": "plex"}, audience="admin")
    return value


def owner(db: Session, value: PlexSettings | None = None) -> User | None:
    value = value or plex_settings(db)
    user = db.get(User, value.owner_user_id) if value.owner_user_id else None
    return user if user is not None and user.plex_token else None


def owner_token(db: Session, value: PlexSettings | None = None) -> str | None:
    user = owner(db, value)
    return crypto.decrypt(user.plex_token) if user is not None else None


PLEX_WEB = "https://app.plex.tv/desktop/#!/server/{machine}/details?key=%2Flibrary%2Fmetadata%2F{rating_key}"


def web_url(machine_id: str, rating_key: str | None) -> str | None:
    """A title's page on Plex Web (Mastarr's addition: Watch on Plex). Plex has no link that starts playback, so it
    opens the title, with Play a click away."""
    if not machine_id or not rating_key:
        return None
    return PLEX_WEB.format(machine=quote(machine_id, safe=""), rating_key=quote(str(rating_key), safe=""))


def title_web_url(db: Session, media_type: str, title_id: int) -> str | None:
    """Watch on Plex for a library movie or series: None until Plex has it (or while Plex isn't set up)."""
    if media_type == "movie":
        tmdb = db.query(MovieMetadataRow.tmdb_id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieRow.id == title_id).scalar()
    else:
        tmdb = db.query(SeriesMetadataRow.tmdb_id).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id == title_id).scalar()
    if tmdb is None:
        return None
    rating_key = db.query(MediaRow.rating_key).filter_by(media_type=media_type, tmdb_id=tmdb).scalar()
    return web_url(plex_settings(db).machine_id, rating_key)


def server_for(db: Session, value: PlexSettings | None = None, timeout: float = 20.0) -> PlexServer:
    value = value or plex_settings(db)
    token = owner_token(db, value)
    if not value.url:
        raise PlexNotConfigured("Choose a Plex server in Settings > Plex")
    if not token:
        raise PlexNotConfigured("Link a Plex account in Settings > Plex")
    return PlexServer(value.url, token, value.client_id, timeout=timeout)


def public_settings(db: Session) -> dict[str, Any]:
    value = plex_settings(db)
    user = owner(db, value)
    return {
        **value.model_dump(mode="json", exclude={"client_id"}),
        "url": value.url,
        "account": {"user_id": user.id, "username": user.plex_username, "email": user.email, "avatar": user.avatar} if user is not None else None,
        "last_error": last_error,
        "scan": scanner.status.to_dict(),
    }


@dataclass
class PendingPin:
    user_id: int
    created: datetime


_pins: dict[int, PendingPin] = {}
PIN_LIFETIME = timedelta(minutes=30)


async def start_link(user_id: int, forward_url: str | None = None) -> dict[str, Any]:
    client_id = await db_call(lambda db: plex_settings(db).client_id)
    pin = await plextv.create_pin(client_id, forward_url)
    now = datetime.now(UTC)
    for key in [k for k, p in _pins.items() if now - p.created > PIN_LIFETIME]:
        _pins.pop(key, None)
    _pins[pin.id] = PendingPin(user_id, now)
    return {"id": pin.id, "code": pin.code, "auth_url": pin.auth_url}


class LinkError(Exception):
    pass


async def poll_link(user_id: int, pin_id: int) -> dict[str, Any]:
    """One poll of the admin's sign-in. When plex.tv hands over the token, the account is linked to that admin."""
    pending = _pins.get(pin_id)
    if pending is None or pending.user_id != user_id:
        raise LinkError("This Plex sign-in has expired. Start again.")
    client_id = await db_call(lambda db: plex_settings(db).client_id)
    pin = await plextv.check_pin(client_id, pin_id)
    if pin.expired:
        _pins.pop(pin_id, None)
        raise LinkError("The Plex PIN expired before sign-in finished. Start again.")
    if not pin.auth_token:
        return {"linked": False}
    _pins.pop(pin_id, None)
    account = await plextv.get_user(client_id, pin.auth_token)

    def link(db: Session) -> dict[str, Any]:
        taken = db.query(User).filter(User.plex_id == account.id, User.id != user_id).first()
        if taken is not None:
            raise LinkError(f"That Plex account is already linked to {taken.name}.")
        user = db.get(User, user_id)
        assert user is not None
        user.plex_id, user.plex_username, user.plex_token = account.id, account.username, crypto.encrypt(account.auth_token)
        user.email = user.email or account.email
        user.avatar = account.thumb or user.avatar
        value = plex_settings(db)
        save(db, value.model_copy(update={"owner_user_id": user.id}))
        log.info("Linked Plex account %s to %s", account.username, user.name)
        return {"linked": True, "username": account.username}

    return await db_call(link)


def unlink(db: Session) -> None:
    value = plex_settings(db)
    user = db.get(User, value.owner_user_id) if value.owner_user_id else None
    if user is not None and user.user_type == UserType.LOCAL:
        user.plex_id = user.plex_username = user.plex_token = None
    save(db, value.model_copy(update={"owner_user_id": None}))


# -- servers and libraries ----------------------------------------------------------------------------------------------


async def servers() -> list[dict[str, Any]]:
    """GET /plex/devices/servers: the account's own servers, each connection tested (5 second timeout)."""
    value, token = await db_call(lambda db: (plex_settings(db), owner_token(db)))
    if not token:
        raise PlexNotConfigured("Link a Plex account first")
    devices = [d for d in await plextv.get_devices(value.client_id, token) if "server" in d.provides and d.owned]
    out = []
    for device in devices:
        connections = plextv.with_direct_connections(device)

        async def test(c: plextv.PlexConnection, device_token: str | None = device.access_token) -> dict[str, Any]:
            url = f"{c.protocol}://{c.address}:{c.port}"
            try:
                await PlexServer(url, device_token or token, value.client_id, timeout=5.0).status()
                c.status, c.message = 200, "OK"
            except PlexServerError as e:
                c.status, c.message = 500, str(e).split(":")[0]
            return {**c.to_dict(), "url": url}

        tested = await asyncio.gather(*(test(c) for c in connections))
        out.append({"name": device.name, "client_identifier": device.client_identifier, "connections": tested})
    return out


def _libraries(sections: list[Any], current: list[PlexLibrary]) -> list[PlexLibrary]:
    """syncLibraries: movie and show sections with a metadata agent, keeping each one's enabled flag and last scan."""
    known = {lib.id: lib for lib in current}
    return [
        PlexLibrary(id=s.id, name=s.title, type=s.type, enabled=known[s.id].enabled if s.id in known else False, last_scan=known[s.id].last_scan if s.id in known else None)
        for s in sections
        if s.type in ("movie", "show") and s.agent != "com.plexapp.agents.none"
    ]


async def select_server(server_url: str | None = None, url_override: str | None = None) -> dict[str, Any]:
    """POST /settings/plex: test the connection, then keep the server's name and machine id and refresh its libraries."""

    def updated(db: Session) -> PlexSettings:
        value = plex_settings(db)
        changes: dict[str, Any] = {}
        if server_url is not None:
            changes["server_url"] = server_url.strip()
        if url_override is not None:
            changes["url_override"] = url_override.strip()
        return value.model_copy(update=changes)

    value = await db_call(updated)
    plex = await db_call(lambda db: server_for(db, value))
    info = await plex.status()
    sections = await plex.sections()

    def keep(db: Session) -> dict[str, Any]:
        current = plex_settings(db)
        save(db, value.model_copy(update={"machine_id": info["machine_id"], "name": info["name"], "libraries": _libraries(sections, current.libraries)}))
        return public_settings(db)

    global last_error
    last_error = None
    return await db_call(keep)


async def sync_libraries() -> list[dict[str, Any]]:
    plex = await db_call(server_for)
    sections = await plex.sections()

    def keep(db: Session) -> list[dict[str, Any]]:
        value = plex_settings(db)
        libraries = _libraries(sections, value.libraries)
        save(db, value.model_copy(update={"libraries": libraries}))
        return [lib.model_dump(mode="json") for lib in libraries]

    return await db_call(keep)


def set_library_enabled(db: Session, library_id: str, enabled: bool) -> list[dict[str, Any]]:
    value = plex_settings(db)
    if not any(lib.id == library_id for lib in value.libraries):
        raise KeyError(library_id)
    libraries = [lib.model_copy(update={"enabled": enabled}) if lib.id == library_id else lib for lib in value.libraries]
    save(db, value.model_copy(update={"libraries": libraries}))
    return [lib.model_dump(mode="json") for lib in libraries]


# -- availability scans -------------------------------------------------------------------------------------------------


async def run_scan(recent_only: bool) -> str:
    """PlexScanner.run (full or recently added) over the enabled libraries."""
    global last_error
    status = scanner.status
    if status.running:
        return "A Plex scan is already running"
    value = await db_call(plex_settings)
    libraries = [lib for lib in value.libraries if lib.enabled]
    if not value.url or not libraries:
        return "Plex isn't set up"
    try:
        plex = await db_call(lambda db: server_for(db, value))
    except PlexNotConfigured as e:
        return str(e)
    tmdb = await scanner.tmdb_client()
    scan = scanner.PlexScanner(plex, tmdb, recent_only)
    status.running, status.recent_only, status.started, status.finished = True, recent_only, datetime.now(UTC), None
    status.processed = status.failed = status.progress = status.total = 0
    status.last_error = None
    broker.publish("plex.scan", status.to_dict(), audience="admin")
    try:
        for library in libraries:
            status.current_library = library.name
            log.info("Beginning to process %slibrary: %s", "recently added for " if recent_only else "", library.name)
            if recent_only:
                await scan.scan_recent(library.id, library.type, library.last_scan)
                stamp = datetime.now(UTC)

                def mark(db: Session, library_id: str = library.id, when: datetime = stamp) -> None:
                    current = plex_settings(db)
                    save(db, current.model_copy(update={"libraries": [lib.model_copy(update={"last_scan": when}) if lib.id == library_id else lib for lib in current.libraries]}))

                await db_call(mark)
            else:
                await scan.scan_library(library.id)
        last_error = None
        log.info("%s", "Recently Added Scan Complete" if recent_only else "Full Scan Complete")
        return f"{status.processed} titles processed, {status.failed} failed"
    except PlexServerError as e:
        last_error = status.last_error = str(e)
        log.error("Plex scan interrupted: %s", e)
        raise
    finally:
        status.running, status.current_library, status.finished = False, None, datetime.now(UTC)
        broker.publish("plex.scan", status.to_dict(), audience="admin")


async def recent_scan() -> None:
    await run_scan(True)


async def full_scan() -> None:
    await run_scan(False)


async def refresh_token() -> None:
    value, token = await db_call(lambda db: (plex_settings(db), owner_token(db)))
    if token:
        await plextv.ping(value.client_id, token)


# -- partial library updates after imports (Radarr/Sonarr's Plex Media Server connection) ------------------------------


def _mapped(root_folder: str, mappings: list[Any]) -> str:
    """`MapTo + (rootFolder - MapFrom)` for the mapping whose source holds the root folder (the longest one)."""
    best = None
    for m in mappings:
        if (path_equals(m.source, root_folder) or is_parent_path(m.source, root_folder)) and (best is None or len(m.source) > len(best.source)):
            best = m
    if best is None:
        return root_folder
    if path_equals(best.source, root_folder):
        return best.target
    rest = get_relative_path(best.source, root_folder)
    separator = "\\" if "\\" in best.target else "/"
    return best.target.rstrip("\\/") + separator + rest.replace("\\", separator).replace("/", separator)


def _best_root(db: Session, path: str, media_type: str) -> str | None:
    roots = [r.path for r in db.query(RootFolderRow).filter_by(media_type=media_type) if path_equals(r.path, path) or is_parent_path(r.path, path)]
    return max(roots, key=len) if roots else None


def update_targets(db: Session, media_type: str, path: str, sections: list[Any], mappings: list[Any]) -> list[tuple[str, str]]:
    """UpdateSections: (section id, path to scan) for a title folder."""
    kind = "movie" if media_type == "movie" else "show"
    typed = [s for s in sections if s.type == kind]
    root = _best_root(db, path, media_type) or os.path.dirname(path.rstrip("\\/"))
    relative = get_relative_path(root, path)
    mapped_root = _mapped(root, mappings)

    def target(location: str) -> str:
        separator = "\\" if "\\" in location else "/"
        return f"{location.rstrip(separator)}{separator}{relative.replace(chr(92), separator).replace('/', separator)}"

    # Try to update every matching section location before falling back to updating all section locations
    # (each section once: Sonarr stops at a section's first matching location).
    matched = [(s.id, target(next(loc for loc in s.locations if path_equals(loc, mapped_root)))) for s in typed if any(path_equals(loc, mapped_root) for loc in s.locations)]
    if matched:
        return matched
    return [(s.id, target(loc)) for s in typed for loc in s.locations]


def queue_update(db: Session, media_type: str, path: str | list[str]) -> None:
    """After an import, upgrade, rename or move: queue a partial Plex scan of the title folders (if Plex is set up).
    Several folders go in one update, which reads the sections once (Radarr's PlexServer.ProcessQueue batch)."""
    value = settings.get(db, PlexSettings)
    paths = [path] if isinstance(path, str) else list(path)
    if not value.update_library or not value.url or not value.owner_user_id or not paths:
        return
    body: dict[str, Any] = {"media_type": media_type, "path": paths[0]} if len(paths) == 1 else {"media_type": media_type, "paths": paths}
    try:
        commands.push(UPDATE_LIBRARY_COMMAND, body, trigger="system")
    except RuntimeError:  # the command queue isn't running (tests that import directly)
        log.debug("Not asking Plex to scan %s: the command queue isn't running", ", ".join(paths))


async def update_library(body: dict[str, Any]) -> str:
    """PlexServerService.UpdateLibrary: the sections once, then each title folder (UpdateSections)."""
    global last_error
    media_type = str(body.get("media_type") or "movie")
    paths = [str(p) for p in body.get("paths") or [body.get("path")] if p]
    value = await db_call(plex_settings)
    if not value.update_library or not value.url or not paths:
        return "Plex library updates are off"
    scanned = 0
    try:
        plex = await db_call(lambda db: server_for(db, value))
        sections = await plex.sections()
        for path in paths:
            targets = await db_call(lambda db, p=path: update_targets(db, media_type, p, sections, value.path_mappings))
            for section_id, target in targets:
                log.info("Asking Plex to scan %s", target)
                await plex.refresh(section_id, target)
                scanned += 1
    except PlexNotConfigured as e:
        return str(e)
    except PlexServerError as e:
        last_error = str(e)
        log.warning("Failed to update Plex library for %s: %s", ", ".join(paths), e)
        raise
    last_error = None
    return f"Plex is scanning {scanned} folder{'s' if scanned != 1 else ''}"


# -- registration and health --------------------------------------------------------------------------------------------


def register() -> None:
    from mastarr import schedules

    scheduler.register(RECENT_SCAN_TASK, "Plex recently added scan", schedules.interval("plex_recent_scan"), recent_scan, live="Scanning what's new on Plex")
    scheduler.register(FULL_SCAN_TASK, "Plex full library scan", schedules.interval("plex_full_scan"), full_scan, live="Scanning the Plex library")
    scheduler.register(REFRESH_TOKEN_TASK, "Plex refresh token", REFRESH_TOKEN_INTERVAL, refresh_token, live=False)
    commands.register(UPDATE_LIBRARY_COMMAND, "Update Plex library", update_library, live="Updating the Plex library")


@register_health
def plex_check(db: Session) -> list[HealthResult]:
    """Spec: health checks for Plex. Configured but failing (the last scan, update or connection test)."""
    value = settings.get(db, PlexSettings)
    if not value.url:
        return []
    if not owner(db, value):
        return [HealthResult("PlexCheck", HealthType.WARNING, "No Plex account is linked, so availability scans and library updates are off.", "/settings/plex")]
    if last_error:
        return [HealthResult("PlexCheck", HealthType.ERROR, f"Plex Media Server: {last_error}", "/settings/plex")]
    return []
