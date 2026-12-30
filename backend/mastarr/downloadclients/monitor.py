"""Background loop that keeps the queue current (Radarr's RefreshMonitoredDownloads).

While something is downloading, or someone has the queue open (the Queue page and Dashboard ask for it every 30
seconds), it checks at the download client's interval; otherwise at the idle interval from Settings > Schedules, so an
idle Mastarr isn't polling qBittorrent every few seconds. Both are re-read every pass; `wake()` forces an immediate
refresh after a grab, a queue action or a schedule change, and `viewed()` when the queue is opened after a while.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.downloadclients import service
from mastarr.downloadclients.settings import DEFAULT_QUEUE_POLL_INTERVAL
from mastarr.indexers.base import db_call
from mastarr.settings.sections import ScheduleSettings

log = logging.getLogger(__name__)


# Statuses that mean qBittorrent is still working on a download (paused and finished/seeding ones are idle).
ACTIVE_STATUSES = {"queued", "downloading", "warning"}
# How long the queue counts as open after a page last asked for it (they ask every 30 seconds).
VIEWING_SECONDS = 45


def is_active(snapshot: service.QueueSnapshot) -> bool:
    return any(item.get("status") in ACTIVE_STATUSES for item in snapshot.items)


def poll_interval(db: Session, active: bool) -> int:
    if active:
        return service.queue_poll_interval(db)
    return settings.get(db, ScheduleSettings).queue_idle


class QueueMonitor:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._wake: asyncio.Event | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._viewed_at: float | None = None

    def watching(self) -> bool:
        return self._viewed_at is not None and time.monotonic() - self._viewed_at < VIEWING_SECONDS

    def viewed(self) -> None:
        """A page asked for the queue: poll at the downloading pace while it's open, and refresh now if it wasn't."""
        opened = not self.watching()
        self._viewed_at = time.monotonic()
        if opened:
            self.wake()

    def start(self) -> None:
        if self._task is not None:
            return
        self._wake = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._task = self._loop.create_task(self._run(), name="queue-monitor")

    async def stop(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self._task = None

    def wake(self) -> None:
        """Refresh now. Safe from worker threads (settings routes) as well as the event loop."""
        if self._wake is None or self._loop is None or self._loop.is_closed():
            return
        try:
            in_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            in_loop = False
        if in_loop:
            self._wake.set()
        else:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        while True:
            active = False
            try:
                active = is_active(await service.refresh_queue())
            except Exception:  # noqa: BLE001 - keep polling
                log.exception("Queue refresh failed")
            try:
                interval = await db_call(lambda db: poll_interval(db, active or self.watching()))
            except Exception:  # noqa: BLE001
                interval = DEFAULT_QUEUE_POLL_INTERVAL
            assert self._wake is not None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=interval)
            self._wake.clear()


monitor = QueueMonitor()
