"""Scheduled tasks on APScheduler (asyncio).

Tasks are registered with `scheduler.register(...)`. Like Radarr's TaskManager, the next run is
derived from the persisted last execution, so a restart doesn't re-run every task immediately.
Runs are serialised per task and capped globally by a semaphore; sync task functions run in a
worker thread so they never block the event loop.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from mastarr import live as live_line
from mastarr.core import memory
from mastarr.db import session_scope
from mastarr.models import ScheduledTask
from mastarr.realtime import broker

log = logging.getLogger(__name__)

TaskFunc = Callable[[], Awaitable[Any]] | Callable[[], Any]

MAX_CONCURRENT_TASKS = 4
LONG_TASK_MS = 30_000  # a job this long collects garbage before its memory goes back


@dataclass
class TaskDef:
    name: str
    title: str
    # None: off (Settings > Schedules); it still runs when started by hand.
    interval: timedelta | None
    func: TaskFunc
    # Short-interval pollers (download monitoring, VPN health) don't persist every run.
    persist: bool = True
    run_on_start: bool = False
    # how the sidebar's live line says it's running (None: not shown, for pollers)
    live: str | None = None
    running: bool = field(default=False, init=False)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)
    # In-memory copy of the last run, used for tasks that don't persist every run.
    last_execution: datetime | None = field(default=None, init=False)
    last_duration_ms: int | None = field(default=None, init=False)
    last_status: str | None = field(default=None, init=False)


class TaskScheduler:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskDef] = {}
        self._scheduler: AsyncIOScheduler | None = None
        self._semaphore = asyncio.Semaphore(MAX_CONCURRENT_TASKS)
        self._background: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    # -- registration -------------------------------------------------------------------
    def register(
        self,
        name: str,
        title: str,
        interval: timedelta | None,
        func: TaskFunc,
        *,
        persist: bool = True,
        run_on_start: bool = False,
        live: str | bool = True,
    ) -> None:
        """`live`: how the live line says it's running ("Syncing Plex watchlists"; True: the title, False: not shown)."""
        wording = title if live is True else (live or None)
        self._tasks[name] = TaskDef(name, title, interval, func, persist=persist, run_on_start=run_on_start, live=wording)
        if self._scheduler is not None:
            self._schedule(self._tasks[name], self._last_executions().get(name))

    def get(self, name: str) -> TaskDef | None:
        return self._tasks.get(name)

    def reschedule(self, name: str, interval: timedelta | None) -> None:
        """A new interval (None: off) from now on; the next run counts from the last one."""
        task = self._tasks[name]
        if task.interval == interval:
            return
        task.interval = interval
        if self._scheduler is None:
            return
        if self._scheduler.get_job(name) is not None:
            self._scheduler.remove_job(name)
        self._schedule(task, self._last_executions().get(name) or task.last_execution)

    # -- lifecycle ----------------------------------------------------------------------
    def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._scheduler = AsyncIOScheduler(timezone=UTC, event_loop=self._loop)
        last = self._last_executions()
        for task in self._tasks.values():
            self._schedule(task, last.get(task.name))
        self._scheduler.start()
        for task in self._tasks.values():
            if task.run_on_start and task.interval is not None:
                self.run_now(task.name)

    async def shutdown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
        for bg in list(self._background):
            bg.cancel()

    def _schedule(self, task: TaskDef, last_execution: datetime | None) -> None:
        assert self._scheduler is not None
        if task.interval is None:
            return
        now = datetime.now(UTC)
        next_run = now + timedelta(seconds=5)
        if task.run_on_start:
            # start() runs it now, which covers this interval.
            next_run = now + task.interval
        elif last_execution is not None:
            due = last_execution + task.interval
            next_run = max(due, next_run)
        self._scheduler.add_job(
            self._run,
            trigger=IntervalTrigger(seconds=task.interval.total_seconds(), start_date=next_run),
            args=[task.name],
            id=task.name,
            replace_existing=True,
            max_instances=1,
            coalesce=True,
            misfire_grace_time=None,
        )

    @staticmethod
    def _last_executions() -> dict[str, datetime]:
        with session_scope() as db:
            rows = db.query(ScheduledTask).all()
            return {r.name: _aware(r.last_execution) for r in rows if r.last_execution}

    # -- running ------------------------------------------------------------------------
    def run_now(self, name: str) -> bool:
        """Queue an immediate run. Returns False if the task is unknown."""
        if name not in self._tasks or self._loop is None:
            return False
        try:
            in_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            in_loop = False
        if in_loop:
            bg = self._loop.create_task(self._run(name))
            self._background.add(bg)
            bg.add_done_callback(self._background.discard)
        else:
            # Called from a sync route handler running in the threadpool.
            asyncio.run_coroutine_threadsafe(self._run(name), self._loop)
        return True

    async def _run(self, name: str) -> None:
        task = self._tasks[name]
        if task.lock.locked():
            log.debug("Task %s already running; skipping", name)
            return
        async with task.lock, self._semaphore:
            task.running = True
            started = datetime.now(UTC)
            broker.publish("task.status", {"name": name, "running": True})
            t0 = time.perf_counter()
            status, error = "success", None
            try:
                with live_line.doing(task.live, root=True) if task.live else nullcontext():
                    if inspect.iscoroutinefunction(task.func):
                        await task.func()
                    else:
                        await asyncio.to_thread(task.func)
            except Exception as exc:  # noqa: BLE001 (a failing task must not kill the scheduler)
                status, error = "failed", f"{type(exc).__name__}: {exc}"
                log.exception("Task %s failed", task.title)
            except asyncio.CancelledError:
                # Mastarr is shutting down mid-run: the task picks up where it left off next time
                log.info("Task %s stopped by shutdown", task.title)
                return
            finally:
                task.running = False
            duration_ms = int((time.perf_counter() - t0) * 1000)
            task.last_execution, task.last_duration_ms, task.last_status = datetime.now(UTC), duration_ms, status
            if task.persist or status == "failed":
                await asyncio.to_thread(self._record, task, started, duration_ms, status, error)
            broker.publish(
                "task.status",
                {"name": name, "running": False, "status": status, "duration_ms": duration_ms},
            )
            # what the job allocated goes back to the system (at most every 20 s; a long one collects first)
            await asyncio.to_thread(memory.release, duration_ms > LONG_TASK_MS)

    @staticmethod
    def _record(task: TaskDef, started: datetime, duration_ms: int, status: str, error: str | None) -> None:
        with session_scope() as db:
            row = db.get(ScheduledTask, task.name)
            if row is None:
                row = ScheduledTask(name=task.name, interval_seconds=0)
                db.add(row)
            row.interval_seconds = int(task.interval.total_seconds()) if task.interval else 0
            row.last_start = started
            row.last_execution = datetime.now(UTC)
            row.last_duration_ms = duration_ms
            row.last_status = status
            row.last_error = error

    # -- status -------------------------------------------------------------------------
    def status(self) -> list[dict[str, Any]]:
        with session_scope() as db:
            rows = {r.name: r for r in db.query(ScheduledTask).all()}
        result = []
        for task in self._tasks.values():
            row = rows.get(task.name)
            if not task.persist and task.last_execution is not None:
                row = None  # in-memory state is newer than any persisted failure
            job = self._scheduler.get_job(task.name) if self._scheduler else None
            result.append(
                {
                    "name": task.name,
                    "title": task.title,
                    "interval_seconds": int(task.interval.total_seconds()) if task.interval else None,
                    "running": task.running,
                    "last_execution": _aware(row.last_execution) if row else task.last_execution,
                    "last_duration_ms": row.last_duration_ms if row else task.last_duration_ms,
                    "last_status": row.last_status if row else task.last_status,
                    "last_error": row.last_error if row else None,
                    "next_run": job.next_run_time if job else None,
                }
            )
        return result


def _aware(value: datetime | None) -> datetime | None:
    # SQLite drops tzinfo; everything we store is UTC.
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


scheduler = TaskScheduler()
