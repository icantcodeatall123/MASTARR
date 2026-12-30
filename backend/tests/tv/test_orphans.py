"""File Management > Orphaned Files for series: an episode's file, what's named after it and the series' artwork stay;
a file for an episode without one stays (a disk scan imports it), and so does one for an episode the library doesn't
list (TMDB numbers some series differently); other copies and leftovers are orphans."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr import orphans
from mastarr.db import session_scope
from mastarr.models import EpisodeFileRow, EpisodeRow

from .conftest import settle, write_video
from .test_api import add_series

QUALITY = {"quality": {"id": 4, "name": "HDTV-720p", "source": "television", "resolution": 720}, "revision": {"version": 1, "real": 0, "is_repack": False}}


@pytest.fixture(autouse=True)
def _small_videos(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(orphans, "MIN_VIDEO", 1000)
    orphans.reset()
    yield
    orphans.reset()


def test_series_orphans(api: TestClient) -> None:
    series = add_series(api)
    settle(api)
    folder = Path(series["path"])
    season = folder / "Season 01"
    tracked = write_video(season / "Breaking Bad - S01E03 - And the Bag's in the River HDTV-720p.mkv", 4000)
    for name in ("Season 01/Breaking Bad - S01E03 - And the Bag's in the River HDTV-720p.nfo", "tvshow.nfo", "poster.jpg", "season01-poster.jpg", "Season 01/folder.jpg"):
        write_video(folder / name, 10)
    with session_scope() as db:
        row = EpisodeFileRow(series_id=series["id"], season_number=1, relative_path=f"Season 01/{tracked.name}", size=4000, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.query(EpisodeRow).filter_by(series_id=series["id"], season_number=1, episode_number=3).one().episode_file_id = row.id
    write_video(season / "Breaking.Bad.S01E04.720p.HDTV.x264-GRP.mkv", 4000)  # S01E04 has no file: a disk scan imports it
    write_video(season / "Breaking.Bad.S01E04.720p.HDTV.x264-GRP.srt", 10)
    write_video(season / "Breaking.Bad.S01E03.1080p.BluRay.x264-GRP.mkv", 6000)
    write_video(season / "Breaking.Bad.S09E01.720p.HDTV.x264-GRP.mkv", 3000)  # not an episode TMDB lists
    write_video(season / "Breaking.Bad.Gag.Reel.mkv", 3000)
    write_video(season / "readme.txt", 5)

    assert api.post("/api/v1/orphans/scan", json={"folders": []}).status_code == 200
    settle(api)
    data = api.get("/api/v1/orphans").json()
    found = {Path(i["path"]).name: (i["kind"], i["note"]) for i in data["items"]}
    assert found == {
        "Breaking.Bad.S01E03.1080p.BluRay.x264-GRP.mkv": ("video", "Extra copy"),
        "Breaking.Bad.Gag.Reel.mkv": ("video", "Not an episode"),
        "readme.txt": ("info", None),
    }
    (group,) = [g for g in data["groups"] if g["title"]]
    assert (group["title"]["media_type"], group["title"]["title"]) == ("tv", "Breaking Bad")
