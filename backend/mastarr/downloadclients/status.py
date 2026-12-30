"""Download client failure backoff.

Ported from Radarr src/NzbDrone.Core/Download/DownloadClientStatusService.cs (a ProviderStatusServiceBase);
the escalation rules are shared with indexers in `mastarr.core.provider_status`.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr.core.provider_status import apply_failure, apply_success, is_disabled
from mastarr.core.runtime import START_TIME
from mastarr.db import utcnow
from mastarr.models import DownloadClientStatusRow
from mastarr.realtime import broker

_sync_root = threading.Lock()


def get_status(db: Session, provider_id: int) -> DownloadClientStatusRow:
    row = db.query(DownloadClientStatusRow).filter_by(provider_id=provider_id).one_or_none()
    return row or DownloadClientStatusRow(provider_id=provider_id, escalation_level=0)


def all_statuses(db: Session) -> list[DownloadClientStatusRow]:
    return db.query(DownloadClientStatusRow).all()


def get_blocked_providers(db: Session) -> list[DownloadClientStatusRow]:
    now = utcnow()
    return [s for s in all_statuses(db) if is_disabled(s, now)]


def _upsert(db: Session, status: DownloadClientStatusRow) -> None:
    if status.id is None:
        db.add(status)
    db.flush()
    broker.publish("downloadclient.status", status_to_dict(status), audience="admin")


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


def record_failure(db: Session, provider_id: int, message: str | None = None, minimum_backoff: timedelta = timedelta(0)) -> None:
    if provider_id <= 0:
        return
    with _sync_root:
        status = get_status(db, provider_id)
        apply_failure(status, utcnow(), START_TIME, minimum_backoff, True)
        if message:
            status.last_failure_message = message[:1000]
        _upsert(db, status)


def status_to_dict(status: DownloadClientStatusRow) -> dict[str, Any]:
    return {
        "download_client_id": status.provider_id,
        "initial_failure": status.initial_failure.isoformat() if status.initial_failure else None,
        "most_recent_failure": status.most_recent_failure.isoformat() if status.most_recent_failure else None,
        "escalation_level": status.escalation_level,
        "disabled_till": status.disabled_till.isoformat() if status.disabled_till else None,
        "last_failure_message": status.last_failure_message,
    }
