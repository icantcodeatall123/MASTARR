"""Radarr ThingiProviderTests/ProviderStatusServiceFixture and IndexerTests/IndexerStatusServiceFixture."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from mastarr.db import session_scope
from mastarr.indexers import status
from mastarr.models import IndexerRow, IndexerStatusRow

PRECISION = timedelta(milliseconds=500)


@dataclass
class MockProviderStatus:
    initial_failure: datetime | None = None
    most_recent_failure: datetime | None = None
    escalation_level: int = 0
    disabled_till: datetime | None = None


@pytest.fixture
def epoch() -> datetime:
    return datetime.now(UTC)


def _close(actual: datetime | None, expected: datetime) -> bool:
    return actual is not None and abs(actual - expected) <= PRECISION


def test_should_start_backoff_on_first_failure(epoch: datetime) -> None:
    s = MockProviderStatus()
    status.apply_failure(s, epoch, epoch - timedelta(hours=1))
    assert status.is_disabled(s, epoch)
    assert _close(s.disabled_till, epoch + timedelta(minutes=1))


def test_should_cancel_backoff_on_success() -> None:
    s = MockProviderStatus(escalation_level=2)
    assert status.apply_success(s) is True  # VerifyUpdate
    assert not status.is_disabled(s)


def test_should_not_store_update_if_already_okay() -> None:
    s = MockProviderStatus(escalation_level=0)
    assert status.apply_success(s) is False  # VerifyNoUpdate


def test_should_preserve_escalation_on_intermittent_success(epoch: datetime) -> None:
    s = MockProviderStatus(initial_failure=epoch - timedelta(seconds=20), most_recent_failure=epoch - timedelta(seconds=4), escalation_level=3)
    status.apply_success(s)
    status.apply_success(s)
    status.apply_failure(s, epoch, epoch - timedelta(hours=1))
    assert status.is_disabled(s, epoch)
    assert _close(s.disabled_till, epoch + timedelta(minutes=5))


def test_should_not_escalate_further_till_after_5_minutes_since_startup(epoch: datetime) -> None:
    start_time = epoch - timedelta(minutes=12)  # GivenRecentStartup
    s = MockProviderStatus(initial_failure=epoch - timedelta(minutes=6), most_recent_failure=epoch - timedelta(seconds=120), escalation_level=3)
    for _ in range(7):
        status.apply_failure(s, epoch, start_time)
    assert s.escalation_level == 3
    assert _close(s.disabled_till, epoch + timedelta(minutes=5))


def test_minimum_backoff_escalates_until_the_period_is_long_enough(epoch: datetime) -> None:
    # FetchReleases: TooManyRequests / RequestLimitReached use a one hour minimum backoff
    s = MockProviderStatus()
    status.apply_failure(s, epoch, epoch - timedelta(hours=1), minimum_backoff=timedelta(hours=1))
    assert s.escalation_level == 5
    assert _close(s.disabled_till, epoch + timedelta(hours=1))


def test_connection_failure_does_not_escalate(epoch: datetime) -> None:
    s = MockProviderStatus(initial_failure=epoch - timedelta(hours=2), escalation_level=2)
    status.apply_failure(s, epoch, epoch - timedelta(hours=3), escalate=False)
    assert s.escalation_level == 2
    assert _close(s.disabled_till, epoch + timedelta(minutes=5))


# -- database-backed service (IndexerStatusServiceFixture) --


def _indexer() -> int:
    with session_scope() as db:
        row = IndexerRow(name="Test", implementation="Torznab", settings={"base_url": "http://indexer.local/"})
        db.add(row)
        db.flush()
        return row.id


def test_service_cancels_backoff_on_success(db: None) -> None:
    indexer_id = _indexer()
    with session_scope() as s:
        s.add(IndexerStatusRow(provider_id=indexer_id, escalation_level=2, disabled_till=datetime.now(UTC) + timedelta(hours=1)))
    with session_scope() as s:
        status.record_success(s, indexer_id)
    with session_scope() as s:
        assert status.get_blocked_providers(s) == []
        assert status.get_status(s, indexer_id).escalation_level == 1


def test_service_does_not_record_failure_for_unknown_provider(db: None) -> None:
    with session_scope() as s:
        status.record_failure(s, 0)
    with session_scope() as s:
        assert status.all_statuses(s) == []


def test_service_records_failure_and_message(db: None) -> None:
    indexer_id = _indexer()
    with session_scope() as s:
        status.record_failure(s, indexer_id, message="Invalid API key")
    with session_scope() as s:
        row = status.get_status(s, indexer_id)
        assert row.escalation_level == 1
        assert row.last_failure_message == "Invalid API key"
        assert [b.provider_id for b in status.get_blocked_providers(s)] == [indexer_id]


def test_cookies_are_encrypted_at_rest(db: None) -> None:
    indexer_id = _indexer()
    with session_scope() as s:
        status.update_cookies(s, indexer_id, {"tluid": "1", "tlpass": "secret-session"}, None)
    with session_scope() as s:
        raw = s.query(IndexerStatusRow).filter_by(provider_id=indexer_id).one().cookies
        assert raw is not None and raw.startswith("enc:v1:") and "secret-session" not in raw
        assert status.get_cookies(s, indexer_id) == {"tluid": "1", "tlpass": "secret-session"}
