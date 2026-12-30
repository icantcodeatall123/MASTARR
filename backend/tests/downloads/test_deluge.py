"""Deluge: logging in to the web UI and its daemon, the queue, grabbing, labels and the VPN hooks.

Status and ratio cases ported from Radarr src/NzbDrone.Core.Test/Download/DownloadClientTests/DelugeTests/
DelugeFixture.cs.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from mastarr.downloadclients.base import DownloadClientDefinition
from mastarr.downloadclients.deluge import client as deluge_client
from mastarr.downloadclients.deluge import proxy as deluge_proxy
from mastarr.downloadclients.deluge.client import Deluge
from mastarr.downloadclients.deluge.proxy import DelugeProxy
from mastarr.downloadclients.deluge.proxy import DelugeTorrentStatus as Status
from mastarr.downloadclients.models import DownloadItemStatus, TorrentSeedConfiguration
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import DelugeSettings

HASH = "cbc2f069fe8bb2f544eae707d75bcd3de9dcf951"


class FakeDeluge:
    """Deluge's web UI at /json: auth.login sets a cookie, the web UI then needs connecting to a daemon."""

    def __init__(self) -> None:
        self.connected = False
        self.label_plugin = True
        self.labels: list[str] = []
        self.torrents: dict[str, dict[str, Any]] = {}
        self.config: dict[str, Any] = {"download_location": "/downloads", "move_completed": False, "move_completed_path": "/downloads/done"}
        self.calls: list[tuple[str, list[Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/json"
        body = json.loads(request.content)
        method, params = body["method"], body["params"]
        if method == "auth.login":
            ok = params == ["deluge"]
            return httpx.Response(200, json={"id": body["id"], "result": ok, "error": None}, headers={"Set-Cookie": "_session_id=abc; Path=/json"} if ok else {})
        if request.headers.get("cookie") != "_session_id=abc":
            return self.error(body, 1, "Not authenticated")
        self.calls.append((method, params))
        result: Any = None
        if method == "web.connected":
            result = self.connected
        elif method == "web.get_hosts":
            result = [["host1", "127.0.0.1", 58846, "localclient"]]
        elif method == "web.connect":
            self.connected = True
        elif not self.connected:
            return self.error(body, 2, "Not connected to a daemon")
        elif method == "system.listMethods":
            result = ["daemon.get_version", "core.pause_torrents", "core.resume_torrents"] + (["label.get_labels", "label.add"] if self.label_plugin else [])
        elif method == "daemon.get_version":
            result = "2.1.1"
        elif method == "core.get_config":
            result = self.config
        elif method == "web.update_ui":
            label = params[1].get("label")
            result = {"torrents": {h: t for h, t in self.torrents.items() if label is None or t.get("label") == label}, "connected": True}
        elif method == "label.get_labels":
            result = self.labels
        elif method == "label.add":
            self.labels.append(params[0])
        elif method == "label.set_torrent":
            self.torrents.setdefault(params[0], {})["label"] = params[1]
        elif method == "label.get_options":
            result = {"apply_move_completed": False, "move_completed": False, "move_completed_path": ""}
        elif method in ("core.add_torrent_file", "core.add_torrent_magnet"):
            result = HASH
            self.torrents[HASH] = {"hash": HASH, "name": "Added", "state": Status.QUEUED}
        elif method in ("core.pause_torrents", "core.resume_torrents"):
            for h in params[0]:
                self.torrents[h]["state"] = Status.PAUSED if method == "core.pause_torrents" else Status.DOWNLOADING
        return httpx.Response(200, json={"id": body["id"], "result": result, "error": None})

    @staticmethod
    def error(body: dict[str, Any], code: int, message: str) -> httpx.Response:
        return httpx.Response(200, json={"id": body["id"], "result": None, "error": {"message": message, "code": code}})

    def add(self, **fields: Any) -> dict[str, Any]:
        torrent = {
            "hash": HASH, "name": "Some.Movie.2024.1080p.WEB-DL", "state": Status.DOWNLOADING, "progress": 10.0, "eta": 120, "message": "OK",
            "is_finished": False, "save_path": "/downloads", "total_size": 1000, "total_done": 100, "time_added": 1_760_000_000.0,
            "active_time": 600, "ratio": 0.0, "is_auto_managed": True, "stop_at_ratio": False, "remove_at_ratio": False, "stop_ratio": 2.0,
            "download_payload_rate": 500, "upload_payload_rate": 0, "num_seeds": 4, "num_peers": 2, "queue": 0, "label": "mastarr-movies",
        }  # fmt: skip
        torrent.update(fields)
        self.torrents[torrent["hash"]] = torrent
        return torrent


@pytest.fixture
def server() -> Iterator[FakeDeluge]:
    fake = FakeDeluge()
    deluge_proxy.transport = httpx.MockTransport(fake)
    deluge_client._reconnected.clear()
    yield fake
    deluge_proxy.transport = None


def client(remove_completed: bool = True, **settings: Any) -> Deluge:
    definition = DownloadClientDefinition(1, "Deluge", "Deluge", DelugeSettings(**settings), remove_completed_downloads=remove_completed)
    return Deluge(definition, RemotePathMapper([]), proxy=DelugeProxy())


async def test_logs_in_and_connects_the_daemon(server: FakeDeluge) -> None:
    assert await client().get_version() == "2.1.1"
    assert server.calls[:3] == [("web.connected", []), ("web.get_hosts", []), ("web.connect", ["host1"])]


async def test_a_wrong_password_fails_the_test(server: FakeDeluge) -> None:
    failures = await client(password="nope").test()
    assert failures[0].property_name == "password" and failures[0].message == "Authentication Failure"


async def test_test_creates_the_labels(server: FakeDeluge) -> None:
    assert await client().test() == []
    assert server.labels == ["mastarr-movies", "mastarr-tv"]


async def test_test_needs_the_label_plugin(server: FakeDeluge) -> None:
    server.label_plugin = False
    failures = await client().test()
    assert failures[0].message == "Label plugin not activated"


@pytest.mark.parametrize(
    ("state", "finished", "expected"),
    [
        (Status.PAUSED, False, DownloadItemStatus.PAUSED),
        (Status.CHECKING, False, DownloadItemStatus.DOWNLOADING),
        (Status.QUEUED, False, DownloadItemStatus.QUEUED),
        (Status.DOWNLOADING, False, DownloadItemStatus.DOWNLOADING),
        (Status.SEEDING, False, DownloadItemStatus.DOWNLOADING),
        (Status.PAUSED, True, DownloadItemStatus.COMPLETED),
        (Status.CHECKING, True, DownloadItemStatus.DOWNLOADING),
        (Status.QUEUED, True, DownloadItemStatus.COMPLETED),
        (Status.SEEDING, True, DownloadItemStatus.COMPLETED),
        (Status.ERROR, False, DownloadItemStatus.WARNING),
    ],
)
async def test_status(server: FakeDeluge, state: str, finished: bool, expected: DownloadItemStatus) -> None:
    server.add(state=state, is_finished=finished)
    assert (await client().get_items())[0].status == expected


@pytest.mark.parametrize(("ratio", "removable"), [(0.5, False), (1.01, True)])
async def test_share_ratio_decides_removal(server: FakeDeluge, ratio: float, removable: bool) -> None:
    server.add(state=Status.PAUSED, is_finished=True, total_done=1000, is_auto_managed=True, stop_at_ratio=True, stop_ratio=1.0, ratio=ratio)
    item = (await client().get_items())[0]
    assert item.status == DownloadItemStatus.COMPLETED
    assert (item.can_move_files, item.can_be_removed) == (removable, removable)


async def test_items_without_a_hash_are_ignored_and_the_daemon_reconnected(server: FakeDeluge) -> None:
    server.add(hash="", name="")
    server.add(hash="b" * 40, state=Status.QUEUED)
    items = await client().get_items()
    assert [i.status for i in items] == [DownloadItemStatus.QUEUED]
    assert ("web.disconnect", []) in server.calls


async def test_queue_item_fields(server: FakeDeluge) -> None:
    server.add(label="mastarr-tv")
    item = (await client().get_items())[0]
    assert item.download_id == HASH.upper() and item.category == "mastarr-tv"
    assert item.output_path.full_path == "/downloads/Some.Movie.2024.1080p.WEB-DL"
    assert (item.total_size, item.remaining_size, item.progress) == (1000, 900, 0.1)
    assert (item.state, item.download_speed, item.seeds, item.leechers, item.queue_position) == ("downloading", 500, 4, 2, 1)
    assert item.remaining_time is not None and item.remaining_time.total_seconds() == 120


async def test_status_output_folders(server: FakeDeluge) -> None:
    server.config.update({"download_location": "/downloads/downloading", "move_completed": True, "move_completed_path": "/downloads/finished"})
    info = await client().get_status()
    assert info.is_localhost and [p.full_path for p in info.output_root_folders] == ["/downloads/finished"]
    info = await client(download_directory="/d/downloading", completed_directory="/d/finished").get_status()
    assert [p.full_path for p in info.output_root_folders] == ["/d/finished"]


async def test_grab_sets_the_label_and_stop_ratio(server: FakeDeluge) -> None:
    added = await client().add_from_torrent_file("X" * 40, "Some.Show.torrent", b"torrent-bytes", "mastarr-tv", [], TorrentSeedConfiguration(ratio=1.5), media_type="tv")
    assert added == HASH.upper()
    method, params = next(c for c in server.calls if c[0] == "core.add_torrent_file")
    assert params[0] == "Some.Show.torrent" and base64.b64decode(params[1]) == b"torrent-bytes"
    assert params[2] == {"add_paused": False, "remove_at_ratio": False}
    assert ("core.set_torrent_options", [[HASH], {"stop_ratio": 1.5, "stop_at_ratio": 1}]) in server.calls
    assert server.torrents[HASH]["label"] == "mastarr-tv"


async def test_imported_label(server: FakeDeluge) -> None:
    server.add()
    c = client(movie_imported_category="mastarr-done")
    await c.mark_item_as_imported((await c.get_items())[0], "movie")
    assert server.torrents[HASH]["label"] == "mastarr-done"


async def test_pause_and_resume(server: FakeDeluge) -> None:
    server.add()
    c = client()
    await c.pause_item(HASH.upper())
    assert server.torrents[HASH]["state"] == Status.PAUSED
    await c.resume_item(HASH.upper())
    assert server.torrents[HASH]["state"] == Status.DOWNLOADING
