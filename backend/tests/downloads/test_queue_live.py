"""The queue as the client works through it, and keeping it current: refreshing while someone has it open."""

from __future__ import annotations

import pytest

from mastarr.downloadclients import monitor as monitor_module
from mastarr.downloadclients.monitor import QueueMonitor
from mastarr.downloadclients.service import download_order


def entry(name: str, status: str, position: int | None = None, added: str = "2026-10-26T10:00:00+00:00") -> dict[str, object]:
    return {"title": name, "status": status, "queue_position": position, "added_on": added}


def test_queue_follows_the_clients_download_order() -> None:
    items = [
        entry("seeding old", "completed", added="2026-10-01T00:00:00+00:00"),
        entry("third", "queued", 3),
        entry("paused, no position", "paused", None, added="2026-10-26T12:00:00+00:00"),
        entry("first", "downloading", 1),
        entry("seeding new", "completed", added="2026-10-25T00:00:00+00:00"),
        entry("second", "downloading", 2),
    ]
    assert [e["title"] for e in download_order(items)] == ["first", "second", "third", "paused, no position", "seeding new", "seeding old"]


def test_an_open_queue_is_polled_at_the_downloading_pace(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(monitor_module.time, "monotonic", lambda: clock[0])
    queue = QueueMonitor()
    woken: list[bool] = []
    monkeypatch.setattr(queue, "wake", lambda: woken.append(True))

    assert not queue.watching()
    queue.viewed()  # opening the page refreshes at once
    assert queue.watching() and woken == [True]
    clock[0] += 30
    queue.viewed()  # the page's 30-second fallback keeps it open without another refresh
    assert queue.watching() and woken == [True]
    clock[0] += monitor_module.VIEWING_SECONDS + 1
    assert not queue.watching()  # closed: back to the idle interval
