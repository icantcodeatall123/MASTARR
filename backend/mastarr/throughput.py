"""The dashboard's Live graph (Mastarr's): what goes in and out, kept in memory for a day. In is the download client's
download speed as a whole (its transfer panel: every torrent, not only Mastarr's); out is Plex's streams (the
bandwidth of what's playing) and the client's upload. Sampled every few seconds while a dashboard is open (each sample
pushed as `throughput.sample`), else once a minute; Plex is asked only while a dashboard is open, otherwise the stream
recorder's last poll is read (Settings > Schedules: Record Plex streams).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from mastarr.realtime import broker

log = logging.getLogger(__name__)

KEEP = 24 * 3600  # seconds of samples kept
WATCHED_STEP = 3  # seconds between samples while a dashboard is open
IDLE_STEP = 60
WATCHING = 45  # seconds a dashboard counts as open after it last asked (it asks every 15)
PLEX_FRESH = 150  # seconds the recorder's last poll of Plex counts for
CLIENT_TIMEOUT = 5.0
# The graph's windows and the width of each point in them, in seconds (about 200 points a window).
WINDOWS = {900: 5, 3600: 15, 86400: 360}


@dataclass(slots=True)
class Sample:
    at: float  # epoch seconds
    down: float | None  # bytes a second; None = the client didn't answer (a gap)
    up: float | None
    stream: float | None  # Plex's streams, bytes a second (Plex says kbps); None = no Plex
    streams: int | None = None  # how many

    def to_dict(self) -> dict[str, Any]:
        return {"at": round(self.at * 1000), "down": self.down, "up": self.up, "stream": self.stream, "streams": self.streams}


samples: deque[Sample] = deque()


def add(sample: Sample) -> None:
    samples.append(sample)
    while samples and samples[0].at < sample.at - KEEP:
        samples.popleft()


def _mean(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def series(window: int, now: float | None = None) -> dict[str, Any]:
    """The window's samples as points a step wide (the mean of the samples in each), steps counted from the epoch so a
    point doesn't change as the window moves on; the peaks are the samples' own."""
    now = time.time() if now is None else now
    step = WINDOWS[window]
    start = now - window
    buckets: dict[int, list[Sample]] = {}
    for s in reversed(samples):
        if s.at < start:
            break
        buckets.setdefault(math.floor(s.at / step), []).append(s)
    points = []
    for key in sorted(buckets):
        group = buckets[key]
        points.append(
            {
                "at": round(sum(s.at for s in group) / len(group) * 1000),
                "down": _mean([s.down for s in group]),
                "up": _mean([s.up for s in group]),
                "stream": _mean([s.stream for s in group]),
                "streams": max((s.streams for s in group if s.streams is not None), default=None),
            }
        )
    inside = [s for key in buckets for s in buckets[key]]

    def peak(name: str) -> float | None:
        values = [getattr(s, name) for s in inside if getattr(s, name) is not None]
        return max(values) if values else None

    out = [(s.stream or 0) + (s.up or 0) for s in inside if s.stream is not None or s.up is not None]
    return {
        "now": round(now * 1000),
        "window": window,
        "step": step,
        # samples further apart than this are a gap (Mastarr was stopped), not a line
        "gap": max(3 * step, 3 * IDLE_STEP) * 1000,
        "points": points,
        "peak": {"down": peak("down"), "up": peak("up"), "stream": peak("stream"), "out": max(out) if out else None},
        "latest": samples[-1].to_dict() if samples else None,
    }


async def _client_speeds() -> tuple[float | None, float | None]:
    from mastarr.downloadclients import service

    snapshot = service.current_queue()
    if snapshot.error or snapshot.blocked_until is not None:
        return None, None  # the queue monitor polls it again and clears that
    try:
        client = await service.client_or_none()
        if client is None:
            return None, None
        info = await asyncio.wait_for(client.transfer(), CLIENT_TIMEOUT)
        return float(info.download_speed or 0), float(info.upload_speed or 0)
    except Exception as e:  # noqa: BLE001 - a gap in the graph
        log.debug("Couldn't read the download client's speeds: %s", e)
        return None, None


async def _plex(ask: bool) -> tuple[float | None, int | None]:
    from mastarr.plex import service as plex_service
    from mastarr.serverstats import activity

    if ask:
        try:
            sessions = await activity.recent()
        except plex_service.PlexNotConfigured:
            return None, None
        except Exception as e:  # noqa: BLE001 - Plex down: a gap
            log.debug("Couldn't read Plex activity: %s", e)
            return None, None
    elif activity.polled_within(PLEX_FRESH):
        sessions = list(activity.current)
    else:
        return None, None
    kbps = sum(s.get("bandwidth") or 0 for s in sessions)
    return kbps * 1000 / 8, len(sessions)


class Sampler:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._wake: asyncio.Event | None = None
        self._viewed_at: float | None = None

    def watching(self) -> bool:
        return self._viewed_at is not None and time.monotonic() - self._viewed_at < WATCHING

    def viewed(self) -> None:
        """A dashboard asked for the graph: sample at the watched pace, at once if nobody was watching."""
        opened = not self.watching()
        self._viewed_at = time.monotonic()
        if opened and self._wake is not None:
            self._wake.set()

    async def sample(self) -> Sample:
        watched = self.watching()
        (down, up), (stream, streams) = await asyncio.gather(_client_speeds(), _plex(watched))
        s = Sample(time.time(), down, up, stream, streams)
        add(s)
        if watched:
            broker.publish("throughput.sample", s.to_dict(), audience="admin")
        return s

    def start(self) -> None:
        if self._task is None:
            self._wake = asyncio.Event()
            self._task = asyncio.get_running_loop().create_task(self._run(), name="throughput")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    async def _run(self) -> None:
        assert self._wake is not None
        while True:
            try:
                await self.sample()
            except Exception:
                log.exception("Throughput sample failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=WATCHED_STEP if self.watching() else IDLE_STEP)
            self._wake.clear()


sampler = Sampler()
