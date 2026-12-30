from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import httpx
import pytest

from mastarr.db import init_engine
from mastarr.db.migrate import upgrade_to_head
from mastarr.indexers import http as indexer_http
from mastarr.indexers import service, torznab

DATA = Path(__file__).parent / "data"

Handler = Callable[[httpx.Request], httpx.Response]


def read_data(name: str) -> str:
    return (DATA / name).read_text(encoding="utf-8")


@pytest.fixture
def db(config_dir: Path) -> Iterator[None]:
    """A migrated database in the temp config dir, without starting the app."""
    db_path = config_dir / "mastarr.db"
    upgrade_to_head(db_path)
    init_engine(db_path)
    yield


@pytest.fixture(autouse=True)
def _reset_indexer_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[tuple[str, float]]]:
    """Fresh caches per test, and rate limits recorded instead of slept (see test_rate_limiter)."""
    waits: list[tuple[str, float]] = []

    async def no_sleep(key: str, interval: float) -> None:
        waits.append((key, interval))

    indexer_http.rate_limiter.reset()
    monkeypatch.setattr(indexer_http.rate_limiter, "wait_and_pulse", no_sleep)
    torznab.clear_capabilities_cache()
    service.clear_caches()
    yield waits
    indexer_http.transport = None
    indexer_http.rate_limiter.reset()


@pytest.fixture
def mock_http() -> Callable[[Handler], list[httpx.Request]]:
    """Route indexer HTTP through a handler; returns the list of requests seen."""

    def install(handler: Handler) -> list[httpx.Request]:
        seen: list[httpx.Request] = []

        def record(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return handler(request)

        indexer_http.transport = httpx.MockTransport(record)
        return seen

    return install
