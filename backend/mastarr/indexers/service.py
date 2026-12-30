"""Indexer service: definitions, search dispatch, testing and health checks.

Follows Radarr src/NzbDrone.Core/Indexers/IndexerFactory.cs (enabled/blocked filtering),
IndexerSearch/ReleaseSearchService.Dispatch (all indexers queried in parallel) and
HealthCheck/Checks/Indexer*Check.cs. Identical searches are cached briefly per indexer and releases
are kept by GUID so a grab can only fetch a URL that a search returned (Radarr ReleaseController
keeps its search results the same way).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy.orm import Session

from mastarr import health, live, settings as app_settings
from mastarr.db import utcnow
from mastarr.health import HealthResult, HealthType
from mastarr.indexers import status
from mastarr.indexers.base import Indexer, IndexerDefinition, db_call
from mastarr.indexers.cardigann import settings as cardigann_settings
from mastarr.indexers.cardigann.indexer import Cardigann
from mastarr.indexers.release import ReleaseInfo
from mastarr.indexers.settings import TorrentIndexerSettings
from mastarr.indexers.torrentleech import TorrentLeech
from mastarr.indexers.torznab import Torznab
from mastarr.models import IndexerRow
from mastarr.settings.secrets import decrypt_model, encrypt_model, merge_model, public_model
from mastarr.settings.sections import GeneralSettings

log = logging.getLogger(__name__)

IMPLEMENTATIONS: dict[str, type[Indexer]] = {"TorrentLeech": TorrentLeech, "Torznab": Torznab, "Cardigann": Cardigann}

MAX_CONCURRENT_INDEXERS = 4
SEARCH_CACHE_TTL = 120.0  # seconds an identical query is answered from memory
RELEASE_CACHE_TTL = 30 * 60.0  # ReleaseController keeps search results for 30 minutes


class UnknownImplementationError(ValueError):
    pass


# -- settings encryption ---------------------------------------------------------------------------


def settings_model(implementation: str, data: dict[str, Any] | None = None) -> type[TorrentIndexerSettings]:
    """The settings model; a Cardigann indexer's depends on its definition (`definition_file` in the settings).
    Raises ValueError (UnknownImplementationError, DefinitionError) when there is none."""
    if implementation == "Cardigann":
        definition_file = (data or {}).get("definition_file")
        if not definition_file:
            raise UnknownImplementationError("A Cardigann indexer needs a definition")
        return cardigann_settings.settings_model(str(definition_file))
    try:
        return IMPLEMENTATIONS[implementation].settings_model
    except KeyError as e:
        raise UnknownImplementationError(f"Unknown indexer implementation: {implementation}") from e


def decrypt_settings(implementation: str, stored: dict[str, Any]) -> TorrentIndexerSettings:
    return decrypt_model(settings_model(implementation, stored), stored)


def encrypt_settings(value: TorrentIndexerSettings) -> dict[str, Any]:
    return encrypt_model(value)


def public_settings(value: TorrentIndexerSettings) -> dict[str, Any]:
    return public_model(value)


def merge_settings(implementation: str, current: dict[str, Any] | None, payload: dict[str, Any]) -> TorrentIndexerSettings:
    """Validate an update; a masked secret means "keep the stored value"."""
    return merge_model(settings_model(implementation, {**(current or {}), **payload}), current, payload)


# -- definitions ------------------------------------------------------------------------------------


def to_definition(row: IndexerRow) -> IndexerDefinition:
    return IndexerDefinition(
        id=row.id,
        name=row.name,
        implementation=row.implementation,
        settings=decrypt_settings(row.implementation, row.settings),
        enable=row.enable,
        enable_rss=row.enable_rss,
        enable_automatic_search=row.enable_automatic_search,
        enable_interactive_search=row.enable_interactive_search,
        priority=row.priority,
        tags=tuple(row.tags or ()),
    )


def build(definition: IndexerDefinition, timezone: str = "UTC") -> Indexer:
    cls = IMPLEMENTATIONS.get(definition.implementation)
    if cls is None:
        raise UnknownImplementationError(f"Unknown indexer implementation: {definition.implementation}")
    if cls is TorrentLeech:
        return TorrentLeech(definition, timezone=timezone)
    if cls is Cardigann:
        return Cardigann(definition, timezone=timezone)
    return cls(definition)


def is_available(row: IndexerRow) -> bool:
    """ProviderFactory.GetAvailableProviders: enabled for at least one use."""
    return row.enable and (row.enable_rss or row.enable_automatic_search or row.enable_interactive_search)


def load_definitions(db: Session, purpose: str | None = None, filter_blocked: bool = True) -> tuple[list[IndexerDefinition], str]:
    """IndexerFactory.RssEnabled / AutomaticSearchEnabled / InteractiveSearchEnabled."""
    rows = [r for r in db.query(IndexerRow).order_by(IndexerRow.priority, IndexerRow.name).all() if is_available(r)]
    if purpose == "rss":
        rows = [r for r in rows if r.enable_rss]
    elif purpose == "automatic":
        rows = [r for r in rows if r.enable_automatic_search]
    elif purpose == "interactive":
        rows = [r for r in rows if r.enable_interactive_search]
    if filter_blocked:
        blocked = {s.provider_id: s for s in status.get_blocked_providers(db)}
        for r in rows:
            if r.id in blocked:
                log.debug("Temporarily ignoring indexer %s till %s due to recent failures.", r.name, blocked[r.id].disabled_till)
        rows = [r for r in rows if r.id not in blocked]
    definitions = []
    for r in rows:
        try:
            definitions.append(to_definition(r))
        except (ValidationError, ValueError) as e:
            log.warning("Indexer %s has invalid settings and was skipped: %s", r.name, e)
    return definitions, app_settings.get(db, GeneralSettings).timezone


# A batch search waits this long at most for an indexer paused after errors, then stops (Radarr's backoff escalates:
# 1, 5, 15, 30 minutes...)
BATCH_WAIT = timedelta(minutes=30)
batch_sleep = asyncio.sleep  # tests replace it


def _wait_needed(db: Session, purpose: str) -> timedelta | None:
    """How long until an indexer for `purpose` can be asked: zero when one can now, None when none is enabled."""
    rows = [r for r in db.query(IndexerRow).all() if is_available(r) and (r.enable_automatic_search if purpose == "automatic" else r.enable_rss if purpose == "rss" else r.enable_interactive_search)]
    if not rows:
        return None
    blocked = {s.provider_id: s.disabled_till for s in status.get_blocked_providers(db)}
    now = utcnow()
    if any(r.id not in blocked for r in rows):
        return timedelta(0)
    return max(timedelta(0), min(_aware(blocked[r.id]) for r in rows) - now)


def _aware(moment: Any) -> Any:
    from datetime import UTC

    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment


async def wait_for_indexers(purpose: str = "automatic") -> bool:
    """Mastarr: before each title of a batch search. Radarr skips indexers paused after errors, so a batch that hits
    one burns through the rest of its titles asking nothing. This waits for the first one back instead (on the live
    line) and returns False when there's none to ask: none enabled, or every one paused for longer than BATCH_WAIT."""
    waited = timedelta(0)
    while True:
        need = await db_call(lambda db: _wait_needed(db, purpose))
        if need is None:
            live.step("No indexer is enabled for searches")
            return False
        if need <= timedelta(0):
            return True
        if waited + need > BATCH_WAIT:
            live.step("Every indexer is paused after errors: stopped")
            return False
        until = (utcnow() + need).astimezone().strftime("%H:%M")
        live.step(f"Indexers paused after an error: waiting until {until}")
        await batch_sleep(need.total_seconds() + 1)
        waited += need


# -- search ---------------------------------------------------------------------------------------


@dataclass
class IndexerOutcome:
    indexer_id: int
    name: str
    count: int = 0
    elapsed_ms: int = 0
    cached: bool = False
    error: str | None = None


@dataclass
class SearchResult:
    releases: list[ReleaseInfo] = field(default_factory=list)
    indexers: list[IndexerOutcome] = field(default_factory=list)


_search_cache: dict[str, tuple[float, list[ReleaseInfo]]] = {}
_release_cache: dict[str, tuple[float, int, ReleaseInfo]] = {}


def _cache_key(definition: IndexerDefinition, query: Any) -> str:
    raw = json.dumps([definition.id, definition.settings.model_dump(mode="json"), query], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _prune(now: float) -> None:
    for cache in (_search_cache, _release_cache):
        for key in [k for k, v in cache.items() if v[0] < now]:
            cache.pop(key, None)


def remember_releases(releases: list[ReleaseInfo]) -> None:
    expires = time.monotonic() + RELEASE_CACHE_TTL
    for r in releases:
        _release_cache[r.guid] = (expires, r.indexer_id, r)


def find_release(guid: str) -> ReleaseInfo | None:
    entry = _release_cache.get(guid)
    if entry is None or entry[0] < time.monotonic():
        return None
    return entry[2]


def clear_caches() -> None:
    _search_cache.clear()
    _release_cache.clear()


async def dispatch(
    definitions: list[IndexerDefinition],
    timezone: str,
    query: Any,
    action: Callable[[Indexer], Awaitable[list[ReleaseInfo]]],
    use_cache: bool = True,
) -> SearchResult:
    """Query every indexer in parallel (bounded), with a short cache for identical queries.

    `use_cache` is set for a person's searches (Interactive Search, the indexers page): only those results are kept,
    for a repeat of the same search and to be grabbed by guid later. Automatic searches and RSS syncs grab the
    releases they hold themselves; keeping every release they saw for half an hour held tens of thousands of them
    after a batch search. TODO(ref): Radarr keeps every search's results in ReleaseController's cache."""
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_INDEXERS)
    now = time.monotonic()
    _prune(now)
    answered, found = 0, 0
    if definitions:
        live.step(f"Asking {len(definitions)} indexer{'s' if len(definitions) != 1 else ''}")

    def tell(count: int) -> None:
        nonlocal answered, found
        answered, found = answered + 1, found + count
        if answered < len(definitions):
            live.step(f"{answered} of {len(definitions)} indexers answered, {found} releases")

    async def run(definition: IndexerDefinition) -> tuple[IndexerOutcome, list[ReleaseInfo]]:
        outcome = IndexerOutcome(definition.id, definition.name)
        key = _cache_key(definition, query)
        cached = _search_cache.get(key) if use_cache else None
        if cached and cached[0] > time.monotonic():
            outcome.cached = True
            outcome.count = len(cached[1])
            tell(outcome.count)
            return outcome, list(cached[1])
        async with semaphore:
            try:
                indexer = build(definition, timezone)
            except ValueError as e:  # a Cardigann definition that went missing or broke
                outcome.error = str(e)
                tell(0)
                return outcome, []
            started = time.monotonic()
            releases = await action(indexer)
            outcome.elapsed_ms = int((time.monotonic() - started) * 1000)
        outcome.count = len(releases)
        outcome.error = indexer.last_error
        if indexer.last_error is None and use_cache:
            _search_cache[key] = (time.monotonic() + SEARCH_CACHE_TTL, releases)
        tell(outcome.count)
        return outcome, releases

    results = await asyncio.gather(*(run(d) for d in definitions))
    result = SearchResult()
    for outcome, releases in results:
        result.indexers.append(outcome)
        result.releases.extend(releases)
    if use_cache:
        remember_releases(result.releases)
    return result


# -- testing --------------------------------------------------------------------------------------


async def test_definition(definition: IndexerDefinition) -> list[dict[str, Any]]:
    timezone = await db_call(lambda db: app_settings.get(db, GeneralSettings).timezone)
    indexer = build(definition, timezone)
    failures = await indexer.test()
    if definition.id > 0:
        if any(not f.is_warning for f in failures):
            await db_call(status.record_failure, definition.id, timedelta(0), failures[0].message)
        else:
            await db_call(status.record_success, definition.id)
    return [f.to_dict() for f in failures]


# -- health checks ------------------------------------------------------------------------------------


def _available_with_status(db: Session) -> tuple[list[IndexerRow], dict[int, Any]]:
    rows = [r for r in db.query(IndexerRow).all() if is_available(r)]
    blocked = {s.provider_id: s for s in status.get_blocked_providers(db)}
    return rows, blocked


@health.register
def indexer_status_check(db: Session) -> list[HealthResult]:
    """IndexerStatusCheck: blocked for less than 6 hours."""
    rows, blocked = _available_with_status(db)
    cutoff = utcnow() - timedelta(hours=6)
    backoff = [r for r in rows if r.id in blocked and blocked[r.id].initial_failure and blocked[r.id].initial_failure > cutoff]
    if not backoff:
        return []
    if len(backoff) == len(rows):
        return [HealthResult("IndexerStatusCheck", HealthType.ERROR, "All indexers are unavailable due to failures", "/settings/indexers")]
    names = ", ".join(r.name for r in backoff)
    return [HealthResult("IndexerStatusCheck", HealthType.WARNING, f"Indexers unavailable due to failures: {names}", "/settings/indexers")]


@health.register
def indexer_long_term_status_check(db: Session) -> list[HealthResult]:
    """IndexerLongTermStatusCheck: blocked with failures going back more than 6 hours."""
    rows, blocked = _available_with_status(db)
    cutoff = utcnow() - timedelta(hours=6)
    backoff = [r for r in rows if r.id in blocked and blocked[r.id].initial_failure and blocked[r.id].initial_failure < cutoff]
    if not backoff:
        return []
    if len(backoff) == len(rows):
        return [HealthResult("IndexerLongTermStatusCheck", HealthType.ERROR, "All indexers are unavailable due to failures for more than 6 hours", "/settings/indexers")]
    names = ", ".join(r.name for r in backoff)
    return [HealthResult("IndexerLongTermStatusCheck", HealthType.WARNING, f"Indexers unavailable due to failures for more than 6 hours: {names}", "/settings/indexers")]


@health.register
def indexer_rss_check(db: Session) -> list[HealthResult]:
    rows, blocked = _available_with_status(db)
    enabled = [r for r in rows if r.enable_rss]
    if not enabled:
        return [HealthResult("IndexerRssCheck", HealthType.ERROR, "No indexers available with RSS sync enabled, Mastarr will not grab new releases automatically", "/settings/indexers")]
    if all(r.id in blocked for r in enabled):
        return [HealthResult("IndexerRssCheck", HealthType.WARNING, "All rss-capable indexers are temporarily unavailable due to recent indexer errors", "/settings/indexers")]
    return []


@health.register
def indexer_search_check(db: Session) -> list[HealthResult]:
    rows, blocked = _available_with_status(db)
    automatic = [r for r in rows if r.enable_automatic_search]
    if not automatic:
        return [HealthResult("IndexerSearchCheck", HealthType.WARNING, "No indexers available with Automatic Search enabled, Mastarr will not provide any automatic search results", "/settings/indexers")]
    if not [r for r in rows if r.enable_interactive_search]:
        return [HealthResult("IndexerSearchCheck", HealthType.WARNING, "No indexers available with Interactive Search enabled, Mastarr will not provide any interactive search results", "/settings/indexers")]
    if all(r.id in blocked for r in automatic):
        return [HealthResult("IndexerSearchCheck", HealthType.WARNING, "All search-capable indexers are temporarily unavailable due to recent indexer errors", "/settings/indexers")]
    return []


@health.register
def indexer_jackett_all_check(db: Session) -> list[HealthResult]:
    needles = ("/torznab/all/api", "/api/v2.0/indexers/all/results/torznab")
    names = []
    for r in db.query(IndexerRow).filter_by(implementation="Torznab", enable=True).all():
        s = r.settings or {}
        haystack = f"{s.get('base_url', '')} {s.get('api_path', '')}".lower()
        if any(n in haystack for n in needles):
            names.append(r.name)
    if not names:
        return []
    return [HealthResult("IndexerJackettAllCheck", HealthType.WARNING, f"Indexers using the unsupported Jackett 'all' endpoint: {', '.join(names)}", "/settings/indexers")]
