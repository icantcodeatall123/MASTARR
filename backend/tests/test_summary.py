"""The weekly summary (mastarr/summary.py)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from mastarr import summary
from mastarr.db import session_scope

from .test_dashboard import _imported, _movie, _series


def test_a_week_in_numbers(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        film = _movie(db, 1, added=now)
        show, episodes = _series(db, 1, added=now)
        _imported(db, now - timedelta(days=1), movie=film, size=4_000_000_000, path="/m/a.mkv", upgrade=True)
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[0], size=1_000_000_000, path="/t/s.mkv")
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[1], size=1_000_000_000, path="/t/s.mkv")
        _imported(db, now - timedelta(days=9), movie=film, size=9, path="/m/old.mkv")  # last week
        numbers = summary.week(db, now)
    assert numbers == {"movies": 1, "episodes": 2, "series": 1, "bytes": 5_000_000_000, "upgrades": 1, "failed": 0, "requests": 0, "plays": 0}
    assert summary.describe(numbers) == "1 movie and 2 episodes downloaded (5.0 GB), 1 of them upgrade."


def test_a_quiet_week_sends_nothing() -> None:
    assert summary.describe({"movies": 0, "episodes": 0, "series": 0, "bytes": 0, "upgrades": 0, "failed": 0, "requests": 0, "plays": 0}) is None
