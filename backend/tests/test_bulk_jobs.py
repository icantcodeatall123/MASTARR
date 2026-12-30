"""Bulk jobs: prefetching ahead in order, the ffprobe lookup kept, and path keys matching path_equals."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable

import pytest

from mastarr.core.aio import prefetch
from mastarr.core.paths import path_equals, path_key
from mastarr.mediafiles import models as media_models


def test_prefetch_keeps_order_and_fetches_ahead() -> None:
    started: list[int] = []
    in_flight = 0
    most = 0

    def fetch(i: int) -> Awaitable[int]:
        started.append(i)
        return work(i)

    async def work(i: int) -> int:
        nonlocal in_flight, most
        in_flight += 1
        most = max(most, in_flight)
        await asyncio.sleep(0.01 * (5 - i % 5))  # later items finish first
        in_flight -= 1
        return i * 10

    async def run() -> list[tuple[int, int]]:
        out = []
        async for item, result in prefetch(range(10), fetch, 3):
            # by the time an item is handed over, the next ones are already being fetched
            assert set(range(item + 1, min(item + 3, 10))) <= set(started)
            out.append((item, result))
        return out

    assert asyncio.run(run()) == [(i, i * 10) for i in range(10)]
    assert most == 1 + 3  # the item awaited next, and the three after it


def test_prefetch_cancels_what_is_left_when_the_consumer_stops() -> None:
    cancelled: list[int] = []

    async def fetch(i: int) -> int:
        try:
            await asyncio.sleep(0 if i == 0 else 10)
        except asyncio.CancelledError:
            cancelled.append(i)
            raise
        return i

    async def run() -> None:
        stream = prefetch(range(5), fetch, 3)
        async for _ in stream:
            break
        await stream.aclose()
        await asyncio.sleep(0)

    asyncio.run(run())
    assert sorted(cancelled) == [1, 2, 3]


def test_ffprobe_lookup_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(media_models.shutil, "which", lambda name: calls.append(name) or None)
    monkeypatch.setattr(media_models, "_ffprobe", None)
    for _ in range(50):
        assert media_models._runtime_seconds("x.mkv") is None
    assert calls == ["ffprobe"]
    monkeypatch.setattr(media_models, "_ffprobe", (media_models._ffprobe[0] - media_models.FFPROBE_RECHECK, None))
    media_models._runtime_seconds("x.mkv")
    assert calls == ["ffprobe", "ffprobe"]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (r"M:\TV\Show\Season 1\a.mkv", r"m:\tv\show\season 1\A.MKV"),
        (r"M:\TV\Show\\", r"M:\TV\Show"),
        ("/data/tv/Show/a.mkv", "/data/tv/Show/a.mkv"),
        ("/data/tv/Show/a.mkv", "/data/tv/show/a.mkv"),
        ("/data/tv/Show/", "/data/tv/Show"),
    ],
)
def test_path_key_matches_path_equals(a: str, b: str) -> None:
    assert (path_key(a) == path_key(b)) == path_equals(a, b)
