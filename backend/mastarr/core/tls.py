"""One shared TLS context for outgoing HTTP.

httpx builds a new SSL context (loading the CA bundle) for every client, which costs ~130 ms on
Windows; indexers and the download client create short-lived clients, so they reuse this one.
"""

from __future__ import annotations

import ssl
from functools import cache

import certifi


@cache
def ssl_context() -> ssl.SSLContext:
    return ssl.create_default_context(cafile=certifi.where())
