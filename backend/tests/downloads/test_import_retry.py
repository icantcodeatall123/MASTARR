"""A failed import waits before it's tried again (Mastarr's addition: Radarr retries on every refresh, once a minute)."""

from __future__ import annotations

import pytest

from mastarr.downloadclients import tracking
from mastarr.downloadclients.models import DownloadClientItem, DownloadItemStatus
from mastarr.downloadclients.tracking import TrackedDownload, TrackedDownloadState


def _blocked() -> TrackedDownload:
    item = DownloadClientItem(download_id="ABC", title="Movie.2000.1080p", status=DownloadItemStatus.COMPLETED)
    tracked = TrackedDownload(1, item, state=TrackedDownloadState.ImportBlocked)
    tracked.has_notified_manual_interaction_required = True  # no alert (it needs a database)
    return tracked


def test_each_failure_waits_twice_as_long_up_to_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tracking.time, "monotonic", lambda: 1000.0)
    tracked = _blocked()
    waits = []
    for _ in range(6):
        tracking._import_failed(None, tracked)  # type: ignore[arg-type]
        waits.append(tracked.retry_import_at - 1000.0)
    assert waits == [60, 120, 240, 480, 900, 900]
    assert tracked.state == TrackedDownloadState.ImportBlocked


def test_a_blocked_import_isnt_checked_again_until_its_time(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(tracking.time, "monotonic", lambda: now[0])
    tracked = _blocked()
    tracking._import_failed(None, tracked)  # type: ignore[arg-type]
    now[0] += 59
    tracking.completed_check(None, tracked)  # type: ignore[arg-type]  # returns before it reads anything
    assert tracked.state == TrackedDownloadState.ImportBlocked
    now[0] += 2
    calls = []
    monkeypatch.setattr(tracking, "_grab_history", lambda db, download_id: calls.append(download_id) or [])
    monkeypatch.setattr(tracking, "_validate_path", lambda tracked: False)
    tracking.completed_check(None, tracked)  # type: ignore[arg-type]
    assert calls == ["ABC"]


def test_an_import_waiting_to_try_again_waits(monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy the NAS cut off (no rejection, only an error) waits and tries again: not on the very next poll."""
    now = [1000.0]
    monkeypatch.setattr(tracking.time, "monotonic", lambda: now[0])
    tracked = _blocked()
    tracking._retry_later(tracked)
    assert not tracking.import_due(tracked)
    now[0] += 60
    assert tracking.import_due(tracked)
