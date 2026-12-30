"""IRC announces (after Mediarium and autobrr): TorrentLeech posts every new torrent in its IRC announce channel the
moment it's uploaded, so Mastarr can grab it before an RSS sync would see it.

Each TorrentLeech indexer with "Grab from IRC announces" on keeps a connection to irc.torrentleech.org (TLS), signs
in with NickServ when an account password is given, asks TorrentLeech's bot for an invite with the IRC key (Profile >
IRC key), joins #tlannounces and reads the announcer's lines. A movie or TV announce is checked the way RSS sync
checks releases: first without its size; when something wants it, the .torrent is fetched through the indexer (its
signed-in session) for the size, then decided again and grabbed. Disconnects are retried with a growing wait.
The announce line and download link follow autobrr's TorrentLeech definition; the server, channel, announcer and
invite command are settings in case TorrentLeech changes them.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import ssl
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import regex

from mastarr.core.tls import ssl_context
from mastarr.indexers import bencode
from mastarr.indexers.base import IndexerDefinition, db_call
from mastarr.indexers.release import ReleaseInfo

log = logging.getLogger(__name__)

# autobrr's torrentleech.yaml announce line
ANNOUNCE = regex.compile(r"New Torrent Announcement:\s*<([^>]*)>\s*Name:'(.*)' uploaded by '([^']*)'\s*(freeleech)?\s*-\s*(https?://[^/\s]+/)torrent/(\d+)", regex.IGNORECASE)
_FORMATTING = regex.compile(r"\x03\d{0,2}(?:,\d{1,2})?|[\x02\x0f\x16\x1d\x1f]")
MAX_WAIT = 600.0  # seconds between reconnects, at most

# Tests replace these.
open_connection = asyncio.open_connection
sleep = asyncio.sleep


@dataclass
class Announce:
    category: str
    name: str
    freeleech: bool
    base_url: str
    torrent_id: str

    @property
    def media_type(self) -> str | None:
        top = self.category.split("::")[0].strip().lower()
        if top in ("movies", "movie"):
            return "movie"
        if top in ("tv", "tv shows") or self.category.lower().startswith("animation :: anime"):
            return "tv"
        return None


def parse(line: str) -> Announce | None:
    match = ANNOUNCE.search(_FORMATTING.sub("", line))
    if match is None:
        return None
    return Announce(match.group(1).strip(), match.group(2).strip(), bool(match.group(4)), match.group(5), match.group(6))


def release(announce: Announce, definition: IndexerDefinition) -> ReleaseInfo:
    """The release an announce stands for, with the indexer's own download link (its session signs it)."""
    base = str(getattr(definition.settings, "base_url", announce.base_url) or announce.base_url).rstrip("/") + "/"
    categories = [2000] if announce.media_type == "movie" else [5000]
    return ReleaseInfo(
        guid=f"{base}torrent/{announce.torrent_id}",
        title=announce.name,
        download_url=f"{base}download/{announce.torrent_id}/{quote(announce.name)}.torrent",
        info_url=f"{base}torrent/{announce.torrent_id}",
        indexer_id=definition.id,
        indexer=definition.name,
        indexer_priority=definition.priority,
        publish_date=datetime.now(UTC),
        categories=categories,
        download_volume_factor=0.0 if announce.freeleech else 1.0,
        indexer_flags=["freeleech"] if announce.freeleech else [],
    )


def torrent_size(data: bytes) -> int:
    info = bencode.validate_torrent(data)[b"info"]
    if b"length" in info:
        return int(info[b"length"])
    return sum(int(f.get(b"length") or 0) for f in info.get(b"files") or [])


# -- deciding ------------------------------------------------------------------------------------------------------------


async def _wanted(report: ReleaseInfo, media_type: str) -> bool:
    """Would RSS sync take it (its size not known yet)?"""
    if media_type == "movie":
        from mastarr.movies import search as movie_search

        decisions, _ = await movie_search.rss_decisions([report], store=False)
    else:
        from mastarr.tv import search as tv_search

        decisions = await tv_search.rss_decisions([report], store=False)
    return any(d.approved for d in decisions)


async def handle(announce: Announce, definition: IndexerDefinition, timezone: str) -> str:
    """One announce: skipped, not wanted, or grabbed. Returns what happened (for the log and tests)."""
    from mastarr.indexers.service import build

    media_type = announce.media_type
    if media_type is None:
        return "skipped"
    report = release(announce, definition)
    if not await _wanted(report, media_type):
        return "not wanted"
    data = await build(definition, timezone).download(report.download_url or "")
    report = replace(report, size=torrent_size(data), info_hash=bencode.info_hash(data))
    if media_type == "movie":
        from mastarr.movies import search as movie_search

        processed = await movie_search.decide_and_grab([report], "irc")
    else:
        from mastarr.tv import search as tv_search

        processed = await tv_search.decide_and_grab([report], "irc")
    if processed.grabbed:
        log.info("Grabbed %s from TorrentLeech's IRC announce", announce.name)
        return "grabbed"
    return "not wanted"


# -- the IRC connection --------------------------------------------------------------------------------------------------


@dataclass
class Status:
    state: str = "off"  # off | connecting | connected | joined | error
    error: str | None = None
    since: datetime | None = None
    announces: int = 0
    grabbed: int = 0
    last_announce: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "error": self.error,
            "since": self.since.isoformat() if self.since else None,
            "announces": self.announces,
            "grabbed": self.grabbed,
            "last_announce": self.last_announce.isoformat() if self.last_announce else None,
        }


@dataclass
class Listener:
    definition: IndexerDefinition
    timezone: str
    status: Status = field(default_factory=Status)
    task: asyncio.Task[Any] | None = None

    @property
    def settings(self) -> Any:
        return self.definition.settings

    def _set(self, state: str, error: str | None = None) -> None:
        self.status.state, self.status.error, self.status.since = state, error, datetime.now(UTC)

    async def run(self) -> None:
        wait = 15.0
        while True:
            started = time.monotonic()
            try:
                await self._session()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001 - any failure: wait and connect again
                self._set("error", str(e) or type(e).__name__)
                log.warning("TorrentLeech IRC: %s", self.status.error)
            if time.monotonic() - started > 300:
                wait = 15.0  # it was up for a while: start the waits over
            await sleep(wait)
            wait = min(wait * 2, MAX_WAIT)

    async def _session(self) -> None:
        s = self.settings
        self._set("connecting")
        context: ssl.SSLContext | None = ssl_context() if s.irc_tls else None
        reader, writer = await asyncio.wait_for(open_connection(s.irc_server, s.irc_port, ssl=context), 30)

        async def send(line: str) -> None:
            writer.write((line + "\r\n").encode("utf-8"))
            await writer.drain()

        nick = s.irc_nick.strip()
        try:
            await send(f"NICK {nick}")
            await send(f"USER {nick} 0 * :Mastarr")
            while True:
                raw = await asyncio.wait_for(reader.readline(), 360)
                if not raw:
                    raise ConnectionError("TorrentLeech's IRC server closed the connection")
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                prefix, command, params = _split(line)
                if command == "PING":
                    await send(f"PONG :{params[-1] if params else ''}")
                elif command == "001":  # welcome: sign in, ask for the invite, join
                    self._set("connected")
                    if s.irc_password:
                        await send(f"PRIVMSG NickServ :IDENTIFY {s.irc_account.strip() or nick} {s.irc_password}")
                    if s.irc_key and s.irc_invite_command.strip():
                        bot, _, message = s.irc_invite_command.strip().replace("{key}", s.irc_key).partition(" ")
                        await send(f"PRIVMSG {bot} :{message}")
                    await send(f"JOIN {s.irc_channel}")
                elif command == "INVITE" and params and params[-1].lower() == s.irc_channel.lower():
                    await send(f"JOIN {s.irc_channel}")
                elif command == "JOIN" and prefix.split("!")[0] == nick and params and params[0].lower() == s.irc_channel.lower():
                    self._set("joined")
                    log.info("TorrentLeech IRC: reading %s", s.irc_channel)
                elif command == "433":  # nick in use
                    raise ConnectionError(f"The nick {nick} is in use on TorrentLeech's IRC")
                elif command in ("473", "474", "475"):  # invite only, banned, key needed
                    self._set("error", f"Can't join {s.irc_channel}: {params[-1] if params else command}")
                elif command == "PRIVMSG" and params and params[0].lower() == s.irc_channel.lower() and prefix.split("!")[0].lower() == s.irc_announcer.lower():
                    await self._announce(params[-1])
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    async def _announce(self, text: str) -> None:
        announce = parse(text)
        if announce is None:
            return
        self.status.announces += 1
        self.status.last_announce = datetime.now(UTC)
        try:
            outcome = await handle(announce, self.definition, self.timezone)
        except Exception as e:  # noqa: BLE001 - one bad announce mustn't drop the connection
            log.warning("TorrentLeech IRC announce %s: %s", announce.name, e)
            return
        if outcome == "grabbed":
            self.status.grabbed += 1


def _split(line: str) -> tuple[str, str, list[str]]:
    """An IRC line as (prefix, command, params), the trailing parameter last."""
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    trailing = None
    if " :" in line:
        line, _, trailing = line.partition(" :")
    parts = line.split()
    params = parts[1:] + ([trailing] if trailing is not None else [])
    return prefix, (parts[0].upper() if parts else ""), params


# -- the listeners -------------------------------------------------------------------------------------------------------

_listeners: dict[int, Listener] = {}
_loop: asyncio.AbstractEventLoop | None = None


async def start() -> None:
    """At startup: connect the indexers that have announces on."""
    global _loop
    _loop = asyncio.get_running_loop()
    await reload()


def reload_soon() -> None:
    """`reload` from sync code (a route in the threadpool)."""
    if _loop is not None and not _loop.is_closed():
        asyncio.run_coroutine_threadsafe(reload(), _loop)


def wanted(definition: IndexerDefinition) -> bool:
    s = definition.settings
    return definition.enable and bool(getattr(s, "irc_announce", False)) and bool(getattr(s, "irc_nick", "").strip())


async def reload() -> None:
    """Start, restart or stop each indexer's listener to match its settings (after a change, and at startup)."""
    from mastarr.indexers.service import load_definitions

    definitions, timezone = await db_call(lambda db: load_definitions(db, None, filter_blocked=False))
    keep = {d.id: d for d in definitions if wanted(d)}
    for indexer_id in list(_listeners):
        current = _listeners[indexer_id]
        if indexer_id not in keep or keep[indexer_id].settings != current.definition.settings:
            await _stop(indexer_id)
    for indexer_id, definition in keep.items():
        if indexer_id not in _listeners:
            listener = Listener(definition, timezone)
            listener.task = asyncio.get_running_loop().create_task(listener.run(), name=f"irc-{indexer_id}")
            _listeners[indexer_id] = listener


async def _stop(indexer_id: int) -> None:
    listener = _listeners.pop(indexer_id, None)
    if listener is not None and listener.task is not None:
        listener.task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await listener.task


async def stop_all() -> None:
    for indexer_id in list(_listeners):
        await _stop(indexer_id)


def status(indexer_id: int) -> dict[str, Any] | None:
    listener = _listeners.get(indexer_id)
    return listener.status.to_dict() if listener is not None else None
