from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.downloadclients import remote_path_mappings
from mastarr.downloadclients import service as download_service
from mastarr.downloadclients.qbittorrent import client as qbit_client
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.indexers import bencode, torznab
from mastarr.indexers import http as indexer_http
from mastarr.indexers import service as indexer_service
from mastarr.mediafiles import models as media_models
from mastarr.metadata import tmdb
from mastarr.models import QualityProfileRow

from ..downloads.fake_qbit import FakeQBittorrent
from ..downloads.test_qbittorrent import _bencode
from ..metadata.fake_tmdb import V3_KEY, FakeTmdb

CAPS = (Path(__file__).parent.parent / "indexers" / "data" / "newznab_caps.xml").read_text(encoding="utf-8")


def torrent(name: str) -> bytes:
    return _bencode({"announce": "http://tracker/announce", "info": {"length": 1, "name": name, "piece length": 16384, "pieces": b"a" * 20}})


def info_hash(name: str) -> str:
    return bencode.info_hash(torrent(name)).upper()


class Feed:
    """A Torznab indexer whose results are whatever `releases` holds: [(title, size)], all of them for every search
    unless `answers(query, title)` says which ones a search finds."""

    def __init__(self) -> None:
        self.releases: list[tuple[str, int]] = []
        self.queries: list[dict[str, str]] = []
        self.answers: Callable[[dict[str, str], str], bool] | None = None

    def xml(self, query: dict[str, str] | None = None) -> str:
        items = "".join(
            f"""<item><title>{title}</title><guid isPermaLink="true">http://feed.local/details/{i}</guid>
<link>http://dl.feed.local/{i}.torrent</link><pubDate>Sat, 14 Mar 2020 17:10:42 +0000</pubDate><size>{size}</size>
<enclosure url="http://dl.feed.local/{i}.torrent" length="{size}" type="application/x-bittorrent" />
<torznab:attr name="category" value="5040" /><torznab:attr name="seeders" value="50" /><torznab:attr name="peers" value="60" />
<torznab:attr name="tvdbid" value="81189" /></item>"""
            for i, (title, size) in enumerate(self.releases)
            if query is None or self.answers is None or self.answers(query, title)
        )
        return f"""<?xml version="1.0" encoding="UTF-8" ?><rss version="1.0" xmlns:torznab="http://torznab.com/schemas/2015/feed"><channel>{items}</channel></rss>"""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "dl.feed.local":
            index = int(request.url.path.strip("/").split(".")[0])
            return httpx.Response(200, content=torrent(self.releases[index][0]), headers={"content-type": "application/x-bittorrent"})
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=CAPS)
        query = dict(request.url.params)
        self.queries.append(query)
        return httpx.Response(200, text=self.xml(query), headers={"content-type": "application/rss+xml"})


@pytest.fixture(autouse=True)
def _no_size_samples(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media_models, "SAMPLE_SIZE_LIMIT", 0)
    monkeypatch.setattr(media_models, "_runtime_seconds", lambda path: None)


@pytest.fixture
def fake_tmdb() -> FakeTmdb:
    return FakeTmdb()


@pytest.fixture
def feed() -> Feed:
    return Feed()


@pytest.fixture
def qbit(config_dir: Path, monkeypatch: pytest.MonkeyPatch, fake_tmdb: FakeTmdb, feed: Feed) -> Iterator[FakeQBittorrent]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake_tmdb))

    async def no_sleep(key: str, interval: float) -> None:
        return None

    monkeypatch.setattr(indexer_http.rate_limiter, "wait_and_pulse", no_sleep)
    indexer_http.transport = httpx.MockTransport(feed)
    server = FakeQBittorrent()
    qbit_proxy.transport = httpx.MockTransport(server)
    qbit_proxy.proxy_selector.clear()
    qbit_proxy.proxy_selector.proxy_v2 = qbit_proxy.QBittorrentProxyV2()
    qbit_client.clear_seeding_time_cache()
    remote_path_mappings.clear_cache()
    download_service.reset_queue()
    indexer_service.clear_caches()
    torznab.clear_capabilities_cache()
    yield server
    qbit_proxy.transport = None
    indexer_http.transport = None
    download_service.reset_queue()


@pytest.fixture
def api(qbit: FakeQBittorrent, admin_client: TestClient, tmp_path: Path) -> TestClient:
    body = {"name": "qBittorrent", "implementation": "QBittorrent", "settings": {"host": "qbit.local", "port": 8080, "username": "admin", "password": "adminpass"}}
    assert admin_client.post("/api/v1/downloadclient", json=body).status_code == 201
    indexer = {"name": "Feed", "implementation": "Torznab", "settings": {"base_url": "http://feed.local/"}}
    assert admin_client.post("/api/v1/indexer?force_save=true", json=indexer).status_code == 201
    root = tmp_path / "media" / "tv"
    root.mkdir(parents=True)
    assert admin_client.post("/api/v1/rootfolder", json={"path": str(root), "media_type": "tv"}).status_code == 201
    return admin_client


def settle(client: TestClient, timeout: float = 20) -> list[dict[str, Any]]:
    deadline = time.monotonic() + timeout
    while True:
        recent = client.get("/api/v1/command").json()
        active = [c for c in recent if c["status"] in ("queued", "started")]
        if not active:
            return recent
        if time.monotonic() > deadline:
            raise AssertionError(f"Commands still running: {active}")
        time.sleep(0.05)


def tv_root(client: TestClient) -> Path:
    return Path(client.get("/api/v1/rootfolder", params={"media_type": "tv"}).json()[0]["path"])


def profile_id(name: str = "Any") -> int:
    with session_scope() as s:
        return s.query(QualityProfileRow).filter_by(media_type="tv", name=name).one().id


def write_video(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)
    return path
