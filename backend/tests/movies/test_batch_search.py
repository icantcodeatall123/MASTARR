"""Batch searches (Mastarr): a title no indexer answered for isn't counted as searched, and a batch waits for an
indexer paused after errors instead of going through its titles asking nothing."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.indexers import service as indexer_service
from mastarr.indexers import status
from mastarr.models import IndexerRow, UpgradeSearchRow

from . import test_api
from .conftest import write_video
from .test_api import HDTV, add_heat, api, fakes, settle  # noqa: F401 (fixtures)
from .test_upgrade_search import with_upgrades


def indexer_id() -> int:
    with session_scope() as db:
        return db.query(IndexerRow).first().id  # type: ignore[union-attr]


def pause(minutes: float) -> None:
    with session_scope() as db:
        status.record_failure(db, indexer_id(), timedelta(minutes=minutes), "Unable to connect")


def unpause() -> None:
    with session_scope() as db:
        status.record_success(db, indexer_id())


def counted(movie_id: int) -> int:
    with session_scope() as db:
        row = db.query(UpgradeSearchRow).filter_by(media_type="movie", item_id=movie_id).one_or_none()
        return row.searches if row is not None else 0


def test_a_search_no_indexer_answered_isnt_counted(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    heat = add_heat(api, quality_profile_id=with_upgrades("HD-1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    monkeypatch.setattr(test_api, "RELEASES", {2: (HDTV, 5 * 1024**3)})

    def search() -> str:
        assert api.post("/api/v1/command", json={"name": "movies_search", "movie_ids": [heat["id"]], "quality_upgrades_only": True}).status_code == 201
        return next(c["message"] for c in settle(api) if c["name"] == "movies_search")

    pause(60)
    assert search() == "0 searched, 0 grabbed"
    assert counted(heat["id"]) == 0
    unpause()
    assert search() == "1 searched, 0 grabbed"
    assert counted(heat["id"]) == 1


def test_a_batch_waits_for_a_paused_indexer(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    add_heat(api)
    settle(api)
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        unpause()  # the pause is over

    monkeypatch.setattr(indexer_service, "batch_sleep", sleep)
    pause(1)
    assert asyncio.run(indexer_service.wait_for_indexers()) is True
    assert len(waits) == 1 and 55 < waits[0] <= 61
    assert asyncio.run(indexer_service.wait_for_indexers()) is True and len(waits) == 1  # nothing paused: no wait

    pause(120)  # longer than a batch waits: it stops
    assert asyncio.run(indexer_service.wait_for_indexers()) is False and len(waits) == 1

    unpause()
    with session_scope() as db:
        for row in db.query(IndexerRow):
            row.enable_automatic_search = False
    assert asyncio.run(indexer_service.wait_for_indexers()) is False


def test_each_title_is_counted_as_its_search_ends(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """A batch cut short keeps the counts of what it searched: they're written per title, not at the end."""
    from mastarr import upgrades
    from mastarr.movies import search

    heat = add_heat(api, quality_profile_id=with_upgrades("HD-1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    monkeypatch.setattr(test_api, "RELEASES", {2: (HDTV, 5 * 1024**3)})
    seen: list[Any] = []
    real = search.search_movies_detail

    async def detail(ids: list[int], *args: Any, on_searched: Any = None, **kwargs: Any) -> Any:
        async def spy(searched: list[int], found: set[int]) -> None:
            await on_searched(searched, found)
            seen.append((searched, counted(heat["id"])))  # already written when the title is done

        return await real(ids, *args, on_searched=spy, **kwargs)

    monkeypatch.setattr(search, "search_movies_detail", detail)
    assert upgrades.search_movies.__module__ == "mastarr.upgrades"
    assert api.post("/api/v1/command", json={"name": "cutoff_unmet_movies_search"}).status_code == 201
    settle(api)
    assert seen == [([heat["id"]], 1)]
