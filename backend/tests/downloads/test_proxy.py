"""qBittorrent Web API v2 proxy over HTTP (QBittorrentProxyV2 / QBittorrentProxySelector behaviour)."""

from __future__ import annotations

import httpx
import pytest

from mastarr.downloadclients.exceptions import DownloadClientAuthenticationException, DownloadClientException, DownloadClientUnavailableException
from mastarr.downloadclients.models import TorrentSeedConfiguration
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.downloadclients.qbittorrent.proxy import QBittorrentProxySelector, QBittorrentProxyV2, parse_version
from mastarr.downloadclients.settings import QBittorrentSettings

from .fake_qbit import FakeQBittorrent
from .test_qbittorrent import TORRENT, TORRENT_HASH

SETTINGS = QBittorrentSettings(host="qbit.local", port=8080, username="admin", password="adminpass")


@pytest.fixture
def fake() -> FakeQBittorrent:
    server = FakeQBittorrent()
    qbit_proxy.transport = httpx.MockTransport(server)
    return server


@pytest.mark.parametrize(("value", "expected"), [("2.11.4", (2, 11, 4)), ("2.8", (2, 8)), ("v4.2alpha", (4, 2))])
def test_parse_version(value: str, expected: tuple[int, ...]) -> None:
    assert parse_version(value) == expected


async def test_logs_in_once_and_reuses_the_cookie(fake: FakeQBittorrent) -> None:
    proxy = QBittorrentProxyV2()
    assert await proxy.get_api_version(SETTINGS) == (2, 11, 4)
    assert (await proxy.get_config(SETTINGS)).save_path == "/data/downloads"
    assert fake.logins == 1
    assert fake.requests[0].url == "http://qbit.local:8080/api/v2/auth/login"


async def test_reauthenticates_on_403(fake: FakeQBittorrent) -> None:
    proxy = QBittorrentProxyV2()
    await proxy.get_api_version(SETTINGS)
    fake.expire_session_once = True
    assert await proxy.get_version(SETTINGS) == "5.0.1"
    assert fake.logins == 2


async def test_bad_login_is_an_authentication_failure(fake: FakeQBittorrent) -> None:
    with pytest.raises(DownloadClientAuthenticationException):
        await QBittorrentProxyV2().get_config(QBittorrentSettings(host="qbit.local", username="admin", password="wrong"))


async def test_api_key_uses_bearer_and_no_login(fake: FakeQBittorrent) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text="2.11.4") if request.headers.get("authorization") == "Bearer key123" else httpx.Response(401)

    qbit_proxy.transport = httpx.MockTransport(handler)
    assert await QBittorrentProxyV2().get_api_version(QBittorrentSettings(host="qbit.local", api_key="key123")) == (2, 11, 4)
    assert all("/auth/login" not in str(r.url) for r in seen)


async def test_unreachable_host_is_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    qbit_proxy.transport = httpx.MockTransport(refuse)
    with pytest.raises(DownloadClientUnavailableException):
        await QBittorrentProxyV2().get_config(SETTINGS)


async def test_url_base_and_ssl() -> None:
    settings = QBittorrentSettings(host="nas", port=443, use_ssl=True, url_base="/qbit/")
    assert QBittorrentProxyV2.base_url(settings) == "https://nas:443/qbit"


async def test_add_torrent_file_sends_category_tags_and_state(fake: FakeQBittorrent) -> None:
    proxy = QBittorrentProxyV2()
    settings = QBittorrentSettings(host="qbit.local", username="admin", password="adminpass", initial_state="stop", sequential_order=True, content_layout="subfolder")
    await proxy.add_torrent_from_file("x.torrent", TORRENT, TorrentSeedConfiguration(ratio=2.0), settings, "mastarr-movies", ["mastarr-7"])
    form = fake.adds[0]["form"]
    assert form["category"] == "mastarr-movies"
    assert form["tags"] == "mastarr-7"
    assert form["stopped"] == "true"  # API 2.11+ renamed paused -> stopped
    assert form["sequentialDownload"] == "true"
    assert form["contentLayout"] == "Subfolder"
    assert form["ratioLimit"] == "2.0"
    assert "seedingTimeLimit" not in form
    assert fake.adds[0]["files"]["torrents"] == TORRENT
    assert TORRENT_HASH.lower() in fake.torrents


async def test_older_api_uses_paused(fake: FakeQBittorrent) -> None:
    fake.api_version = "2.8.3"
    await QBittorrentProxyV2().add_torrent_from_url("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp", None, SETTINGS, "mastarr-tv", [])
    assert fake.adds[0]["form"]["paused"] == "false"


async def test_force_start_does_not_send_a_stopped_flag(fake: FakeQBittorrent) -> None:
    settings = QBittorrentSettings(host="qbit.local", username="admin", password="adminpass", initial_state="force_start")
    await QBittorrentProxyV2().add_torrent_from_url("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp", None, settings, "c", [])
    assert "stopped" not in fake.adds[0]["form"] and "paused" not in fake.adds[0]["form"]


@pytest.mark.parametrize(("api_version", "pause_path", "resume_path"), [("2.11.4", "/api/v2/torrents/stop", "/api/v2/torrents/start"), ("2.8.3", "/api/v2/torrents/pause", "/api/v2/torrents/resume")])
async def test_pause_and_resume_follow_api_version(fake: FakeQBittorrent, api_version: str, pause_path: str, resume_path: str) -> None:
    fake.api_version = api_version
    fake.add_torrent("abc")
    proxy = QBittorrentProxyV2()
    await proxy.pause("abc", SETTINGS)
    await proxy.resume("abc", SETTINGS)
    paths = [r.url.path for r in fake.requests]
    assert pause_path in paths and resume_path in paths


async def test_remove_only_sends_delete_files_when_asked(fake: FakeQBittorrent) -> None:
    fake.add_torrent("abc")
    proxy = QBittorrentProxyV2()
    await proxy.remove_torrent("abc", False, SETTINGS)
    assert b"deleteFiles" not in fake.requests[-1].content
    fake.add_torrent("abc")
    await proxy.remove_torrent("abc", True, SETTINGS)
    assert b"deleteFiles=true" in fake.requests[-1].content


async def test_selector_caches_version_and_force_refreshes(fake: FakeQBittorrent) -> None:
    selector = QBittorrentProxySelector(QBittorrentProxyV2())
    assert await selector.get_api_version(SETTINGS) == (2, 11, 4)
    fake.api_version = "2.12.0"
    assert await selector.get_api_version(SETTINGS) == (2, 11, 4)
    assert await selector.get_api_version(SETTINGS, force=True) == (2, 12, 0)


async def test_selector_rejects_api_v1(fake: FakeQBittorrent) -> None:
    qbit_proxy.transport = httpx.MockTransport(lambda r: httpx.Response(404))
    with pytest.raises(DownloadClientException, match="Unable to determine qBittorrent API version"):
        await QBittorrentProxySelector(QBittorrentProxyV2()).get_api_version(SETTINGS)
