"""Health checks shown on System > Status and in the top bar.

Result types mirror Radarr's HealthCheckResult (Ok, Notice, Warning, Error). Each check is a
plain function returning zero or more problems; features register checks for indexers,
the download client, VPN, Plex and root folders.
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Callable
from dataclasses import asdict, dataclass
from enum import StrEnum

from sqlalchemy.orm import Session

from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.realtime import broker

log = logging.getLogger(__name__)


class HealthType(StrEnum):
    OK = "ok"
    NOTICE = "notice"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class HealthResult:
    source: str
    type: HealthType
    message: str
    link: str | None = None


HealthCheck = Callable[[Session], list[HealthResult]]
_checks: list[HealthCheck] = []
_last: list[HealthResult] = []


def register(check: HealthCheck) -> HealthCheck:
    _checks.append(check)
    return check


def current() -> list[dict[str, str | None]]:
    return [asdict(r) for r in _last]


def run_checks() -> list[dict[str, str | None]]:
    global _last
    results: list[HealthResult] = []
    with session_scope() as db:
        for check in _checks:
            try:
                results.extend(check(db))
            except Exception:  # noqa: BLE001
                log.exception("Health check %s failed", check.__name__)
    if results != _last:
        _last = results
        broker.publish("health.changed", current(), audience="admin")
    return current()


# -- built-in checks --------------------------------------------------------------------


@register
def config_disk_space_check(_db: Session) -> list[HealthResult]:
    env = get_env()
    usage = shutil.disk_usage(env.config_dir)
    if usage.free < 1024**3:
        return [
            HealthResult(
                "DiskSpaceCheck",
                HealthType.WARNING,
                f"Less than 1 GB free on the config volume ({usage.free / 1024**2:.0f} MB left).",
            )
        ]
    return []


@register
def tmdb_key_check(db: Session) -> list[HealthResult]:
    from mastarr import settings
    from mastarr.settings.sections import MetadataSettings

    if get_env().tmdb_api_key or settings.get(db, MetadataSettings).tmdb_api_key:
        return []
    return [HealthResult("MetadataCheck", HealthType.WARNING, "No TMDB API key configured. Set TMDB_API_KEY or add one in Settings > Metadata.", "/settings/metadata")]
