"""A download Mastarr grabbed never waits for a manual import (Mastarr's addition): the grab names its movie even when
the release name is a year off (a festival premiere), a download with nothing to import fails and is searched for
again, and so does one whose file turned out not to be wanted. Only downloads Mastarr didn't grab ask for a hand."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.metadata import mapping
from mastarr.models import BlocklistRow

from ..downloads.fake_qbit import FakeQBittorrent
from . import test_api
from .conftest import write_video
from .test_api import add_heat, api, complete, fakes, history, info_hash, settle  # noqa: F401 (fixtures)

OFF_BY_ONE = "Heat.1994.1080p.BluRay.x264-GRP"


def manual_import_alerts(api: TestClient) -> list[str]:  # noqa: F811
    return [n["body"] for n in api.get("/api/v1/notifications").json() if n["title"] == "Manual import required"]


def finish(fakes: FakeQBittorrent, downloads: Path, name: str, files: dict[str, bytes]) -> None:  # noqa: F811
    folder = downloads / name
    folder.mkdir(parents=True, exist_ok=True)
    for file, data in files.items():
        (folder / file).write_bytes(data)
    fakes.torrents[info_hash(name).lower()].update(progress=1.0, state="uploading", save_path=str(downloads), content_path=str(folder), eta=8640000)


def test_a_release_named_a_year_off_is_imported(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(test_api, "RELEASES", {1: (OFF_BY_ONE, 10 * 1024**3)})
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    assert history(api, movie["id"]) == [("grabbed", OFF_BY_ONE)]
    api.post("/api/v1/queue/refresh")
    complete(fakes, tmp_path / "downloads" / "mastarr-movies", OFF_BY_ONE)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"] is True
    assert manual_import_alerts(api) == []


def test_a_grab_with_nothing_to_import_fails_and_is_searched_for_again(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:  # noqa: F811
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    [(_, grabbed)] = history(api, movie["id"])
    api.post("/api/v1/queue/refresh")
    finish(fakes, tmp_path / "downloads" / "mastarr-movies", grabbed, {"readme.nfo": b"just a note"})
    api.post("/api/v1/queue/refresh")
    done = settle(api)
    api.post("/api/v1/queue/refresh")
    done = settle(api)
    events = history(api, movie["id"])
    assert ("failed", grabbed) in events and events.count(("grabbed", grabbed)) == 1
    assert events[-1][0] == "grabbed"  # searched again: the next best release
    with session_scope() as db:
        assert [b.source_title for b in db.query(BlocklistRow)] == [grabbed]
    assert manual_import_alerts(api) == []
    assert any(c["name"] == "movies_search" for c in done)


def test_a_grab_that_is_no_longer_an_upgrade_fails_instead_of_waiting(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(test_api, "RELEASES", {2: ("Heat.1995.720p.HDTV.x264-LOL", 5 * 1024**3)})
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    api.post("/api/v1/queue/refresh")
    # a better file turned up in the library meanwhile
    write_video(Path(movie["path"]) / "Heat.1995.1080p.BluRay.x264-GRP.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [movie["id"]]})
    settle(api)
    complete(fakes, tmp_path / "downloads" / "mastarr-movies", "Heat.1995.720p.HDTV.x264-LOL")
    api.post("/api/v1/queue/refresh")
    settle(api)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert ("failed", "Heat.1995.720p.HDTV.x264-LOL") in history(api, movie["id"])
    assert manual_import_alerts(api) == []


def test_the_premiere_year_is_the_secondary_year() -> None:
    def details(*dates: tuple[str, str, int]) -> dict[str, Any]:
        return {"release_dates": {"results": [{"iso_3166_1": c, "release_dates": [{"release_date": d, "type": t}]} for c, d, t in dates]}}

    festival = details(("GB", "2023-10-10T00:00:00.000Z", 1), ("US", "2024-07-26T00:00:00.000Z", 3))
    assert mapping.secondary_year(festival, 2024) == 2023
    assert mapping.secondary_year(details(("US", "2024-07-26T00:00:00.000Z", 3)), 2024) is None
    assert mapping.secondary_year({}, 2024) is None
