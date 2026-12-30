"""Background commands: searches, refreshes, scans, renames.

Radarr's CommandQueue/CommandExecutor reduced to what the spec needs: a named handler per command, at most a few
running at once, the same command with the same body never queued twice, and every state change published over SSE
(`command.updated`) so the UI can show progress. Sync handlers run in a worker thread. A running command is an
activity on the sidebar's live line (`mastarr.live`), worded by `live` at registration (False: not shown).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import inspect
import itertools
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mastarr import live
from mastarr.core import memory
from mastarr.db import utcnow
from mastarr.realtime import broker

log = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], Awaitable[str | None]] | Callable[[dict[str, Any]], str | None]

MAX_CONCURRENT_COMMANDS = 3


@dataclass
class Command:
    id: int
    name: str
    body: dict[str, Any]
    trigger: str = "manual"
    status: str = "queued"  # queued | started | completed | failed
    message: str | None = None
    queued: datetime = field(default_factory=utcnow)
    started: datetime | None = None
    ended: datetime | None = None
    future: concurrent.futures.Future[Any] | asyncio.Future[Any] | None = field(default=None, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "body": self.body,
            "trigger": self.trigger,
            "status": self.status,
            "message": self.message,
            "queued": self.queued.isoformat(),
            "started": self.started.isoformat() if self.started else None,
            "ended": self.ended.isoformat() if self.ended else None,
        }


class CommandQueue:
    def __init__(self) -> None:
        self._handlers: dict[str, tuple[str, Handler, str | None]] = {}
        self._history: deque[Command] = deque(maxlen=200)
        self._ids = itertools.count(1)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._semaphore: asyncio.Semaphore | None = None

    def register(self, name: str, title: str, handler: Handler, live: str | bool = True) -> None:
        """`live`: how the live line says it's running ("Syncing RSS feeds"; True: the title, False: not shown)."""
        self._handlers[name] = (title, handler, title if live is True else (live or None))

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_COMMANDS)
        # Commands left unfinished on a previous loop can't run any more; drop them so pushes aren't deduped against them.
        self._history = deque((c for c in self._history if c.status not in ("queued", "started")), maxlen=200)

    def title(self, name: str) -> str:
        return self._handlers[name][0] if name in self._handlers else name

    def push(self, name: str, body: dict[str, Any] | None = None, trigger: str = "manual") -> Command:
        """Queue a command (or return the identical one already waiting or running)."""
        if name not in self._handlers:
            raise KeyError(f"Unknown command {name}")
        body = body or {}
        existing = next((c for c in self._history if c.name == name and c.body == body and c.status in ("queued", "started")), None)
        if existing is not None:
            return existing
        command = Command(next(self._ids), name, body, trigger)
        self._history.append(command)
        self._publish(command)
        if self._loop is None or self._loop.is_closed():
            command.status, command.message = "failed", "The command queue isn't running"
            raise RuntimeError("The command queue isn't running")
        try:
            in_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            in_loop = False
        if in_loop:
            command.future = self._loop.create_task(self._run(command))
        else:
            command.future = asyncio.run_coroutine_threadsafe(self._run(command), self._loop)
        return command

    def get(self, command_id: int) -> Command | None:
        return next((c for c in self._history if c.id == command_id), None)

    def recent(self) -> list[Command]:
        return list(reversed(self._history))

    def active(self) -> list[Command]:
        return [c for c in self._history if c.status in ("queued", "started")]

    async def _run(self, command: Command) -> None:
        assert self._semaphore is not None
        title, handler, wording = self._handlers[command.name]
        async with self._semaphore:
            command.status, command.started = "started", utcnow()
            self._publish(command)
            with live.doing(wording, root=True) if wording else nullcontext() as activity:
                try:
                    if inspect.iscoroutinefunction(handler):
                        result = await handler(command.body)
                    else:
                        result = await asyncio.to_thread(handler, command.body)
                    command.status, command.message = "completed", result
                except Exception as e:  # noqa: BLE001 - a failed command must not take the queue down
                    log.exception("Command %s failed", title)
                    command.status, command.message = "failed", str(e) or type(e).__name__
                if activity is not None:
                    activity.failed = command.status == "failed"
                    activity.outcome = activity.outcome or command.message
            command.ended = utcnow()
            self._publish(command)
        # a command's working set (a refresh's titles, a scan's folders) goes back to the system once it's done; quick
        # ones (processing finished downloads runs with every queue poll) only trim, at most every 20 s
        long = command.started is not None and command.ended is not None and (command.ended - command.started).total_seconds() > 30
        await asyncio.to_thread(memory.release, long)

    @staticmethod
    def _publish(command: Command) -> None:
        broker.publish("command.updated", command.to_dict(), audience="admin")


commands = CommandQueue()
