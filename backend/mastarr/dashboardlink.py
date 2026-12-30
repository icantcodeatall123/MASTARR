"""Dashboard link (Mastarr's addition, the owner's brief): the owner's dashboard adds titles to Mastarr through their
Supabase, used as a mailbox. Mastarr stays on the LAN and only calls out; nothing reaches it from the dashboard.

Every minute (the `dashboard_link` task) Mastarr publishes each media type's library (sorted TMDB ids, the quality
profiles' ids and names, the default profile) when it changed since the last push, then takes up to ten queued adds,
adds each through the movie and series services and reports back. Calls go to four Postgres functions, each a
`POST {supabase_url}/rest/v1/rpc/<function>` in the `dashboard` schema with the anon key and the sync token, a role
that may run only those functions.

What comes back is untrusted (the dashboard could be compromised): every field of a row is checked, a row can only
add a title, and a title already in the library is reported done and left alone. A taken row is leased for ten
minutes and returns if it isn't finished, so adding is idempotent. Only TMDB ids, media types and profile ids and
names leave Mastarr.

Failures: a network error, a timeout or an error status ends the run and backs off 1, 2, 4, 8 minutes (at most 10);
401/403 stops all calls until the settings change (or the link is switched off and on, or a Test with the saved
settings passes) and raises a health warning, as does a sync token within 14 days of its expiry. The anon key and
the token are Secret settings and never appear in logs or messages.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy.orm import Session

from mastarr import health, library_cache, settings
from mastarr.commands import commands
from mastarr.core import tls
from mastarr.health import HealthResult, HealthType
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import (
    MovieMetadataRow,
    MovieRow,
    QualityProfileRow,
    RootFolderRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.movies import service as movies
from mastarr.settings.sections import DashboardLinkSettings, RequestSettings
from mastarr.tv import service as tv_service

log = logging.getLogger(__name__)

TASK = "dashboard_link"
LINK = "/settings/dashboard-link"
TIMEOUT = 10  # seconds a call may take
TAKE_LIMIT = 10  # rows a take returns at most (the contract's)
MAX_TMDB_ID = 2**31 - 1
ERROR_LENGTH = 199
EXPIRY_WARNING = timedelta(days=14)
MEDIA_TYPES = ("movie", "tv")
TYPE_NAMES = {"movie": "movie", "tv": "TV"}

# Tests replace this with httpx.MockTransport.
transport: httpx.AsyncBaseTransport | None = None


class LinkError(Exception):
    """A call that failed: the message is plain words, never a secret."""


class Rejected(LinkError):
    """401 or 403: the token was refused."""


@dataclass
class _State:
    settings_key: str = ""  # a digest of the settings in use: new settings start afresh
    generation: int | None = None  # the library generation last published in full
    pushed: dict[str, str] = field(default_factory=dict)  # media type -> digest of its last successful push
    rejected: str | None = None  # the settings_key the token was refused under: no calls until it changes
    failures: int = 0
    retry_at: float = 0.0  # time.monotonic() before which runs are skipped (backing off)
    last_success: datetime | None = None
    last_error: str | None = None


state = _State()


def reset() -> None:
    """Tests: forget everything."""
    global state
    state = _State()


def ready(config: DashboardLinkSettings) -> bool:
    return config.enabled and bool(config.supabase_url and config.anon_key and config.sync_token)


def _settings_key(config: DashboardLinkSettings) -> str:
    return hashlib.sha256(f"{config.supabase_url}\n{config.anon_key}\n{config.sync_token}".encode()).hexdigest()


def token_expiry(token: str) -> datetime | None:
    """The JWT payload's `exp`, read without verifying the token (Supabase does that)."""
    try:
        payload = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        exp = data.get("exp") if isinstance(data, dict) else None
        if isinstance(exp, bool) or not isinstance(exp, int | float):
            return None
        return datetime.fromtimestamp(exp, UTC)
    except (IndexError, ValueError, OverflowError, OSError):
        return None


# -- calls ----------------------------------------------------------------------------------------------------------


async def call(config: DashboardLinkSettings, function: str, body: dict[str, Any]) -> Any:
    """One of the four functions. Any 2xx is success; its JSON (or None) comes back."""
    url = f"{config.supabase_url}/rest/v1/rpc/{function}"
    headers = {
        "apikey": config.anon_key,
        "Authorization": f"Bearer {config.sync_token}",
        "Content-Type": "application/json",
        "Content-Profile": "dashboard",
    }
    async with httpx.AsyncClient(transport=transport, verify=tls.ssl_context(), timeout=TIMEOUT) as client:
        try:
            response = await client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as e:
            raise LinkError(f"Supabase didn't answer within {TIMEOUT} seconds") from e
        except httpx.HTTPError as e:
            raise LinkError(f"Couldn't reach Supabase ({type(e).__name__})") from e
    if response.status_code in (401, 403):
        raise Rejected(f"Supabase rejected the sync token ({response.status_code})")
    if not 200 <= response.status_code < 300:
        raise LinkError(f"Supabase answered {response.status_code} to {function}")
    if not response.content:
        return None
    try:
        return response.json()
    except ValueError as e:
        raise LinkError(f"Supabase's answer to {function} wasn't JSON") from e


async def ping(config: DashboardLinkSettings) -> None:
    """Settings > Dashboard Link's Test."""
    await call(config, "mastarr_ping", {})


# -- publishing the library -----------------------------------------------------------------------------------------


def _snapshot(db: Session, media_type: str) -> dict[str, Any]:
    if media_type == "movie":
        query = db.query(MovieMetadataRow.tmdb_id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        default = settings.get(db, RequestSettings).movie_profile_id
    else:
        query = db.query(SeriesMetadataRow.tmdb_id).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        default = settings.get(db, RequestSettings).tv_profile_id
    tmdb_ids = sorted({tmdb_id for (tmdb_id,) in query})
    profiles = [{"id": p.id, "name": p.name} for p in db.query(QualityProfileRow).filter_by(media_type=media_type).order_by(QualityProfileRow.id)]
    ids = {p["id"] for p in profiles}
    if default not in ids:
        default = profiles[0]["id"] if profiles else 0
    return {"media_type": media_type, "tmdb_ids": tmdb_ids, "profiles": profiles, "default_profile_id": default}


def _digest(payload: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


async def _publish(config: DashboardLinkSettings) -> None:
    """Each type's snapshot, when it differs from the last one pushed; nothing at all while the library is unchanged."""
    generation = library_cache.generation()
    if generation == state.generation and all(t in state.pushed for t in MEDIA_TYPES):
        return
    snapshots = await db_call(lambda db: [_snapshot(db, t) for t in MEDIA_TYPES])
    for payload in snapshots:
        digest = _digest(payload)
        if state.pushed.get(payload["media_type"]) == digest:
            continue
        await call(config, "mastarr_push_library", payload)
        state.pushed[payload["media_type"]] = digest
    state.generation = generation


# -- adds -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Add:
    id: str
    media_type: str
    tmdb_id: int
    profile_id: int


def _short(message: str) -> str:
    message = " ".join(message.split())
    return message if len(message) <= ERROR_LENGTH else message[: ERROR_LENGTH - 1] + "…"


def _row_id(row: Any) -> str | None:
    value = row.get("id") if isinstance(row, dict) else None
    if not isinstance(value, str):
        return None
    try:
        return str(uuid.UUID(value))
    except ValueError:
        return None


def _whole(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse(row: Any) -> tuple[Add | None, str | None]:
    """A taken row as an Add, or why it isn't one (None and None: not even an id to report back to)."""
    row_id = _row_id(row)
    if row_id is None:
        return None, None
    media_type = row.get("media_type")
    if media_type not in MEDIA_TYPES:
        return None, "Media type must be movie or tv"
    tmdb_id = _whole(row.get("tmdb_id"))
    if tmdb_id is None or not 1 <= tmdb_id <= MAX_TMDB_ID:
        return None, "TMDB id must be a whole number from 1 to 2147483647"
    profile_id = _whole(row.get("profile_id"))
    if profile_id is None:
        return None, "Quality profile id must be a whole number"
    return Add(row_id, media_type, tmdb_id, profile_id), None


def _library_title(db: Session, media_type: str, tmdb_id: int) -> int | None:
    if media_type == "movie":
        row = db.query(MovieRow.id).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id == tmdb_id).first()
    else:
        row = db.query(SeriesRow.id).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesMetadataRow.tmdb_id == tmdb_id).first()
    return row[0] if row else None


def _check(db: Session, add: Add) -> tuple[bool, str | None]:
    """(already in the library, why it can't be added)."""
    profile = db.get(QualityProfileRow, add.profile_id)
    if profile is None:
        return False, f"Quality profile {add.profile_id} doesn't exist"
    if profile.media_type != add.media_type:
        return False, f"Quality profile {add.profile_id} is not a {TYPE_NAMES[add.media_type]} profile"
    return _library_title(db, add.media_type, add.tmdb_id) is not None, None


def _root_folder(db: Session, media_type: str) -> str | None:
    config = settings.get(db, RequestSettings)
    root = config.movie_root_folder if media_type == "movie" else config.tv_root_folder
    if root:
        return root
    first = db.query(RootFolderRow).filter_by(media_type=media_type).order_by(RootFolderRow.id).first()
    return first.path if first is not None else None


def _insert(db: Session, add: Add) -> tuple[int | None, str | None]:
    """(the new title's id, or why it wasn't added); (None, None) when it arrived in the library meanwhile."""
    if _library_title(db, add.media_type, add.tmdb_id) is not None:
        return None, None
    root = _root_folder(db, add.media_type)
    if not root:
        return None, f"There's no {TYPE_NAMES[add.media_type]} root folder in Mastarr"
    try:
        if add.media_type == "movie":
            row: Any = movies.add_movie(db, add.tmdb_id, add.profile_id, root, monitored=True, minimum_availability="released", search_for_movie=True)
        else:
            row = tv_service.add_series(
                db, add.tmdb_id, add.profile_id, root, monitored=True, monitor="all", series_type="standard", season_folder=True, search_for_missing_episodes=True
            )
    except (movies.MovieValidationError, tv_service.SeriesValidationError) as e:
        return None, "; ".join(err.get("message", "") for err in e.errors) or "Mastarr refused it"
    return row.id, None


async def add_title(add: Add) -> str | None:
    """Add one title (or find it there already). None when it's in the library now, else why not."""
    existing, error = await db_call(lambda db: _check(db, add))
    if error or existing:
        return error
    try:
        tmdb = await metadata_service.client()
        country = await db_call(metadata_service.certification_country)
        await lookup.fetch(tmdb, add.media_type, add.tmdb_id, country, full=True)
    except TmdbNotFoundError:
        return f"TMDB has no {TYPE_NAMES[add.media_type]} with id {add.tmdb_id}"
    except TmdbError as e:
        return f"TMDB: {e}"
    title_id, error = await db_call(lambda db: _insert(db, add))
    if title_id is not None:
        if add.media_type == "movie":
            commands.push("refresh_movie", {"movie_ids": [title_id]}, trigger="system")
        else:
            commands.push("refresh_series", {"series_ids": [title_id]}, trigger="system")
    return error


async def _finish(config: DashboardLinkSettings, row_id: str, error: str | None) -> None:
    await call(config, "mastarr_finish_add", {"id": row_id, "ok": error is None, "error": None if error is None else _short(error)})


async def _take(config: DashboardLinkSettings) -> None:
    rows = await call(config, "mastarr_take_adds", {})
    if rows is None:
        return
    if not isinstance(rows, list):
        raise LinkError("Supabase's answer to mastarr_take_adds wasn't a list")
    for row in rows[:TAKE_LIMIT]:
        add, error = parse(row)
        if add is None:
            row_id = _row_id(row)
            if row_id is None:
                log.warning("Dashboard link: skipped a queued add without a valid id")
                continue
            log.info("Dashboard link: add %s refused: %s", row_id, error)
            await _finish(config, row_id, error)
            continue
        try:
            error = await add_title(add)
        except Exception:  # an unexpected failure still gets reported back, in plain words
            log.exception("Dashboard link: adding %s %s failed", add.media_type, add.tmdb_id)
            error = "Mastarr couldn't add it (unexpected error)"
        log.info("Dashboard link: %s %s %s", "movie" if add.media_type == "movie" else "series", add.tmdb_id, "added" if error is None else f"failed: {error}")
        await _finish(config, add.id, error)


# -- the task ---------------------------------------------------------------------------------------------------------


def _backoff_minutes(failures: int) -> int:
    return min(2 ** (failures - 1), 10)


async def run() -> None:
    """The `dashboard_link` task: publish if changed, then take and add."""
    config = await db_call(lambda db: settings.get(db, DashboardLinkSettings))
    if not ready(config):
        if state.rejected or state.failures:
            reset()
        return
    key = _settings_key(config)
    if key != state.settings_key:
        reset()
        state.settings_key = key
    if state.rejected == key or time.monotonic() < state.retry_at:
        return
    try:
        await _publish(config)
        await _take(config)
    except Rejected as e:
        state.rejected = key
        state.last_error = str(e)
        log.warning("Dashboard link: %s; stopped until its settings change", e)
        await asyncio.to_thread(health.run_checks)
        return
    except LinkError as e:
        state.failures += 1
        minutes = _backoff_minutes(state.failures)
        state.retry_at = time.monotonic() + minutes * 60
        if state.failures == 1:
            log.warning("Dashboard link: %s; trying again in %s minute%s", e, minutes, "" if minutes == 1 else "s")
        state.last_error = str(e)
        return
    if state.failures:
        log.info("Dashboard link: Supabase answers again")
    state.failures = 0
    state.retry_at = 0.0
    state.last_error = None
    state.last_success = datetime.now(UTC)


def accepted(config: DashboardLinkSettings) -> None:
    """A Test with the saved settings passed: calls start again after a rejection."""
    if state.rejected == _settings_key(config):
        state.rejected = None
        state.failures = 0
        state.retry_at = 0.0
        state.last_error = None


def status(config: DashboardLinkSettings) -> dict[str, Any]:
    """Settings > Dashboard Link's status line."""
    expires = token_expiry(config.sync_token) if config.sync_token else None
    key = _settings_key(config)
    if not ready(config):
        current = "off"
    elif state.rejected == key:
        current = "rejected"
    elif state.failures:
        current = "backing_off"
    elif state.last_success is not None and state.settings_key == key:
        current = "connected"
    else:
        current = "waiting"
    retry = max(0, round(state.retry_at - time.monotonic())) if current == "backing_off" else None
    return {
        "state": current,
        "token_expires": expires.isoformat() if expires else None,
        "last_success": state.last_success.isoformat() if state.last_success and state.settings_key == key else None,
        "last_error": state.last_error if current in ("rejected", "backing_off") else None,
        "retry_in": retry,
    }


@health.register
def dashboard_link_check(db: Session) -> list[HealthResult]:
    config = settings.get(db, DashboardLinkSettings)
    if not config.enabled or not config.sync_token:
        return []
    results = []
    if state.rejected and state.rejected == _settings_key(config):
        results.append(HealthResult("DashboardLinkCheck", HealthType.WARNING, "Dashboard link: token rejected", LINK))
    expires = token_expiry(config.sync_token)
    if expires is not None:
        now = datetime.now(UTC)
        if expires <= now:
            results.append(HealthResult("DashboardLinkExpiryCheck", HealthType.WARNING, f"Dashboard link: the sync token expired on {expires:%Y-%m-%d}", LINK))
        elif expires - now <= EXPIRY_WARNING:
            results.append(HealthResult("DashboardLinkExpiryCheck", HealthType.WARNING, f"Dashboard link: the sync token expires on {expires:%Y-%m-%d}", LINK))
    return results
