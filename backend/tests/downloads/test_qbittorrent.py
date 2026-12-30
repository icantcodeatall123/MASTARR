"""Radarr Download/DownloadClientTests/QBittorrentTests/QBittorrentFixture (+ DownloadClientFixtureBase).

Moq setups on IQBittorrentProxy become a FakeProxy; the indexer download is a FakeIndexer, since
Mastarr's grab path fetches the .torrent through the indexer (Prowlarr's Download handles redirects).
Skipped: the RecentMoviePriority/OlderMoviePriority tests (priority isn't ported yet; see docs/PORTING.md).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from mastarr.downloadclients.models import DownloadClientItem, DownloadItemStatus
from mastarr.downloadclients.qbittorrent.client import DownloadClientDefinition, QBittorrent
from mastarr.downloadclients.qbittorrent.proxy import (
    QBittorrentLabel,
    QBittorrentMaxRatioAction,
    QBittorrentPreferences,
    QBittorrentTorrent,
    QBittorrentTorrentFile,
    QBittorrentTorrentProperties,
)
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import QBittorrentSettings
from mastarr.indexers import bencode
from mastarr.indexers.exceptions import ReleaseDownloadException
from mastarr.indexers.release import ReleaseInfo

from .test_remote_path_mappings import as_os_agnostic

TITLE = "Droned.1998.1080p.WEB-DL-DRONE"
DOWNLOAD_URL = "http://somewhere.com/Droned.1998.1080p.WEB-DL-DRONE.ext"


def _bencode(value: Any) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    return b"d" + b"".join(_bencode(k) + _bencode(v) for k, v in sorted(value.items())) + b"e"


TORRENT = _bencode({"announce": "http://tracker/announce", "info": {"length": 1, "name": TITLE, "piece length": 16384, "pieces": b"a" * 20}})
TORRENT_HASH = bencode.info_hash(TORRENT).upper()


class FakeProxy:
    def __init__(self) -> None:
        self.version: tuple[int, ...] = (2, 11, 0)
        self.config = QBittorrentPreferences(dht=True)
        self.torrents: list[QBittorrentTorrent] = []
        self.properties: dict[str, QBittorrentTorrentProperties] = {}
        self.files: dict[str, list[QBittorrentTorrentFile]] = {}
        self.labels: dict[str, QBittorrentLabel] = {}
        self.calls: list[tuple[str, tuple[Any, ...]]] = []
        self.on_add: Any = None
        self.fail_add = False

    async def get_api_version(self, settings: QBittorrentSettings) -> tuple[int, ...]:
        return self.version

    async def get_version(self, settings: QBittorrentSettings) -> str:
        return "5.0.0"

    async def get_config(self, settings: QBittorrentSettings) -> QBittorrentPreferences:
        return self.config

    async def get_torrents(self, settings: QBittorrentSettings, category: str | None = None) -> list[QBittorrentTorrent]:
        self.calls.append(("get_torrents", (category,)))
        return list(self.torrents)

    async def is_torrent_loaded(self, hash_: str, settings: QBittorrentSettings) -> bool:
        return any(t.hash.lower() == hash_ for t in self.torrents)

    async def get_torrent_properties(self, hash_: str, settings: QBittorrentSettings) -> QBittorrentTorrentProperties:
        self.calls.append(("get_torrent_properties", (hash_,)))
        return self.properties[hash_]

    async def get_torrent_files(self, hash_: str, settings: QBittorrentSettings) -> list[QBittorrentTorrentFile]:
        return self.files.get(hash_, [])

    async def add_torrent_from_url(self, url: str, seed: Any, settings: QBittorrentSettings, category: str, tags: list[str]) -> None:
        self.calls.append(("add_torrent_from_url", (url, seed, category, tags)))
        if self.fail_add:
            raise RuntimeError("add failed")
        if self.on_add:
            self.on_add()

    async def add_torrent_from_file(self, filename: str, content: bytes, seed: Any, settings: QBittorrentSettings, category: str, tags: list[str]) -> None:
        self.calls.append(("add_torrent_from_file", (filename, seed, category, tags)))
        if self.fail_add:
            raise RuntimeError("add failed")
        if self.on_add:
            self.on_add()

    async def get_labels(self, settings: QBittorrentSettings) -> dict[str, QBittorrentLabel]:
        return dict(self.labels)

    async def add_label(self, label: str, settings: QBittorrentSettings) -> None:
        self.labels[label] = QBittorrentLabel(label, "")

    async def set_force_start(self, hash_: str, enabled: bool, settings: QBittorrentSettings) -> None:
        self.calls.append(("set_force_start", (hash_, enabled)))

    async def set_torrent_seeding_configuration(self, hash_: str, seed: Any, settings: QBittorrentSettings) -> None:
        self.calls.append(("set_torrent_seeding_configuration", (hash_, seed)))

    async def remove_torrent(self, hash_: str, remove_data: bool, settings: QBittorrentSettings) -> None:
        self.calls.append(("remove_torrent", (hash_, remove_data)))

    def called(self, name: str) -> list[tuple[Any, ...]]:
        return [args for n, args in self.calls if n == name]


class FakeSelector:
    def __init__(self, proxy: FakeProxy) -> None:
        self.proxy_v2 = proxy
        self.forced = 0

    async def get_proxy(self, settings: QBittorrentSettings, force: bool = False) -> FakeProxy:
        self.forced += force
        return self.proxy_v2

    async def get_api_version(self, settings: QBittorrentSettings, force: bool = False) -> tuple[int, ...]:
        self.forced += force
        return self.proxy_v2.version


class FakeIndexer:
    def __init__(self, response: bytes = TORRENT) -> None:
        self.response = response
        self.downloads: list[str] = []

    async def download(self, link: str) -> bytes:
        self.downloads.append(link)
        return self.response


@pytest.fixture
def proxy() -> FakeProxy:
    return FakeProxy()


@pytest.fixture
def subject(proxy: FakeProxy) -> QBittorrent:
    settings = QBittorrentSettings(host="127.0.0.1", port=2222, username="admin", password="pass", movie_category="movies-radarr", tv_category="tv-sonarr")
    definition = DownloadClientDefinition(id=1, name="qBittorrent", implementation="QBittorrent", settings=settings)
    return QBittorrent(definition, RemotePathMapper([]), selector=FakeSelector(proxy))  # type: ignore[arg-type]


def release(download_url: str = DOWNLOAD_URL) -> ReleaseInfo:
    return ReleaseInfo(title=TITLE, download_url=download_url, guid=download_url)


def torrent(state: str, progress: float = 0.7, eta: int = 8640000, **kwargs: Any) -> QBittorrentTorrent:
    return QBittorrentTorrent(hash="HASH", name=TITLE, size=1000, progress=progress, eta=eta, state=state, label="", save_path="", **kwargs)


def given_successful_download(proxy: FakeProxy, hash_: str = TORRENT_HASH) -> None:
    proxy.on_add = lambda: proxy.torrents.append(
        QBittorrentTorrent(hash=hash_, name=TITLE, size=1000, progress=1.0, eta=8640000, state="queuedUP", label="", save_path="")
    )


def given_global_seed_limits(proxy: FakeProxy, max_ratio: float, max_seeding_time: int = -1, max_inactive: int = -1, action: QBittorrentMaxRatioAction = QBittorrentMaxRatioAction.PAUSE) -> None:
    proxy.config = QBittorrentPreferences(
        max_ratio_act=action,
        max_ratio=max_ratio,
        max_ratio_enabled=max_ratio >= 0,
        max_seeding_time=max_seeding_time,
        max_seeding_time_enabled=max_seeding_time >= 0,
        max_inactive_seeding_time=max_inactive,
        max_inactive_seeding_time_enabled=max_inactive >= 0,
    )


def given_completed_torrent(
    proxy: FakeProxy,
    state: str = "pausedUP",
    ratio: float = 0.1,
    ratio_limit: float = -2,
    seeding_time: int = 1,
    seeding_time_limit: int = -2,
    inactive_seeding_time_limit: int = -2,
    last_activity: int = -1,
) -> None:
    t = QBittorrentTorrent(
        hash="HASH",
        name=TITLE,
        size=1000,
        progress=1.0,
        eta=8640000,
        state=state,
        label="",
        save_path="",
        ratio=ratio,
        ratio_limit=ratio_limit,
        seeding_time_limit=seeding_time_limit,
        inactive_seeding_time_limit=inactive_seeding_time_limit,
        last_activity=int(datetime.now(UTC).timestamp()) if last_activity == -1 else last_activity,
    )
    proxy.torrents = [t]
    proxy.properties["HASH"] = QBittorrentTorrentProperties(hash="HASH", seeding_time=seeding_time * 60)


def minutes_ago(minutes: int) -> int:
    return int((datetime.now(UTC) - timedelta(minutes=minutes)).timestamp())


def verify_identifiable(item: DownloadClientItem) -> None:
    assert item.download_client_info is not None
    assert item.download_client_info.protocol == "torrent"
    assert item.download_client_info.id == 1
    assert item.download_client_info.name == "qBittorrent"
    assert item.download_id
    assert item.title


async def single(subject: QBittorrent) -> DownloadClientItem:
    items = await subject.get_items()
    assert len(items) == 1
    return items[0]


# -- item states -----------------------------------------------------------------------------------


async def test_error_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("error")]
    item = await single(subject)
    verify_identifiable(item)
    assert item.status == DownloadItemStatus.WARNING


@pytest.mark.parametrize("state", ["pausedDL", "stoppedDL"])
async def test_paused_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    proxy.torrents = [torrent(state)]
    item = await single(subject)
    verify_identifiable(item)
    assert item.remaining_size != 0
    assert item.status == DownloadItemStatus.PAUSED
    assert item.remaining_time is None


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP", "queuedUP", "uploading", "stalledUP", "forcedUP"])
async def test_completed_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    proxy.torrents = [torrent(state, progress=1.0)]
    proxy.version = (2, 0)  # before content_path (2.6.1)
    item = await single(subject)
    verify_identifiable(item)
    assert item.remaining_size == 0
    assert item.remaining_time == timedelta(0)
    assert item.status == DownloadItemStatus.COMPLETED


@pytest.mark.parametrize("state", ["queuedDL", "checkingDL", "checkingUP", "metaDL", "checkingResumeData"])
async def test_queued_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    proxy.torrents = [torrent(state)]
    item = await single(subject)
    verify_identifiable(item)
    assert item.remaining_size != 0
    assert item.status == DownloadItemStatus.QUEUED
    assert item.remaining_time is None


async def test_downloading_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("downloading", eta=60)]
    item = await single(subject)
    verify_identifiable(item)
    assert item.status == DownloadItemStatus.DOWNLOADING
    assert item.remaining_time != timedelta(0)


async def test_stalled_dl_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("stalledDL")]
    item = await single(subject)
    verify_identifiable(item)
    assert item.status == DownloadItemStatus.WARNING
    assert item.remaining_time is None


async def test_missing_files_item_should_have_required_properties(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("missingFiles")]
    item = await single(subject)
    assert item.status == DownloadItemStatus.WARNING
    assert item.remaining_time is None


async def test_metadata_without_dht_is_a_warning(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.config = QBittorrentPreferences(dht=False)
    proxy.torrents = [torrent("metaDL")]
    item = await single(subject)
    assert item.status == DownloadItemStatus.WARNING
    assert item.message == "qBittorrent cannot resolve magnet link with DHT disabled"


# -- import paths ------------------------------------------------------------------------------------


async def test_single_file_torrent_outputpath_should_have_sanitised_name(subject: QBittorrent, proxy: FakeProxy) -> None:
    t = QBittorrentTorrent(hash="HASH", name="Droned.S01E01.Test\\'s.1080p.WEB-DL-DRONE.mkv", size=1000, progress=0.7, eta=8640000, state="stalledDL", save_path=as_os_agnostic("C:\\Torrents"))
    proxy.torrents = [t]
    proxy.properties["hash"] = QBittorrentTorrentProperties(save_path=t.save_path or "")
    proxy.files["hash"] = [QBittorrentTorrentFile("Droned.S01E01.Tests.1080p.WEB-DL-DRONE.mkv")]
    result = await subject.get_import_item(DownloadClientItem(download_id=t.hash))
    assert result.output_path.full_path == f"{t.save_path}/Droned.S01E01.Tests.1080p.WEB-DL-DRONE.mkv"


async def test_single_file_torrent_with_folder_should_only_have_first_subfolder(subject: QBittorrent, proxy: FakeProxy) -> None:
    save_path = as_os_agnostic("C:\\Torrents")
    proxy.properties["hash"] = QBittorrentTorrentProperties(save_path=save_path)
    proxy.files["hash"] = [QBittorrentTorrentFile("Folder/Droned.S01E01.Tests.1080p.WEB-DL-DRONE.mkv")]
    result = await subject.get_import_item(DownloadClientItem(download_id="HASH"))
    assert result.output_path.full_path == f"{save_path}/Folder"


async def test_multi_file_torrent_outputpath_should_have_sanitised_name(subject: QBittorrent, proxy: FakeProxy) -> None:
    save_path = as_os_agnostic("C:\\Torrents")
    proxy.properties["hash"] = QBittorrentTorrentProperties(save_path=save_path)
    proxy.files["hash"] = [QBittorrentTorrentFile(as_os_agnostic("Droned.S01.12\\E01.mkv")), QBittorrentTorrentFile(as_os_agnostic("Droned.S01.12\\E02.mkv"))]
    result = await subject.get_import_item(DownloadClientItem(download_id="HASH"))
    assert result.output_path.full_path == f"{save_path}/Droned.S01.12"


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
async def test_api_261_should_use_content_path(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    content_path = as_os_agnostic("C:\\Torrents\\Droned.S01.12")
    proxy.torrents = [QBittorrentTorrent(hash="HASH", name="x", size=1000, progress=1.0, eta=8640000, state=state, save_path=as_os_agnostic("C:\\Torrents"), content_path=content_path)]
    proxy.version = (2, 6, 1)
    item = await single(subject)
    assert item.output_path.full_path == content_path
    result = await subject.get_import_item(item)
    assert result.output_path.full_path == content_path


async def test_content_path_equal_to_save_path_is_a_warning(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [QBittorrentTorrent(hash="HASH", name="x", size=1000, progress=1.0, eta=8640000, state="stoppedUP", save_path="/data/downloads", content_path="/data/downloads")]
    item = await single(subject)
    assert item.status == DownloadItemStatus.WARNING
    assert item.message is not None and item.message.startswith("Unable to Import")


# -- grabbing ---------------------------------------------------------------------------------------


async def test_download_should_return_unique_id(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_successful_download(proxy)
    download_id = await subject.download(release(), FakeIndexer(), "movies-radarr", ["mastarr-1"])  # type: ignore[arg-type]
    assert download_id
    filename, seed, category, tags = proxy.called("add_torrent_from_file")[0]
    assert filename == f"{TITLE}.torrent"
    assert (category, tags) == ("movies-radarr", ["mastarr-1"])


@pytest.mark.parametrize(("magnet_url", "expected"), [("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp", "CBC2F069FE8BB2F544EAE707D75BCD3DE9DCF951")])
async def test_download_should_get_hash_from_magnet_url(subject: QBittorrent, proxy: FakeProxy, magnet_url: str, expected: str) -> None:
    given_successful_download(proxy, expected)
    assert await subject.download(release(magnet_url), FakeIndexer(), "movies-radarr", []) == expected  # type: ignore[arg-type]


async def test_download_should_refuse_magnet_if_no_trackers_provided_and_dht_is_disabled(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.config = QBittorrentPreferences(dht=False)
    with pytest.raises(ReleaseDownloadException):
        await subject.download(release("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR"), FakeIndexer(), "movies-radarr", [])  # type: ignore[arg-type]


async def test_download_should_accept_magnet_if_trackers_provided_and_dht_is_disabled(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.config = QBittorrentPreferences(dht=False)
    await subject.download(release("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp://abc"), FakeIndexer(), "movies-radarr", [])  # type: ignore[arg-type]
    assert len(proxy.called("add_torrent_from_url")) == 1


async def test_download_should_handle_http_redirect_to_magnet(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_successful_download(proxy, "CBC2F069FE8BB2F544EAE707D75BCD3DE9DCF951")
    indexer = FakeIndexer(b"magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp")
    assert await subject.download(release(), indexer, "movies-radarr", [])  # type: ignore[arg-type]
    assert len(proxy.called("add_torrent_from_url")) == 1


async def test_download_should_handle_http_redirect_to_torrent(subject: QBittorrent, proxy: FakeProxy) -> None:
    # The indexer's Download follows the redirect and returns the torrent file.
    given_successful_download(proxy)
    assert await subject.download(release(), FakeIndexer(TORRENT), "movies-radarr", []) == TORRENT_HASH  # type: ignore[arg-type]


async def test_torrent_file_is_preferred_over_magnet(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_successful_download(proxy)
    r = release()
    r.magnet_url = "magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp"
    indexer = FakeIndexer()
    await subject.download(r, indexer, "movies-radarr", [])  # type: ignore[arg-type]
    assert indexer.downloads == [DOWNLOAD_URL]
    assert proxy.called("add_torrent_from_url") == []


async def test_force_start_waits_for_torrent_then_sets_it(subject: QBittorrent, proxy: FakeProxy) -> None:
    subject.settings.initial_state = "force_start"
    given_successful_download(proxy)
    await subject.download(release(), FakeIndexer(), "movies-radarr", [])  # type: ignore[arg-type]
    assert proxy.called("set_force_start") == [(TORRENT_HASH.lower(), True)]


async def test_seed_limits_go_with_the_add_on_api_281(subject: QBittorrent, proxy: FakeProxy) -> None:
    from mastarr.downloadclients.models import TorrentSeedConfiguration

    seed = TorrentSeedConfiguration(ratio=1.5, seed_time=timedelta(minutes=600))
    given_successful_download(proxy)
    await subject.download(release(), FakeIndexer(), "movies-radarr", [], seed)  # type: ignore[arg-type]
    assert proxy.called("add_torrent_from_file")[0][1] == seed
    assert proxy.called("set_torrent_seeding_configuration") == []

    proxy.version = (2, 8, 0)
    proxy.calls.clear()
    proxy.torrents.clear()
    await subject.download(release(), FakeIndexer(), "movies-radarr", [], seed)  # type: ignore[arg-type]
    assert proxy.called("add_torrent_from_file")[0][1] is None
    assert proxy.called("set_torrent_seeding_configuration") == [(TORRENT_HASH.lower(), seed)]


# -- status --------------------------------------------------------------------------------------------


async def test_should_return_status_with_outputdirs(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.config = QBittorrentPreferences(save_path=as_os_agnostic("C:\\Downloads\\Finished\\QBittorrent"))
    result = await subject.get_status()
    assert result.is_localhost
    assert result.output_root_folders[0] == as_os_agnostic("C:\\Downloads\\Finished\\QBittorrent")


async def test_should_correct_category_output_path(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.config = QBittorrentPreferences(save_path=as_os_agnostic("C:\\Downloads\\Finished\\QBittorrent"))
    proxy.version = (2, 0)
    proxy.labels = {"movies-radarr": QBittorrentLabel("movies-radarr", "//server/store/downloads")}
    result = await subject.get_status()
    assert result.is_localhost
    assert result.output_root_folders[0] == "\\\\server\\store\\downloads"


# -- removal / seeding goals -----------------------------------------------------------------------


async def test_should_not_be_removable_if_max_ratio_not_reached(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_global_seed_limits(proxy, 1.0)
    proxy.torrents = [QBittorrentTorrent(hash="HASH", name=TITLE, size=1000, progress=1.0, eta=8640000, state="uploading", save_path="", ratio=0.5)]
    item = await single(subject)
    assert not item.can_be_removed and not item.can_move_files


async def test_should_not_be_removable_if_max_ratio_reached_and_not_paused(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_global_seed_limits(proxy, 1.0)
    given_completed_torrent(proxy, "uploading", ratio=1.0)
    item = await single(subject)
    assert not item.can_be_removed and not item.can_move_files


REMOVABLE_CASES = [
    # (global ratio, global seeding time, global inactive, torrent kwargs, expected)
    pytest.param(-1, -1, -1, {"ratio": 1.0}, False, id="max_ratio_is_not_set"),
    pytest.param(1.0, -1, -1, {"ratio": 1.0}, True, id="max_ratio_reached_and_paused"),
    pytest.param(1.0, -1, -1, {"ratio": 1.1006066990976857}, True, id="max_ratio_reached_after_rounding"),
    pytest.param(1.0, -1, -1, {"ratio": 0.9999}, True, id="just_under_max_ratio_after_rounding"),
    pytest.param(2.0, -1, -1, {"ratio": 1.0, "ratio_limit": 0.8}, True, id="overridden_max_ratio_reached"),
    pytest.param(2.0, -1, -1, {"ratio": 1.1006066990976857, "ratio_limit": 1.1}, True, id="overridden_max_ratio_after_rounding"),
    pytest.param(2.0, -1, -1, {"ratio": 0.9999, "ratio_limit": 1.0}, True, id="just_under_overridden_max_ratio"),
    pytest.param(0.2, -1, -1, {"ratio": 0.5, "ratio_limit": 0.8}, False, id="overridden_max_ratio_not_reached"),
    pytest.param(-1, 20, -1, {"ratio": 2.0, "seeding_time": 20}, True, id="max_seedingtime_reached"),
    pytest.param(-1, 40, -1, {"ratio": 2.0, "seeding_time": 20, "seeding_time_limit": 10}, True, id="overridden_max_seedingtime_reached"),
    pytest.param(-1, 20, -1, {"ratio": 2.0, "seeding_time": 30, "seeding_time_limit": 40}, False, id="overridden_max_seedingtime_not_reached"),
    pytest.param(-1, -1, 20, {"ratio": 2.0, "last_activity": "25m"}, True, id="max_inactive_seedingtime_reached"),
    pytest.param(-1, -1, 40, {"ratio": 2.0, "seeding_time": 20, "inactive_seeding_time_limit": 10, "last_activity": "15m"}, True, id="overridden_max_inactive_reached"),
    pytest.param(-1, -1, 20, {"ratio": 2.0, "seeding_time": 30, "inactive_seeding_time_limit": 40, "last_activity": "30m"}, False, id="overridden_max_inactive_not_reached"),
    pytest.param(2.0, 20, -1, {"ratio": 1.0, "seeding_time": 30}, True, id="max_seedingtime_reached_but_ratio_not"),
    pytest.param(2.0, -1, 20, {"ratio": 1.0, "last_activity": "25m"}, True, id="max_inactive_reached_but_ratio_not"),
]


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
@pytest.mark.parametrize(("max_ratio", "max_seeding", "max_inactive", "kwargs", "expected"), REMOVABLE_CASES)
async def test_removable_when_seed_goals_met_and_paused(
    subject: QBittorrent, proxy: FakeProxy, state: str, max_ratio: float, max_seeding: int, max_inactive: int, kwargs: dict[str, Any], expected: bool
) -> None:
    given_global_seed_limits(proxy, max_ratio, max_seeding, max_inactive)
    kwargs = dict(kwargs)
    if isinstance(kwargs.get("last_activity"), str):
        kwargs["last_activity"] = minutes_ago(int(kwargs["last_activity"][:-1]))
    given_completed_torrent(proxy, state, **kwargs)
    item = await single(subject)
    assert item.can_be_removed is expected
    assert item.can_move_files is expected


@pytest.mark.parametrize("args", [(-1, 20, -1, {"ratio": 2.0, "seeding_time": 30}), (-1, -1, 20, {"ratio": 2.0, "last_activity": minutes_ago(25)})], ids=["seedingtime", "inactive"])
async def test_not_removable_while_seeding_even_if_goal_reached(subject: QBittorrent, proxy: FakeProxy, args: tuple[Any, ...]) -> None:
    given_global_seed_limits(proxy, args[0], args[1], args[2])
    given_completed_torrent(proxy, "uploading", **args[3])
    item = await single(subject)
    assert not item.can_be_removed and not item.can_move_files


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
async def test_should_not_fetch_details_twice(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    given_global_seed_limits(proxy, -1, 30)
    given_completed_torrent(proxy, state, ratio=2.0, seeding_time=20)
    item = await single(subject)
    assert not item.can_be_removed and not item.can_move_files
    await single(subject)
    assert len(proxy.called("get_torrent_properties")) == 1


async def test_removing_completed_downloads_disabled_means_never_removable(subject: QBittorrent, proxy: FakeProxy) -> None:
    subject.definition.remove_completed_downloads = False
    given_global_seed_limits(proxy, 1.0)
    given_completed_torrent(proxy, "pausedUP", ratio=1.0)
    assert not (await single(subject)).can_be_removed


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
async def test_should_get_category_from_the_category_if_set(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    given_global_seed_limits(proxy, 1.0)
    proxy.torrents = [QBittorrentTorrent(hash="HASH", name=TITLE, size=1000, progress=1.0, eta=8640000, state=state, category="movies-radarr", save_path="", ratio=1.0)]
    assert (await single(subject)).category == "movies-radarr"


@pytest.mark.parametrize("state", ["pausedUP", "stoppedUP"])
async def test_should_get_category_from_the_label_if_the_category_is_not_available(subject: QBittorrent, proxy: FakeProxy, state: str) -> None:
    given_global_seed_limits(proxy, 1.0)
    proxy.torrents = [QBittorrentTorrent(hash="HASH", name=TITLE, size=1000, progress=1.0, eta=8640000, state=state, label="movies-radarr", save_path="", ratio=1.0)]
    assert (await single(subject)).category == "movies-radarr"


async def test_should_handle_eta_biginteger(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("downloading", eta=18446744073709335000)]
    assert (await single(subject)).remaining_time is None


async def test_both_categories_are_polled(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.torrents = [torrent("downloading")]
    items = await subject.get_items()
    assert len(items) == 1  # same hash from both category queries is listed once
    assert proxy.called("get_torrents") == [("movies-radarr",), ("tv-sonarr",)]


# -- test ------------------------------------------------------------------------------------------------


async def test_test_should_force_api_version_check(subject: QBittorrent, proxy: FakeProxy) -> None:
    proxy.version = (1, 0)
    await subject.test()
    assert subject.selector.forced >= 1  # type: ignore[attr-defined]


async def test_test_creates_missing_categories(subject: QBittorrent, proxy: FakeProxy) -> None:
    failures = await subject.test()
    assert failures == []
    assert set(proxy.labels) == {"movies-radarr", "tv-sonarr"}


async def test_test_complains_when_qbittorrent_removes_at_ratio_limit(subject: QBittorrent, proxy: FakeProxy) -> None:
    given_global_seed_limits(proxy, 1.0, action=QBittorrentMaxRatioAction.REMOVE)
    failures = await subject.test()
    assert failures[0].message == "qBittorrent is configured to remove torrents when they reach their Share Ratio Limit"


async def test_test_warns_without_category(subject: QBittorrent, proxy: FakeProxy) -> None:
    subject.settings.tv_category = ""
    failures = await subject.test()
    assert [(f.property_name, f.message, f.is_warning) for f in failures] == [("tv_category", "Category is recommended", True)]
