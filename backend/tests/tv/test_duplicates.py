"""File Management > Duplicates for series: another file for an episode that has one is a copy; a file for an episode
without one isn't (a disk scan imports it)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr import duplicates
from mastarr.db import session_scope
from mastarr.models import EpisodeFileRow, EpisodeRow

from .conftest import settle, write_video
from .test_api import add_series

QUALITY = {"quality": {"id": 4, "name": "HDTV-720p", "source": "television", "resolution": 720}, "revision": {"version": 1, "real": 0, "is_repack": False}}


@pytest.fixture(autouse=True)
def _small_videos(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(duplicates, "MIN_SIZE", 1000)
    duplicates.reset()
    yield
    duplicates.reset()


def test_episode_copies(api: TestClient) -> None:
    series = add_series(api)
    season = Path(series["path"]) / "Season 01"
    tracked = write_video(season / "Breaking Bad - S01E03 - And the Bag's in the River HDTV-720p.mkv", 4000)
    with session_scope() as db:
        row = EpisodeFileRow(series_id=series["id"], season_number=1, relative_path=f"Season 01/{tracked.name}", size=4000, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.query(EpisodeRow).filter_by(series_id=series["id"], season_number=1, episode_number=3).one().episode_file_id = row.id
    copy = write_video(season / "Breaking.Bad.S01E03.1080p.BluRay.x264-GRP.mkv", 6000)
    unimported = write_video(season / "Breaking.Bad.S01E04.720p.HDTV.x264-GRP.mkv", 4000)  # S01E04 has no file

    assert api.post("/api/v1/duplicates/scan").status_code == 200
    settle(api)
    (group,) = api.get("/api/v1/duplicates").json()["groups"]
    assert (group["media_type"], group["title"], group["label"], group["keep"], group["wasted"]) == ("tv", "Breaking Bad", "S01E03", str(tracked), 6000)
    assert [Path(f["path"]).name for f in group["files"]] == [tracked.name, copy.name]
    assert group["files"][1]["quality"] == "Bluray-1080p"

    r = api.post("/api/v1/duplicates/resolve", json={"groups": [{"key": group["key"], "keep": str(tracked)}]})
    assert r.status_code == 200, r.text
    assert r.json()["freed"] == 6000
    assert tracked.exists() and not copy.exists() and unimported.exists()
