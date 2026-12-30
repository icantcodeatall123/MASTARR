"""What Mastarr is doing right now, for the sidebar's live line (Mastarr's addition).

Every command and scheduled task runs as an activity (`doing`); the work inside it says what it's on with `step`,
counts through a batch with `progress`, and opens nested activities for the titles it works through. A nested
activity opened with `headline=True` stands for its parent while the parent isn't counting through a batch, so a
"Movie search" for one movie reads "Searching for Heat (1995)". One opened with `line=True` (each title of a batch
search) is a line of its own: shown running in place of its batch, with the batch's count, and listed when it ends.
Changes go out as `live.updated` (admins) at most every
PUBLISH_DELAY seconds; `snapshot()` answers GET /live.
"""

from __future__ import annotations

import asyncio
import itertools
import threading
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mastarr.db import utcnow
from mastarr.realtime import broker

PUBLISH_DELAY = 0.3
RECENT = 20
# a run this quick with nothing to say (a watchlist sync that found no one to sync) stays off the recent list
QUIET_UNDER = 5


@dataclass(eq=False)
class Activity:
    id: int
    title: str
    parent: Activity | None = None
    headline: bool = False
    line: bool = False
    detail: str | None = None
    # a batch: working on the `at`-th of `total`
    at: int | None = None
    total: int | None = None
    outcome: str | None = None
    failed: bool = False
    # came to nothing (an import that wasn't ready): left off the recent list
    forget: bool = False
    started: datetime = field(default_factory=utcnow)
    children: list[Activity] = field(default_factory=list)
    # the nested activities it has had, and the last one's title and final line
    nested: int = 0
    last: tuple[str, str | None] | None = None


_ids = itertools.count(1)
_lock = threading.Lock()
_roots: list[Activity] = []
_recent: deque[dict[str, Any]] = deque(maxlen=RECENT)
_current: ContextVar[Activity | None] = ContextVar("mastarr_live", default=None)
_loop: asyncio.AbstractEventLoop | None = None
_pending = False


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


@contextmanager
def doing(title: str, *, root: bool = False, headline: bool = False, line: bool = False) -> Iterator[Activity]:
    """An activity for the duration of the block, nested under the current one. `root`: on its own even when started
    from inside another (the command queue and the scheduler: a command pushed by one isn't part of it)."""
    parent = None if root else _current.get()
    activity = Activity(next(_ids), title, parent, headline, line)
    with _lock:
        (_roots if parent is None else parent.children).append(activity)
        if parent is not None:
            parent.nested += 1
    token = _current.set(activity)
    _changed()
    try:
        yield activity
    except BaseException:
        activity.failed = True
        raise
    finally:
        _current.reset(token)
        _finish(activity)


def current() -> Activity | None:
    return _current.get()


def step(detail: str | None) -> None:
    """What the current activity is on now (nothing outside one)."""
    activity = _current.get()
    if activity is not None:
        activity.detail = detail
        _changed()


def progress(at: int, total: int) -> None:
    """The current activity is on the `at`-th of `total`."""
    activity = _current.get()
    if activity is not None:
        activity.at, activity.total = at, total
        _changed()


def outcome(text: str | None) -> None:
    """How the current activity ended, shown once it's done (else its last step)."""
    activity = _current.get()
    if activity is not None:
        activity.outcome = text


def note(title: str, detail: str | None = None) -> None:
    """Something done at once (a title added): straight onto the recent list."""
    now = utcnow().isoformat()
    with _lock:
        _recent.appendleft({"id": next(_ids), "title": title, "detail": detail, "failed": False, "started": now, "ended": now})
    _changed()


def _finish(activity: Activity) -> None:
    with _lock:
        parent = activity.parent
        if parent is not None:
            if activity in parent.children:
                parent.children.remove(activity)
            parent.last = (activity.title, activity.outcome or activity.detail) if activity.headline else None
            if activity.line:
                _recent.appendleft(_ended(activity))
        else:
            if activity in _roots:
                _roots.remove(activity)
            said = activity.outcome or activity.detail or activity.nested or activity.failed
            if not activity.forget and (said or (utcnow() - activity.started).total_seconds() >= QUIET_UNDER):
                _recent.appendleft(_ended(activity))
    _changed()


def _ended(root: Activity) -> dict[str, Any]:
    title, detail = root.title, root.outcome or root.detail
    # one headline nested activity was the whole job: say it as that one did
    if root.total is None and root.nested == 1 and root.last is not None:
        title, detail = root.last[0], root.last[1] or detail
    return {"id": root.id, "title": title, "detail": detail, "failed": root.failed, "started": root.started.isoformat(), "ended": utcnow().isoformat()}


def _view(root: Activity) -> dict[str, Any]:
    chain = [root]
    while chain[-1].children:
        chain.append(chain[-1].children[-1])
    lined = next((i for i, a in enumerate(chain) if i > 0 and a.line), None)
    if lined is not None:
        # a title of a batch: its own line, with the batch's count
        head, leaf = chain[lined], chain[-1]
        counter = next((a for a in reversed(chain[:lined]) if a.total), None)
        return {
            "id": head.id,
            "title": head.title,
            "item": " · ".join(a.title for a in chain[lined + 1 :]) or None,
            "detail": leaf.detail,
            "at": counter.at if counter else None,
            "total": counter.total if counter else None,
            "started": head.started.isoformat(),
        }
    while len(chain) > 1 and chain[1].headline and chain[0].total is None:
        chain = chain[1:]
    head, leaf = chain[0], chain[-1]
    return {
        "id": root.id,
        "title": head.title,
        "item": " · ".join(a.title for a in chain[1:]) or None,
        "detail": leaf.detail,
        "at": head.at,
        "total": head.total,
        "started": root.started.isoformat(),
    }


def snapshot() -> dict[str, Any]:
    with _lock:
        return {"running": [_view(a) for a in reversed(_roots)], "recent": list(_recent)}


def _changed() -> None:
    global _pending
    loop = _loop
    if loop is None or loop.is_closed() or not broker.subscriber_count:
        return
    with _lock:
        if _pending:
            return
        _pending = True
    try:
        loop.call_soon_threadsafe(loop.call_later, PUBLISH_DELAY, _publish)
    except RuntimeError:  # the loop closed in between
        _pending = False


def _publish() -> None:
    global _pending
    with _lock:
        _pending = False
    broker.publish("live.updated", snapshot(), audience="admin")


def reset() -> None:
    """Tests: forget everything."""
    global _pending
    with _lock:
        _roots.clear()
        _recent.clear()
        _pending = False
