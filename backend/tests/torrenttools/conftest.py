from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from mastarr.auth.permissions import Permission
from mastarr.core.config import get_env
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import upgrade_to_head
from mastarr.downloadclients import remote_path_mappings, service
from mastarr.downloadclients.qbittorrent import client as qbit_client
from mastarr.downloadclients.qbittorrent import proxy as qbit_proxy
from mastarr.downloadclients.settings import QBittorrentSettings
from mastarr.models import DownloadClientRow, User
from mastarr.torrenttools import service as tools_service
from tests.downloads.fake_qbit import FakeQBittorrent


@dataclass
class Fakes:
    qbit: FakeQBittorrent


@pytest.fixture
def db(config_dir: Path) -> Iterator[None]:
    get_env.cache_clear()
    db_path = config_dir / "mastarr.db"
    upgrade_to_head(db_path)
    init_engine(db_path)
    yield


@pytest.fixture(autouse=True)
def _reset_state() -> Iterator[None]:
    qbit_proxy.proxy_selector.clear()
    qbit_proxy.proxy_selector.proxy_v2 = qbit_proxy.QBittorrentProxyV2()
    qbit_client.clear_seeding_time_cache()
    remote_path_mappings.clear_cache()
    service.reset_queue()
    tools_service.reset()
    yield
    qbit_proxy.transport = None


@pytest.fixture
def fakes(db: None) -> Fakes:
    """The fake qBittorrent as the download client."""
    qbit = FakeQBittorrent()
    qbit_proxy.transport = httpx.MockTransport(qbit)
    with session_scope() as session:
        settings = QBittorrentSettings(host="qbit.local", port=8080, username="admin", password="adminpass")
        session.add(DownloadClientRow(name="qBittorrent", implementation="QBittorrent", settings=service.encrypt_settings(settings), tags=[]))
        if session.query(User).count() == 0:  # admin_client may have created one already
            session.add(User(username="admin", permissions=int(Permission.ADMIN)))
    return Fakes(qbit)


def alerts() -> list[tuple[str, str, str | None]]:
    """The admins' in-app alerts so far: (kind, title, body), oldest first, one per alert."""
    from mastarr.models import Notification

    with session_scope() as db:
        seen: list[tuple[str, str, str | None]] = []
        for n in db.query(Notification).order_by(Notification.id):
            if (n.kind, n.title, n.body) not in seen[-1:]:
                seen.append((n.kind, n.title, n.body))
        return seen
