"""Answers worth keeping a little while (Mastarr's): the sums over the whole library behind the Dashboard and a few
pages (Library Makeup, the achievements, Wanted's totals, Server Stats' Wrapped...), each taking a tenth of a second or
more to work out. One is kept until the library changes (`library_cache.generation()`: a commit to any table its lists
read) or for its `ttl` in seconds, whichever comes first; what changes elsewhere (the history, Plex's plays) is caught
by the ttl. Only one request works a key out at a time; the others asking meanwhile get its answer.

Kept answers are shared: callers return them as they are and never change them. Off in tests (`enabled`), which
read fresh answers; tests/test_memo.py turns it on.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from mastarr import library_cache

enabled = True
_kept: dict[str, tuple[float, int, Any]] = {}  # key -> (worked out at, library generation, answer)
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


def cached[T](key: str, compute: Callable[[], T], ttl: float, *, library: bool = True) -> T:
    """`compute()`'s answer, kept for `ttl` seconds (and, with `library`, until the library changes)."""
    if not enabled:
        return compute()
    hit = _fresh(key, ttl, library)
    if hit is not None:
        return hit[2]
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        hit = _fresh(key, ttl, library)
        if hit is not None:
            return hit[2]
        at = library_cache.generation()
        value = compute()
        _kept[key] = (time.monotonic(), at, value)
        return value


def _fresh(key: str, ttl: float, library: bool) -> tuple[float, int, Any] | None:
    hit = _kept.get(key)
    if hit is None or time.monotonic() - hit[0] >= ttl or (library and hit[1] != library_cache.generation()):
        return None
    return hit


PLAYS = ("wrapped", "superlatives", "gave_up", "watchnow", "achievements")  # what new plays or names change


def forget(*prefixes: str) -> None:
    """Drop what's kept under these keys (or keys starting with them): what they sum up just changed."""
    for key in [k for k in _kept if any(k == p or k.startswith(f"{p}:") for p in prefixes)]:
        _kept.pop(key, None)


def clear() -> None:
    _kept.clear()
