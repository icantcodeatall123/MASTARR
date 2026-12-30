"""Kept-alive HTTP clients for APIs Mastarr calls many times in a row (TMDB, TVmaze).

A new client per request means a new connection and TLS handshake every time (~45 ms to TMDB), and a library refresh
makes thousands of requests. An httpx client belongs to the event loop it was first used on, so there's one per loop.
Idle connections close after httpx's keep-alive expiry (5 seconds), so nothing stays open between jobs.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Callable

import httpx


class SharedClient:
    def __init__(self, factory: Callable[[], httpx.AsyncClient]) -> None:
        self._factory = factory
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, tuple[object, httpx.AsyncClient]] = weakref.WeakKeyDictionary()

    def get(self, key: object = None) -> httpx.AsyncClient:
        """The running loop's client. A different `key` (the module's test transport) makes a new one."""
        loop = asyncio.get_running_loop()
        found = self._clients.get(loop)
        if found is not None and found[0] is key and not found[1].is_closed:
            return found[1]
        client = self._factory()
        self._clients[loop] = (key, client)
        return client
