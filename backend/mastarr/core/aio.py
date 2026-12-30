"""asyncio helpers for bulk jobs."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import TypeVar

T = TypeVar("T")
R = TypeVar("R")


async def prefetch(items: Iterable[T], fetch: Callable[[T], Awaitable[R]], ahead: int) -> AsyncIterator[tuple[T, R]]:
    """(item, await fetch(item)) in order, with the next `ahead` items already being fetched: a bulk job's network
    waits (TMDB, TVmaze) overlap the database and disk work done for the items before them, which stays one at a time."""
    iterator = iter(items)
    pending: deque[tuple[T, asyncio.Future[R]]] = deque()

    def fill() -> None:
        while len(pending) < ahead:
            try:
                item = next(iterator)
            except StopIteration:
                return
            pending.append((item, asyncio.ensure_future(fetch(item))))

    fill()
    try:
        while pending:
            item, future = pending.popleft()
            fill()
            yield item, await future
    finally:
        for _, future in pending:
            future.cancel()
