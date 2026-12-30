from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr.core import crypto
from mastarr.core.config import get_env


@pytest.fixture(autouse=True)
def _root_folders_in_line(monkeypatch: pytest.MonkeyPatch) -> None:
    """Root folders are read from disk when asked, not from snapshots measured in the background."""
    from mastarr.movies import rootfolders

    monkeypatch.setattr(rootfolders, "background", False)
    # The Dashboard's sums and the like are worked out on every request (tests/test_memo.py turns keeping them on).
    from mastarr import memo

    monkeypatch.setattr(memo, "enabled", False)
    memo.clear()


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    monkeypatch.setenv("MASTARR_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("APP_SECRET_KEY", "test-secret-key-for-unit-tests")
    monkeypatch.setenv("TMDB_API_KEY", "")
    monkeypatch.setenv("MASTARR_FRONTEND_DIST", str(tmp_path / "no-frontend"))
    monkeypatch.setenv("MASTARR_QUEUE_MONITOR", "false")
    monkeypatch.setenv("MASTARR_IMDB_REFRESH", "false")
    monkeypatch.setenv("MASTARR_TVMAZE", "false")
    monkeypatch.setenv("MASTARR_IMAGE_PREFETCH", "false")
    monkeypatch.setenv("MASTARR_COMPLETE_DETAILS", "false")
    monkeypatch.setenv("MASTARR_DISCOVER_PREFETCH", "false")
    monkeypatch.setenv("MASTARR_INDEXER_DEFINITIONS", "false")
    # The Recycle Bin goes to a drive's root: in tests, a folder of the test's own.
    from mastarr import recyclebin

    monkeypatch.setattr(recyclebin, "volume_root", lambda _path: str(tmp_path / "drive"))
    # Series folders are plain titles ("Breaking Bad") in tests; tests/tv/test_series_folders.py tests the default.
    from mastarr.settings import sections

    monkeypatch.setattr(sections, "SERIES_FOLDER_FORMAT", "{Series Title}")
    # Offline drive protection checks every time in tests (no 20 s memory of a folder that a test just emptied).
    from mastarr import offline

    monkeypatch.setattr(offline, "TTL", 0)
    offline.reset()
    # A failed import is tried again on the next poll in tests (no minute's wait); tests/downloads/test_import_retry.py
    from mastarr.downloadclients import tracking

    monkeypatch.setattr(tracking, "IMPORT_RETRY", 0)
    from mastarr.mediafiles import mediainfo

    mediainfo.forget()
    # Now Playing asks Plex on every request in tests (no 10 s reuse of the last poll)
    from mastarr.serverstats import activity

    monkeypatch.setattr(activity, "RECENT", 0)
    # the Movies and TV lists kept by an earlier test came from another database
    from mastarr import library_cache

    library_cache.reset()
    # An ordinary day: no Halloween or December in tests that don't ask for one (tests/requests/test_extras.py does).
    from datetime import date

    from mastarr import occasions

    monkeypatch.setattr(occasions, "today", lambda: date(2026, 6, 10))
    get_env.cache_clear()
    crypto.reset_cache()
    yield tmp_path
    get_env.cache_clear()
    crypto.reset_cache()


@pytest.fixture
def client(config_dir: Path) -> Iterator[TestClient]:
    from mastarr.main import create_app

    with TestClient(create_app()) as c:
        yield c


@pytest.fixture
def admin_client(client: TestClient) -> TestClient:
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "correct-horse"})
    assert r.status_code == 201, r.text
    return client
