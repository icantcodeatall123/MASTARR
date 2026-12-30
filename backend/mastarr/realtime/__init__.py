"""In-process realtime event broker, streamed to browsers over Server-Sent Events.

Event types (add more as features land):
  task.status        scheduled task started/finished
  health.changed     health check results changed
  settings.updated   a settings section was saved
  notification.new   in-app notification for one user
  queue.updated, request.updated, media.updated

`publish` is safe to call from any thread (sync route handlers run in a threadpool).
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

log = logging.getLogger(__name__)

Audience = Literal["all", "admin"] | int  # int = a single user id

HEARTBEAT_SECONDS = 15
QUEUE_SIZE = 256


@dataclass(eq=False)
class Subscriber:
    user_id: int | None
    is_admin: bool
    queue: asyncio.Queue[str] = field(default_factory=lambda: asyncio.Queue(maxsize=QUEUE_SIZE))

    def wants(self, audience: Audience) -> bool:
        if audience == "all":
            return True
        if audience == "admin":
            return self.is_admin
        return self.is_admin or self.user_id == audience


class EventBroker:
    def __init__(self) -> None:
        self._subscribers: set[Subscriber] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    def publish(self, event_type: str, data: Any = None, audience: Audience = "admin") -> None:
        if not self._subscribers:
            return  # no page open: nothing to build or send
        message = _format(event_type, data)
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._deliver(message, audience)
        else:
            loop.call_soon_threadsafe(self._deliver, message, audience)

    def _deliver(self, message: str, audience: Audience) -> None:
        for sub in list(self._subscribers):
            if not sub.wants(audience):
                continue
            try:
                sub.queue.put_nowait(message)
            except asyncio.QueueFull:
                # A stalled client: drop it rather than grow memory. The browser reconnects.
                log.debug("Dropping slow realtime subscriber")
                self._subscribers.discard(sub)

    async def stream(self, user_id: int | None, is_admin: bool) -> AsyncIterator[str]:
        sub = Subscriber(user_id=user_id, is_admin=is_admin)
        self._subscribers.add(sub)
        try:
            yield "retry: 5000\n\n"
            yield _format("hello", {"time": datetime.now(UTC).isoformat()})
            while True:
                try:
                    message = await asyncio.wait_for(sub.queue.get(), timeout=HEARTBEAT_SECONDS)
                    yield message
                except TimeoutError:
                    yield ": ping\n\n"
                if sub not in self._subscribers:
                    return
        finally:
            self._subscribers.discard(sub)


def _format(event_type: str, data: Any) -> str:
    from mastarr import pathview  # paths as the UI shows them (DATA_SHOWN_AS)

    payload = json.dumps({"type": event_type, "data": pathview.outgoing(data)}, default=str, separators=(",", ":"))
    return f"event: {event_type}\ndata: {payload}\n\n"


broker = EventBroker()
