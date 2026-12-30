"""Transmission: the RPC session handshake, the queue, grabbing, seeding goals and the VPN hooks.

Status and seed-limit cases ported from Radarr src/NzbDrone.Core.Test/Download/DownloadClientTests/TransmissionTests/
TransmissionFixture.cs (Radarr maps a stopped, unfinished torrent to Downloading; Mastarr shows it as Paused).
"""

from __future__ import annotations

import base64
import json
from typing import Any

import httpx
import pytest

from mastarr.downloadclients.base import DownloadClientDefinition
from mastarr.downloadclients.models import DownloadItemStatus, TorrentSeedConfiguration
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import TransmissionSettings
from mastarr.downloadclients.transmission import proxy as transmission_proxy
from mastarr.downloadclients.transmission.client import (
    Transmission,
    parse_version,
    state_of,
)
from mastarr.downloadclients.transmission.proxy import (
    TransmissionProxy,
    TransmissionTorrent,
)
from mastarr.downloadclients.transmission.proxy import (
    TransmissionTorrentStatus as Status,
)

HASH = "CBC2F069FE8BB2F544EAE707D75BCD3DE9DCF951"


class FakeTransmission:
    """Transmission's /transmission/rpc: a 409 with the session id first, then JSON-RPC with that header."""

    def __init__(self, version: str = "4.0.5 (a6fe2a64aa)") -> None:
        self.session_id = "session-1"
        self.session: dict[str, Any] = {
            "rpc-version": "17", "version": version, "download-dir": "/downloads", "seedRatioLimit": 2.0, "seedRatioLimited": False,
            "idle-seeding-limit": 30, "idle-seeding-limit-enabled": False,
        }  # fmt: skip
        self.torrents: list[dict[str, Any]] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/transmission/rpc"
        if request.headers.get("X-Transmission-Session-Id") != self.session_id:
            return httpx.Response(409, headers={"X-Transmission-Session-Id": self.session_id})
        body = json.loads(request.content)
        method, args = body["method"], body.get("arguments") or {}
        self.calls.append((method, args))
        result: dict[str, Any] = {}
        if method == "session-get":
            result = self.session
        elif method == "torrent-get":
            ids = args.get("ids")
            result = {"torrents": [t for t in self.torrents if ids is None or t["hashString"] in ids]}
        elif method == "torrent-set" and "labels" in args:
            for t in self.torrents:
                if t["hashString"] in args["ids"]:
                    t["labels"] = args["labels"]
        elif method in ("torrent-start", "torrent-stop"):
            for t in self.torrents:
                if t["hashString"] in args["ids"]:
                    t["status"] = Status.STOPPED if method == "torrent-stop" else Status.DOWNLOADING
        return httpx.Response(200, json={"result": "success", "arguments": result})

    def add(self, **fields: Any) -> dict[str, Any]:
        torrent = {
            "hashString": HASH.lower(), "name": "Some.Movie.2024.1080p.WEB-DL", "downloadDir": "/downloads/mastarr-movies", "totalSize": 1000,
            "leftUntilDone": 100, "isFinished": False, "eta": 60, "status": Status.DOWNLOADING, "errorString": "", "downloadedEver": 900,
            "uploadedEver": 0, "labels": [], "secondsDownloading": 600, "secondsSeeding": 0, "seedRatioMode": 0, "seedIdleMode": 0,
            "percentDone": 0.9, "rateDownload": 1000, "rateUpload": 0, "metadataPercentComplete": 1,
        }  # fmt: skip
        torrent.update(fields)
        self.torrents.append(torrent)
        return torrent


@pytest.fixture
def server() -> FakeTransmission:
    fake = FakeTransmission()
    transmission_proxy.transport = httpx.MockTransport(fake)
    yield fake
    transmission_proxy.transport = None


def client(remove_completed: bool = True, **settings: Any) -> Transmission:
    definition = DownloadClientDefinition(1, "Transmission", "Transmission", TransmissionSettings(**settings), remove_completed_downloads=remove_completed)
    return Transmission(definition, RemotePathMapper([]), proxy=TransmissionProxy())


async def items(c: Transmission) -> list[Any]:
    return await c.get_items()


async def test_session_id_handshake_and_version(server: FakeTransmission) -> None:
    c = client()
    assert await c.get_version() == "4.0.5 (a6fe2a64aa)"
    server.session_id = "session-2"  # Transmission restarted: a 409 brings the new id
    assert await c.supports_labels()


@pytest.mark.parametrize("raw", ["2.84 ()", "2.84+ ()", "2.84 (other info)", "2.84 (2.84)"])
def test_only_the_version_number_counts(raw: str) -> None:
    assert parse_version(raw) == (2, 84)


async def test_old_transmission_fails_the_test(server: FakeTransmission) -> None:
    server.session["version"] = "2.30 (12345)"
    failures = await client().test()
    assert failures[0].message.startswith("Transmission version should be at least 2.40")


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (Status.STOPPED, DownloadItemStatus.PAUSED),
        (Status.CHECK_WAIT, DownloadItemStatus.DOWNLOADING),
        (Status.CHECK, DownloadItemStatus.DOWNLOADING),
        (Status.QUEUED, DownloadItemStatus.QUEUED),
        (Status.DOWNLOADING, DownloadItemStatus.DOWNLOADING),
        (Status.SEEDING_WAIT, DownloadItemStatus.DOWNLOADING),
        (Status.SEEDING, DownloadItemStatus.DOWNLOADING),
    ],
)
async def test_unfinished_torrents(server: FakeTransmission, status: int, expected: DownloadItemStatus) -> None:
    server.add(status=status, leftUntilDone=1000)
    assert (await items(client()))[0].status == expected


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (Status.STOPPED, DownloadItemStatus.COMPLETED),
        (Status.CHECK_WAIT, DownloadItemStatus.DOWNLOADING),
        (Status.CHECK, DownloadItemStatus.DOWNLOADING),
        (Status.QUEUED, DownloadItemStatus.COMPLETED),
        (Status.SEEDING_WAIT, DownloadItemStatus.COMPLETED),
        (Status.SEEDING, DownloadItemStatus.COMPLETED),
    ],
)
async def test_finished_torrents(server: FakeTransmission, status: int, expected: DownloadItemStatus) -> None:
    server.add(status=status, leftUntilDone=0, isFinished=True, percentDone=1)
    item = (await items(client()))[0]
    assert item.status == expected
    assert not item.can_be_removed and not item.can_move_files  # no seed limits set


async def test_an_error_is_a_warning_and_a_magnet_without_metadata_is_queued(server: FakeTransmission) -> None:
    server.add(errorString="Tracker gave HTTP response code 404", status=Status.STOPPED)
    server.add(hashString="b" * 40, totalSize=0, metadataPercentComplete=0)
    error, magnet = await items(client())
    assert error.status == DownloadItemStatus.WARNING and "404" in (error.message or "")
    assert magnet.status == DownloadItemStatus.QUEUED and magnet.state == "metaDL"


async def test_queue_item_fields(server: FakeTransmission) -> None:
    server.add(uploadedEver=450, peersSendingToUs=3, peersGettingFromUs=1, addedDate=1_760_000_000, name="Some: Movie")
    item = (await items(client()))[0]
    assert item.download_id == HASH and item.category == "mastarr-movies"
    assert item.output_path.full_path == "/downloads/mastarr-movies/Some_ Movie"
    assert (item.total_size, item.remaining_size, item.seed_ratio) == (1000, 100, 0.5)
    assert item.remaining_time is not None and item.remaining_time.total_seconds() == 60
    assert (item.state, item.progress, item.download_speed, item.seeds, item.leechers) == ("downloading", 0.9, 1000, 3, 1)


@pytest.mark.parametrize("eta", [-1, -2])
async def test_negative_eta_is_unknown(server: FakeTransmission, eta: int) -> None:
    server.add(eta=eta)
    assert (await items(client()))[0].remaining_time is None


async def test_labels_pick_mastarrs_torrents_on_transmission_4(server: FakeTransmission) -> None:
    server.add(hashString="a" * 40, labels=["mastarr-movies"], downloadDir="/anywhere")
    server.add(hashString="b" * 40, labels=["Mastarr-TV"], downloadDir="/anywhere")
    server.add(hashString="c" * 40, labels=["other"], downloadDir="/downloads/mastarr-movies")
    found = {i.download_id: i.category for i in await items(client())}
    assert found == {"A" * 40: "mastarr-movies", "B" * 40: "mastarr-tv"}


async def test_category_subfolders_pick_mastarrs_torrents_before_transmission_4(server: FakeTransmission) -> None:
    server.session["version"] = "3.00 (bb6b5a062e)"
    server.add(hashString="a" * 40, downloadDir="/downloads/mastarr-tv/sub", labels=["ignored"])
    server.add(hashString="b" * 40, downloadDir="/downloads/other")
    found = {i.download_id: i.category for i in await items(client())}
    assert found == {"A" * 40: "mastarr-tv"}


async def test_directories_pick_mastarrs_torrents(server: FakeTransmission) -> None:
    server.add(hashString="a" * 40, downloadDir="/media/incoming/movies/subdir")
    server.add(hashString="b" * 40, downloadDir="/downloads")
    c = client(movie_category="", movie_directory="/media/incoming/movies", tv_category="", tv_directory="/media/incoming/tv")
    assert [i.download_id for i in await items(c)] == ["A" * 40]


async def test_without_categories_every_torrent_is_shown(server: FakeTransmission) -> None:
    server.add(hashString="a" * 40, downloadDir="/x")
    server.add(hashString="b" * 40, downloadDir="/y")
    assert len(await items(client(movie_category="", tv_category=""))) == 2


async def test_status_lists_both_download_folders(server: FakeTransmission) -> None:
    info = await client().get_status()
    assert info.is_localhost
    assert [p.full_path for p in info.output_root_folders] == ["/downloads/mastarr-movies", "/downloads/mastarr-tv"]


async def test_grab_goes_in_the_category_folder_with_its_label_and_seed_goals(server: FakeTransmission) -> None:
    c = client()
    added = await c.add_from_torrent_file(HASH, "Some.Show.torrent", b"d4:infod4:name4:testee", "mastarr-tv", [], TorrentSeedConfiguration(ratio=1.5), media_type="tv")
    assert added == HASH
    method, args = next(call for call in server.calls if call[0] == "torrent-add")
    assert args["download-dir"] == "/downloads/mastarr-tv" and args["labels"] == ["mastarr-tv"] and args["paused"] is False
    assert base64.b64decode(args["metainfo"]) == b"d4:infod4:name4:testee"
    assert ("torrent-set", {"ids": [HASH.lower()], "seedRatioLimit": 1.5, "seedRatioMode": 1}) in server.calls


async def test_a_magnet_is_added_by_url(server: FakeTransmission) -> None:
    magnet = f"magnet:?xt=urn:btih:{HASH}&tr=udp://tracker"
    await client(movie_category="", movie_directory="/media/incoming").add_from_magnet_link(HASH, magnet, "", [], None, media_type="movie")
    args = next(a for m, a in server.calls if m == "torrent-add")
    assert args == {"filename": magnet, "paused": False, "download-dir": "/media/incoming"}


def completed(server: FakeTransmission, stopped: bool, ratio: float, seeding_minutes: int = 0, ratio_limit: float | None = None, idle_limit: int | None = None) -> None:
    """PrepareClientToReturnCompletedItem."""
    server.add(
        status=Status.STOPPED if stopped else Status.SEEDING, leftUntilDone=0, isFinished=True, downloadedEver=1000, uploadedEver=int(1000 * ratio),
        secondsSeeding=seeding_minutes * 60, seedRatioMode=1 if ratio_limit is not None else 0, seedRatioLimit=ratio_limit or 0,
        seedIdleMode=1 if idle_limit is not None else 0, seedIdleLimit=idle_limit or 0,
    )  # fmt: skip


def global_limits(server: FakeTransmission, ratio: float | None = None, idle: int | None = None) -> None:
    """GivenGlobalSeedLimits."""
    server.session.update({"seedRatioLimited": ratio is not None, "seedRatioLimit": ratio or 0, "idle-seeding-limit-enabled": idle is not None, "idle-seeding-limit": idle or 0})


@pytest.mark.parametrize(
    ("ratio_goal", "idle_goal", "stopped", "ratio", "seeding", "ratio_limit", "idle_limit", "removable", "movable"),
    [
        (1.0, None, False, 1.0, 0, None, None, False, False),  # max ratio reached and not stopped
        (None, None, True, 1.0, 0, None, None, False, False),  # max ratio not set
        (1.0, None, True, 1.0, 0, None, None, True, True),  # max ratio reached and paused
        (2.0, None, True, 1.0, 0, 0.8, None, True, True),  # overridden max ratio reached and paused
        (0.2, None, True, 0.5, 0, 0.8, None, False, False),  # overridden max ratio not reached and paused
        (None, 20, False, 2.0, 30, None, None, False, False),  # max idle time reached and not paused
        (None, 20, True, 2.0, 20, None, None, True, True),  # max idle time reached and paused
        (None, 40, True, 2.0, 20, None, 10, True, True),  # overridden max idle time reached and paused
        (None, 40, False, 2.0, 20, None, 10, True, False),  # overridden max idle time reached and not paused
        (None, 20, True, 2.0, 30, None, 40, False, False),  # overridden max idle time not reached and paused
        (2.0, 20, False, 1.0, 30, None, None, False, False),  # max idle time reached but ratio not, and not paused
        (2.0, 20, True, 1.0, 30, None, None, True, True),  # max idle time configured and paused
    ],
)
async def test_seeding_goals(
    server: FakeTransmission, ratio_goal: float | None, idle_goal: int | None, stopped: bool, ratio: float, seeding: int,
    ratio_limit: float | None, idle_limit: int | None, removable: bool, movable: bool,
) -> None:  # fmt: skip
    global_limits(server, ratio_goal, idle_goal)
    completed(server, stopped, ratio, seeding, ratio_limit, idle_limit)
    item = (await items(client()))[0]
    assert (item.can_be_removed, item.can_move_files) == (removable, movable)


async def test_a_never_touch_label_keeps_it(server: FakeTransmission) -> None:
    global_limits(server, 1.0)
    server.add(status=Status.STOPPED, leftUntilDone=0, isFinished=True, uploadedEver=2000, downloadedEver=1000, labels=["mastarr-movies", "keep"])
    definition = DownloadClientDefinition(1, "Transmission", "Transmission", TransmissionSettings())
    c = Transmission(definition, RemotePathMapper([]), protected_tags=frozenset({"keep"}), proxy=TransmissionProxy())
    item = (await c.get_items())[0]
    assert not item.seeding_done and not item.can_be_removed


async def test_imported_label_replaces_the_category(server: FakeTransmission) -> None:
    server.add(labels=["mastarr-movies", "hd"])
    c = client(movie_imported_category="mastarr-done")
    item = (await c.get_items())[0]
    assert item.download_client_info is not None and item.download_client_info.has_post_import_category
    await c.mark_item_as_imported(item, "movie")
    assert sorted(server.torrents[0]["labels"]) == ["hd", "mastarr-done"]


async def test_pause_and_resume(server: FakeTransmission) -> None:
    server.add()
    c = client()
    await c.pause_item(HASH)
    assert server.torrents[0]["status"] == Status.STOPPED
    await c.resume_item(HASH)
    assert server.torrents[0]["status"] == Status.DOWNLOADING


def test_states_in_qbittorrents_words() -> None:
    t = TransmissionTorrent
    assert state_of(t(status=Status.DOWNLOADING, rate_download=0, total_size=10, left_until_done=5)) == "stalledDL"
    assert state_of(t(status=Status.SEEDING, rate_upload=10, total_size=10)) == "uploading"
    assert state_of(t(status=Status.STOPPED, total_size=10, left_until_done=0)) == "stoppedUP"
    assert state_of(t(status=Status.CHECK, total_size=10, left_until_done=3)) == "checkingDL"
