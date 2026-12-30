"""TorrentLeech's IRC announces (mastarr/indexers/announce.py)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from mastarr.indexers import announce
from mastarr.indexers.base import IndexerDefinition
from mastarr.indexers.settings import TorrentLeechSettings
from tests.movies.test_api import torrent

LINE = "New Torrent Announcement: <Movies :: Bluray>  Name:'Heat 1995 1080p BluRay x264-GRP' uploaded by 'Anonymous' freeleech -  https://www.torrentleech.org/torrent/263302"


def definition(**settings: Any) -> IndexerDefinition:
    base = {"username": "me", "password": "pw", "irc_announce": True, "irc_nick": "me_bot", "irc_password": "nickpass", "irc_key": "KEY123"}
    return IndexerDefinition(id=7, name="TorrentLeech", implementation="TorrentLeech", settings=TorrentLeechSettings(**{**base, **settings}))


def test_announce_lines() -> None:
    found = announce.parse("\x0303" + LINE + "\x03")  # IRC colours are dropped
    assert found is not None
    assert (found.category, found.name, found.freeleech, found.torrent_id, found.media_type) == ("Movies :: Bluray", "Heat 1995 1080p BluRay x264-GRP", True, "263302", "movie")
    tv = announce.parse("New Torrent Announcement: <TV :: Episodes HD>  Name:'Show S01E01 1080p WEB h264-GRP' uploaded by 'x' -  https://www.torrentleech.org/torrent/5")
    assert tv is not None and tv.media_type == "tv" and not tv.freeleech
    assert announce.parse("New Torrent Announcement: <Games :: PC>  Name:'Game' uploaded by 'x' -  https://www.torrentleech.org/torrent/6").media_type is None  # type: ignore[union-attr]
    assert announce.parse("hello") is None

    release = announce.release(found, definition())
    assert release.download_url == "https://www.torrentleech.org/download/263302/Heat%201995%201080p%20BluRay%20x264-GRP.torrent"
    assert release.indexer_id == 7 and release.download_volume_factor == 0.0 and release.categories == [2000]


def test_an_announce_is_grabbed_with_its_size(monkeypatch: pytest.MonkeyPatch) -> None:
    from mastarr.indexers import service
    from mastarr.movies import search as movie_search

    data = torrent("Heat 1995 1080p BluRay x264-GRP")
    downloaded: list[str] = []
    grabbed: list[Any] = []

    class FakeIndexer:
        async def download(self, link: str) -> bytes:
            downloaded.append(link)
            return data

    class Processed:
        def __init__(self, grabbed: list[Any]) -> None:
            self.grabbed = grabbed

    async def wanted(report: Any, media_type: str) -> bool:
        assert report.size == 0  # decided before the .torrent is fetched
        return True

    async def decide_and_grab(reports: list[Any], source: str) -> Processed:
        grabbed.extend(reports)
        return Processed(reports)

    monkeypatch.setattr(announce, "_wanted", wanted)
    monkeypatch.setattr(service, "build", lambda d, tz="UTC": FakeIndexer())
    monkeypatch.setattr(movie_search, "decide_and_grab", decide_and_grab)
    found = announce.parse(LINE)
    assert found is not None
    assert asyncio.run(announce.handle(found, definition(), "UTC")) == "grabbed"
    assert downloaded and grabbed[0].size == 1 and grabbed[0].info_hash


class FakeIrc:
    """A server's lines, then the connection closes; what the client sends is kept."""

    def __init__(self, lines: list[str]) -> None:
        self.reader = asyncio.StreamReader()
        for line in lines:
            self.reader.feed_data((line + "\r\n").encode())
        self.reader.feed_eof()
        self.sent: list[str] = []

    def write(self, data: bytes) -> None:
        self.sent += data.decode().splitlines()

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        return None

    async def wait_closed(self) -> None:
        return None


def test_the_irc_session(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    irc: FakeIrc | None = None

    async def connect(host: str, port: int, ssl: Any = None) -> tuple[Any, Any]:
        nonlocal irc
        assert (host, port, ssl is not None) == ("irc.torrentleech.org", 7021, True)
        irc = FakeIrc(
            [
                ":server 001 me_bot :Welcome",
                "PING :abc",
                ":TL-Monkey!b@h INVITE me_bot :#tlannounces",
                ":me_bot!u@h JOIN #tlannounces",
                ":someone!u@h PRIVMSG #tlannounces :" + LINE,  # not the announcer
                ":_AnnounceBot_!b@h PRIVMSG #tlannounces :" + LINE,
            ]
        )
        return irc.reader, irc

    async def handle(found: announce.Announce, d: IndexerDefinition, tz: str) -> str:
        seen.append(found.name)
        return "grabbed"

    monkeypatch.setattr(announce, "open_connection", connect)
    monkeypatch.setattr(announce, "handle", handle)
    listener = announce.Listener(definition(), "UTC")
    with pytest.raises(ConnectionError):
        asyncio.run(listener._session())
    assert irc is not None
    assert irc.sent[:2] == ["NICK me_bot", "USER me_bot 0 * :Mastarr"]
    assert "PRIVMSG NickServ :IDENTIFY me_bot nickpass" in irc.sent and "PRIVMSG TL-Monkey :!invite KEY123" in irc.sent
    assert "PONG :abc" in irc.sent and irc.sent.count("JOIN #tlannounces") == 2  # after the welcome and the invite
    assert seen == ["Heat 1995 1080p BluRay x264-GRP"]
    assert (listener.status.state, listener.status.announces, listener.status.grabbed) == ("joined", 1, 1)
