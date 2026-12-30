"""How paths look in the UI (Mastarr's addition for Docker).

Inside its container Mastarr works with /data and the NAS shares it mounts at /nas/<letter>, but on the user's PC the
same folders are M:\\... . Each NAS share shows as its drive letter, and /data as DATA_SHOWN_AS when that's set: every
path the API and the live updates send starts with that instead, in its own separators, and paths typed in the UI (or
sent back from a list) are turned back before Mastarr reads them. The database, the logs on disk and the download
client's remote path mappings keep the real paths.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, MutableMapping
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode

import regex

from mastarr.core import fastjson
from mastarr.core.config import get_env

INSIDE = "/data"
# where a path inside text ends
_PATH_END = regex.compile(r"[\"'\n\r\t<>|]")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class PathView:
    """One folder inside the container and how the UI shows it."""

    def __init__(self, shown: str, inside: str = INSIDE) -> None:
        self.inside = inside.rstrip("/")
        # the folder at the start of a path inside some text ("Imported /data/Movies/X"), not in the middle of another
        self._embedded = regex.compile(r"(?<![\w./\\])" + regex.escape(self.inside) + r"(?=/|$|[\s\"'),;\]])")
        self.windows = (len(shown) >= 2 and shown[1] == ":") or shown.startswith("\\\\")
        self.sep = "\\" if self.windows else "/"
        self.shown = shown.replace("/", "\\").rstrip("\\") if self.windows else shown.rstrip("/")
        # the shown root as typed back: any separator, any case for a drive letter
        self._back = regex.compile(r"^" + regex.escape(self.shown).replace(r"\\", r"[\\/]") + r"(?=[\\/]|$)", regex.I if self.windows else 0)

    # -- out: /data -> M:\ --

    def path_to_ui(self, value: str) -> str | None:
        """A whole path under the folder as the UI shows it; None when it isn't one."""
        if value == self.inside or value == self.inside + "/":
            return self.shown + self.sep if self.windows and self.shown.endswith(":") else (self.shown or self.sep)
        if value.startswith(self.inside + "/"):
            return self.shown + value[len(self.inside) :].replace("/", self.sep)
        return None

    def text_to_ui(self, value: str) -> str:
        """A string with the folder's paths in it (whole, or inside a message) as the UI shows it."""
        whole = self.path_to_ui(value)
        if whole is not None:
            return whole
        if self.inside not in value:
            return value
        out, last = [], 0
        for match in self._embedded.finditer(value):
            out.append(value[last : match.start()])
            end = _PATH_END.search(value, match.end())
            stop = end.start() if end else len(value)
            following = self._embedded.search(value, match.end())
            if following is not None and following.start() < stop:
                stop = following.start()
            out.append(self.shown + value[match.end() : stop].replace("/", self.sep))
            last = stop
        out.append(value[last:])
        return "".join(out)

    def to_ui(self, value: Any) -> Any:
        return _walk(value, self.text_to_ui)

    # -- in: M:\ -> /data --

    def path_from_ui(self, value: str) -> str:
        match = self._back.match(value)
        if match is None:
            return value
        rest = value[match.end() :].replace("\\", "/")
        return self.inside + ("/" + rest.lstrip("/") if rest.strip("/") else "")

    def from_ui(self, value: Any) -> Any:
        return _walk(value, self.path_from_ui)


class PathViews:
    """Every folder the UI shows differently: the NAS shares and /data."""

    def __init__(self, views: list[PathView]) -> None:
        self.views = views
        self.inside = tuple(v.inside for v in views)

    def text_to_ui(self, value: str) -> str:
        for v in self.views:
            whole = v.path_to_ui(value)
            if whole is not None:
                return whole
        if not any(prefix in value for prefix in self.inside):
            return value
        for v in self.views:
            value = v.text_to_ui(value)
        return value

    def path_from_ui(self, value: str) -> str:
        for v in self.views:
            moved = v.path_from_ui(value)
            if moved != value:
                return moved
        return value

    def to_ui(self, value: Any) -> Any:
        return _walk(value, self.text_to_ui)

    def from_ui(self, value: Any) -> Any:
        return _walk(value, self.path_from_ui)


def _walk(value: Any, change: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return change(value)
    if isinstance(value, list):
        return [_walk(v, change) for v in value]
    if isinstance(value, dict):
        return {k: _walk(v, change) for k, v in value.items()}
    return value


_shares: tuple[tuple[str, str], ...] = ()  # (mount point, shown as) for each NAS share (mastarr.nas)


def set_shares(shares: list[tuple[str, str]]) -> None:
    global _shares
    _shares = tuple(shares)


@lru_cache(maxsize=4)
def _views(data_shown_as: str, shares: tuple[tuple[str, str], ...]) -> PathViews | None:
    views = [PathView(shown, inside) for inside, shown in shares]
    if data_shown_as.strip():
        views.append(PathView(data_shown_as))
    return PathViews(views) if views else None


def view() -> PathViews | None:
    return _views(get_env().data_shown_as, _shares)


def outgoing(data: Any) -> Any:
    """Live updates (realtime): their payloads as the UI shows paths."""
    v = view()
    return v.to_ui(data) if v is not None else data


class PathViewMiddleware:
    """Rewrites /api JSON both ways, and query strings on the way in."""

    def __init__(self, app: Callable[[Scope, Receive, Send], Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        v = view()
        if v is None or scope["type"] != "http" or not scope.get("path", "").startswith("/api/"):
            await self.app(scope, receive, send)
            return
        if scope.get("query_string"):
            pairs = parse_qsl(scope["query_string"].decode("latin-1"), keep_blank_values=True)
            scope = {**scope, "query_string": urlencode([(k, v.path_from_ui(value)) for k, value in pairs]).encode("latin-1")}
        headers = {k.lower(): val for k, val in scope.get("headers", [])}
        if headers.get(b"content-type", b"").startswith(b"application/json"):
            receive = await _rewritten_body(receive, v)
            scope = {**scope, "headers": [(k, val) for k, val in scope["headers"] if k.lower() != b"content-length"]}
        await self.app(scope, receive, _rewriting_send(send, v))


async def _rewritten_body(receive: Receive, v: PathViews) -> Receive:
    chunks: list[bytes] = []
    while True:
        message = await receive()
        if message["type"] != "http.request":
            break
        chunks.append(message.get("body", b""))
        if not message.get("more_body"):
            break
    body = b"".join(chunks)
    try:
        body = json.dumps(v.from_ui(json.loads(body))).encode() if body else body
    except ValueError:
        pass
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


BIG = 64 * 1024  # bytes of JSON rewritten in a thread rather than on the event loop


def _to_ui(body: bytes, v: PathViews) -> bytes:
    return fastjson.dumps(v.to_ui(fastjson.loads(body)))


def _rewriting_send(send: Send, v: PathViews) -> Send:
    start: Message | None = None
    chunks: list[bytes] = []

    async def wrapped(message: Message) -> None:
        nonlocal start
        if message["type"] == "http.response.start":
            content_type = dict(message.get("headers", [])).get(b"content-type", b"")
            if content_type.startswith(b"application/json"):
                start = message
                return
            await send(message)
            return
        if start is None or message["type"] != "http.response.body":
            await send(message)
            return
        chunks.append(message.get("body", b""))
        if message.get("more_body"):
            return
        body = b"".join(chunks)
        if any(prefix.encode() in body for prefix in v.inside):
            try:
                # a library list is megabytes: rewrite it in a thread, so the event loop (realtime, every other
                # request) doesn't wait on it
                body = await asyncio.to_thread(_to_ui, body, v) if len(body) > BIG else _to_ui(body, v)
            except ValueError:
                pass
        headers = [(k, val) for k, val in start.get("headers", []) if k.lower() != b"content-length"]
        headers.append((b"content-length", str(len(body)).encode()))
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": body, "more_body": False})

    return wrapped
