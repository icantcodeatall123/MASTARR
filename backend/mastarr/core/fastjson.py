"""JSON through orjson (Mastarr's): several times faster than the standard library where it adds up, the database's
JSON columns (a Movies list reads tens of thousands), the library lists and the API's path rewriting.

Reading falls back to the standard library for what orjson refuses (NaN or Infinity written by json.dumps, integers
past 64 bits), so nothing stored stays unreadable. Writing gives compact UTF-8 like json.dumps(..., separators=(",",
":"), ensure_ascii=False); the database's columns are still written by json.dumps (their text stays as it was).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import orjson


def loads(data: str | bytes) -> Any:
    try:
        return orjson.loads(data)
    except orjson.JSONDecodeError:
        return json.loads(data)


def dumps(value: Any, default: Callable[[Any], Any] | None = None) -> bytes:
    """Compact UTF-8 JSON. Dates, enums and dataclasses are written as json.dumps' callers write them (isoformat,
    value, fields); int dict keys as strings, as json.dumps does."""
    try:
        return orjson.dumps(value, default=default, option=orjson.OPT_NON_STR_KEYS)
    except orjson.JSONEncodeError:  # e.g. an integer past 64 bits
        return json.dumps(value, default=default, ensure_ascii=False, separators=(",", ":")).encode()
