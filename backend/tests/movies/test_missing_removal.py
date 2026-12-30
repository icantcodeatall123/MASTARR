"""Removing missing movies that never turn up (`mastarr.missing`): every search for a movie without a file that grabs
nothing counts, and a movie released before this year goes at Settings > Indexers' limit (5 by default), with an alert.
This year's movies are only counted; a grab or a file starts the count again; 0 never removes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr import settings
from mastarr.db import session_scope
from mastarr.models import MovieMetadataRow, MovieRow
from mastarr.settings.sections import IndexerOptions

from . import test_api
from .conftest import write_video
from .test_api import add_heat, api, fakes, settle  # noqa: F401 (fixtures)


def search(client: TestClient, movie_id: int) -> None:
    assert client.post("/api/v1/command", json={"name": "movies_search", "movie_ids": [movie_id]}).status_code == 201
    settle(client)


def searches(movie_id: int) -> int | None:
    with session_scope() as db:
        row = db.get(MovieRow, movie_id)
        return None if row is None else row.missing_searches


def alerts(client: TestClient) -> list[dict[str, Any]]:
    return [n for n in client.get("/api/v1/notifications").json() if n["kind"] == "missing"]


@pytest.fixture
def nothing_found(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(test_api, "RELEASES", {})


def test_the_default_is_five_searches() -> None:
    assert IndexerOptions().missing_search_limit == 5


def test_removed_after_five_searches_that_find_nothing(api: TestClient, nothing_found: None) -> None:  # noqa: F811
    heat = add_heat(api)  # 1995
    for count in range(1, 5):
        search(api, heat["id"])
        assert searches(heat["id"]) == count
        assert api.get(f"/api/v1/movie/{heat['id']}").json()["missing_searches"] == count
    assert alerts(api) == []

    search(api, heat["id"])
    assert searches(heat["id"]) is None
    assert api.get(f"/api/v1/movie/{heat['id']}").status_code == 404
    [alert] = alerts(api)
    assert alert["title"] == "Removed 1 missing movie" and "Heat (1995)" in alert["body"] and alert["link"] == "/wanted/missing"
    assert Path(heat["path"]).parent.exists()  # nothing on disk was touched


def test_this_years_movies_are_counted_but_never_removed(api: TestClient, nothing_found: None) -> None:  # noqa: F811
    heat = add_heat(api)
    with session_scope() as db:
        row = db.get(MovieRow, heat["id"])
        db.get(MovieMetadataRow, row.movie_metadata_id).year = datetime.now(UTC).year
    for _ in range(6):
        search(api, heat["id"])
    assert searches(heat["id"]) == 6 and alerts(api) == []


def test_a_grab_starts_the_count_again(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    releases = dict(test_api.RELEASES)
    monkeypatch.setattr(test_api, "RELEASES", {})
    heat = add_heat(api)
    search(api, heat["id"])
    search(api, heat["id"])
    assert searches(heat["id"]) == 2
    monkeypatch.setattr(test_api, "RELEASES", releases)
    search(api, heat["id"])
    assert searches(heat["id"]) == 0


def test_a_file_on_disk_starts_the_count_again(api: TestClient, nothing_found: None) -> None:  # noqa: F811
    heat = add_heat(api)
    search(api, heat["id"])
    assert searches(heat["id"]) == 1
    write_video(Path(heat["path"]) / "Heat.1995.1080p.BluRay.x264-GRP.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    assert searches(heat["id"]) == 0


def test_zero_never_removes(api: TestClient, nothing_found: None) -> None:  # noqa: F811
    with session_scope() as db:
        settings.save(db, IndexerOptions(missing_search_limit=0))
    heat = add_heat(api)
    for _ in range(6):
        search(api, heat["id"])
    assert searches(heat["id"]) == 6 and alerts(api) == []
