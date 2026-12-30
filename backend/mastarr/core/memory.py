"""Handing memory back to the system after big jobs.

Python frees objects into its allocator, and glibc keeps freed pages for reuse instead of returning them, so one large
job (a library refresh, a disk scan) leaves the process that much bigger for good. `release()` runs after commands
and scheduled jobs: a garbage collection when asked for, then glibc's malloc_trim, which returns every free page.
Elsewhere (Windows, macOS, musl) it only collects.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import gc
import logging
import threading
import time

log = logging.getLogger(__name__)

MIN_INTERVAL = 20.0  # seconds between trims: jobs that end together share one

_lock = threading.Lock()
_last = 0.0


def _load_trim():  # a ctypes function, or None without glibc
    try:
        libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6")
        trim = libc.malloc_trim
    except (OSError, AttributeError):
        return None
    trim.argtypes = [ctypes.c_size_t]
    trim.restype = ctypes.c_int
    return trim


_malloc_trim = _load_trim()


def release(collect: bool = False) -> None:
    """Return free memory to the system. `collect`: run a full garbage collection first (after commands, not after
    every small scheduled job, as it pauses the server for a moment). Never raises."""
    global _last
    if not _lock.acquire(blocking=False):
        return
    try:
        now = time.monotonic()
        if not collect and now - _last < MIN_INTERVAL:
            return
        _last = now
        if collect:
            gc.collect()
        if _malloc_trim is not None:
            _malloc_trim(0)  # ctypes lets go of the GIL while glibc walks its arenas
    except Exception:  # housekeeping must never break the job that called it
        log.debug("Releasing memory failed", exc_info=True)
    finally:
        _lock.release()
