"""The live line through real work: adding a movie, its refresh and search, an Interactive Search and RSS sync."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr import live

from ..downloads.fake_qbit import FakeQBittorrent
from .test_api import BLURAY, add_heat, api, fakes, settle  # noqa: F401 - fixtures

__all__ = ["api", "fakes"]


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    live.reset()
    yield
    live.reset()


def finished(client: TestClient) -> list[tuple[str, Any]]:
    snapshot = client.get("/api/v1/live").json()
    assert snapshot["running"] == []
    return [(r["title"], r["detail"]) for r in snapshot["recent"]]


def test_adding_and_searching_say_what_they_did(api: TestClient, fakes: FakeQBittorrent) -> None:
    add_heat(api, search_for_movie=True)
    settle(api)
    recent = finished(api)
    # newest first: the search the refresh asked for, the refresh, the add
    assert recent[:3] == [
        ("Searching for Heat (1995)", f"2 releases · grabbed {BLURAY}"),
        ("Refreshing Heat (1995)", "Up to date"),
        ("Added Heat (1995)", None),
    ]


def test_interactive_search_and_rss_sync(api: TestClient, fakes: FakeQBittorrent) -> None:
    movie = add_heat(api)
    settle(api)
    assert api.get("/api/v1/release", params={"movie_id": movie["id"]}).status_code == 200
    assert finished(api)[0] == ("Searching for Heat (1995)", "Found 2 releases")

    assert api.post("/api/v1/command", json={"name": "rss_sync"}).status_code == 201
    settle(api)
    title, detail = finished(api)[0]
    assert title == "Syncing RSS feeds"
    assert detail.startswith("RSS Sync Completed. Reports found: 2, Reports grabbed: 1")


def test_only_admins_see_it(api: TestClient) -> None:
    api.cookies.clear()
    assert api.get("/api/v1/live").status_code == 401
