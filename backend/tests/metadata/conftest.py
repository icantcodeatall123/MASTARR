from __future__ import annotations

import gzip
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from mastarr import settings as app_settings
from mastarr.core.config import get_env
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import upgrade_to_head
from mastarr.metadata import images, imdb, service, tmdb
from mastarr.settings.sections import MetadataSettings

from .fake_tmdb import V3_KEY, FakeTmdb

RATINGS = "tconst\taverageRating\tnumVotes\ntt0113277\t8.3\t750123\ntt0903747\t9.5\t2200000\ntt0000001\t5.7\t2100\n"


def ratings_gz(text: str = RATINGS) -> bytes:
    return gzip.compress(text.encode())


@pytest.fixture
def db(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    db_path = config_dir / "mastarr.db"
    upgrade_to_head(db_path)
    init_engine(db_path)
    yield


@pytest.fixture(autouse=True)
def _reset_metadata() -> Iterator[None]:
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    imdb.reset()
    service.last_auth_error = None
    yield
    for module in (tmdb, imdb, images):
        module.transport = None


@pytest.fixture
def fake_tmdb(db: None) -> FakeTmdb:
    server = FakeTmdb()
    tmdb.transport = httpx.MockTransport(server)
    return server


def set_metadata(**changes: object) -> None:
    with session_scope() as session:
        app_settings.save(session, app_settings.get(session, MetadataSettings).model_copy(update=changes))
