from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from mastarr.db import init_engine
from mastarr.db.migrate import upgrade_to_head
from mastarr.downloadclients import remote_path_mappings, service
from mastarr.downloadclients.qbittorrent import client as qbit_client
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.indexers import http as indexer_http
from mastarr.indexers import service as indexer_service
from mastarr.indexers import torznab


@pytest.fixture
def db(config_dir: Path) -> Iterator[None]:
    db_path = config_dir / "mastarr.db"
    upgrade_to_head(db_path)
    init_engine(db_path)
    yield


@pytest.fixture(autouse=True)
def _reset_download_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    async def no_sleep(key: str, interval: float) -> None:
        return None

    monkeypatch.setattr(indexer_http.rate_limiter, "wait_and_pulse", no_sleep)
    qbit_proxy.proxy_selector.clear()
    qbit_proxy.proxy_selector.proxy_v2 = qbit_proxy.QBittorrentProxyV2()
    qbit_client.clear_seeding_time_cache()
    remote_path_mappings.clear_cache()
    service.reset_queue()
    indexer_service.clear_caches()
    torznab.clear_capabilities_cache()
    yield
    qbit_proxy.transport = None
    indexer_http.transport = None
