"""Answers kept a little while (mastarr.memo): until the library changes or their time is up."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mastarr import dashboard, library_cache, memo
from mastarr.db import session_scope
from mastarr.models import Tag


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(memo, "enabled", True)
    memo.clear()


def counter() -> tuple[list[int], object]:
    calls: list[int] = []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    return calls, compute


def test_kept_until_the_library_changes(kept: None) -> None:
    calls, compute = counter()
    assert memo.cached("k", compute, 60) == 1
    assert memo.cached("k", compute, 60) == 1
    library_cache.changed()
    assert memo.cached("k", compute, 60) == 2
    assert len(calls) == 2


def test_kept_through_library_changes_when_it_does_not_read_the_library(kept: None) -> None:
    calls, compute = counter()
    memo.cached("k", compute, 60, library=False)
    library_cache.changed()
    memo.cached("k", compute, 60, library=False)
    assert len(calls) == 1


def test_worked_out_again_once_its_time_is_up(kept: None) -> None:
    calls, compute = counter()
    memo.cached("k", compute, 0)
    memo.cached("k", compute, 0)
    assert len(calls) == 2


def test_forget_drops_a_key_and_the_ones_under_it(kept: None) -> None:
    calls, compute = counter()
    for key in ("wrapped:2025", "wrapped:2026", "wrappedness", "other"):
        memo.cached(key, compute, 60)
    memo.forget("wrapped")
    for key in ("wrapped:2025", "wrapped:2026", "wrappedness", "other"):
        memo.cached(key, compute, 60)
    assert len(calls) == 6  # the two wrapped years again; "wrappedness" and "other" were kept


def test_off_works_it_out_every_time() -> None:
    calls, compute = counter()
    memo.cached("k", compute, 60)
    memo.cached("k", compute, 60)
    assert len(calls) == 2


def test_the_dashboard_totals_are_kept_until_the_library_changes(admin_client: TestClient, kept: None, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    real = dashboard.wanted
    monkeypatch.setattr(dashboard, "wanted", lambda db: (calls.append(1), real(db))[1])
    first = admin_client.get("/api/v1/dashboard/wanted").json()
    assert admin_client.get("/api/v1/dashboard/wanted").json() == first
    assert len(calls) == 1
    with session_scope() as db:
        db.add(Tag(label="4k"))
    admin_client.get("/api/v1/dashboard/wanted")
    assert len(calls) == 2
