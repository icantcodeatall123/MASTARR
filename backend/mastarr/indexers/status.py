"""Indexer failure backoff.

Ported from Radarr src/NzbDrone.Core/Indexers/IndexerStatusService.cs (Prowlarr's copy is identical).
The escalation rules live in `mastarr.core.provider_status`; these functions load and save IndexerStatusRow.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr.core import crypto
from mastarr.core.provider_status import (  # noqa: F401 - re-exported for callers and tests
    MAXIMUM_ESCALATION_LEVEL,
    PERIODS,
    ProviderStatus,
    apply_failure,
    apply_success,
    calculate_backoff_period,
    is_disabled,
)
from mastarr.core.runtime import START_TIME
from mastarr.db import utcnow
from mastarr.models import IndexerStatusRow
from mastarr.realtime import broker

_sync_root = threading.Lock()


# -- database-backed service ---------------------------------------------------------------------


def get_status(db: Session, provider_id: int) -> IndexerStatusRow:
    row = db.query(IndexerStatusRow).filter_by(provider_id=provider_id).one_or_none()
    return row or IndexerStatusRow(provider_id=provider_id, escalation_level=0)


def all_statuses(db: Session) -> list[IndexerStatusRow]:
    return db.query(IndexerStatusRow).all()


def get_blocked_providers(db: Session) -> list[IndexerStatusRow]:
    now = utcnow()
    return [s for s in all_statuses(db) if is_disabled(s, now)]


def _upsert(db: Session, status: IndexerStatusRow) -> None:
    if status.id is None:
        db.add(status)
    db.flush()


def _publish(status: IndexerStatusRow) -> None:
    broker.publish("indexer.status", status_to_dict(status), audience="admin")


def record_success(db: Session, provider_id: int) -> None:
    if provider_id <= 0:
        return
    with _sync_root:
        status = get_status(db, provider_id)
        if not apply_success(status):
            return
        if status.escalation_level == 0:
            status.last_failure_message = None
        _upsert(db, status)
        _publish(status)


def record_failure(db: Session, provider_id: int, minimum_backoff: timedelta = timedelta(0), message: str | None = None) -> None:
    _record_failure(db, provider_id, minimum_backoff, True, message)


def record_connection_failure(db: Session, provider_id: int, message: str | None = None) -> None:
    _record_failure(db, provider_id, timedelta(0), False, message)


def _record_failure(db: Session, provider_id: int, minimum_backoff: timedelta, escalate: bool, message: str | None) -> None:
    if provider_id <= 0:
        return
    with _sync_root:
        status = get_status(db, provider_id)
        apply_failure(status, utcnow(), START_TIME, minimum_backoff, escalate)
        if message:
            status.last_failure_message = message[:1000]
        _upsert(db, status)
        _publish(status)


def get_cookies(db: Session, provider_id: int) -> dict[str, str] | None:
    raw = get_status(db, provider_id).cookies
    if not raw:
        return None
    decrypted = crypto.decrypt(raw)
    return json.loads(decrypted) if decrypted else None


def update_cookies(db: Session, provider_id: int, cookies: dict[str, str] | None, expiration: datetime | None) -> None:
    """IndexerStatusService.UpdateCookies: only for a saved indexer (testing a new one keeps them in memory)."""
    if provider_id <= 0:
        return
    with _sync_root:
        status = get_status(db, provider_id)
        status.cookies = crypto.encrypt(json.dumps(cookies)) if cookies else None
        status.cookies_expiration_date = expiration
        _upsert(db, status)


def update_rss_sync_status(db: Session, provider_id: int, release_info: dict[str, Any] | None) -> None:
    if provider_id <= 0:
        return
    with _sync_root:
        status = get_status(db, provider_id)
        status.last_rss_sync_release_info = release_info
        _upsert(db, status)


def status_to_dict(status: IndexerStatusRow) -> dict[str, Any]:
    return {
        "indexer_id": status.provider_id,
        "initial_failure": status.initial_failure.isoformat() if status.initial_failure else None,
        "most_recent_failure": status.most_recent_failure.isoformat() if status.most_recent_failure else None,
        "escalation_level": status.escalation_level,
        "disabled_till": status.disabled_till.isoformat() if status.disabled_till else None,
        "last_failure_message": status.last_failure_message,
    }
