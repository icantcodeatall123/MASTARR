"""Moving series: another root folder from the Edit dialog (MoveSeriesService) and a root folder's new path."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import settle, tv_root, write_video
from .test_api import add_series


def test_edit_moves_the_series_to_another_root_folder(api: TestClient, tmp_path: Path) -> None:
    series = add_series(api)
    video = write_video(Path(series["path"]) / "Season 01" / "Breaking.Bad.S01E01.720p.HDTV.x264-LOL.mkv")
    target = tmp_path / "media2" / "tv"
    target.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(target), "media_type": "tv"}).status_code == 201

    folder = Path(series["path"]).name
    r = api.put(f"/api/v1/series/{series['id']}?move_files=true", json={"root_folder_path": str(target), "path": str(target / folder)})
    assert r.status_code == 200, r.text
    assert r.json()["root_folder_path"] == str(target)
    command = next(c for c in settle(api) if c["name"] == "move_titles")
    assert command["status"] == "completed" and command["body"]["media_type"] == "tv"
    assert (target / folder / "Season 01" / video.name).is_file() and not video.exists()


def test_changing_the_tv_root_folder_moves_its_series(api: TestClient, tmp_path: Path) -> None:
    series = add_series(api)
    video = write_video(Path(series["path"]) / "Season 01" / "Breaking.Bad.S01E01.720p.HDTV.x264-LOL.mkv")
    [folder] = api.get("/api/v1/rootfolder", params={"media_type": "tv"}).json()
    target = tmp_path / "bigdrive" / "tv"
    target.mkdir(parents=True)
    r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": str(target), "move_files": True})
    assert r.status_code == 200 and r.json()["titles"] == 1, r.text
    settle(api)
    after = api.get(f"/api/v1/series/{series['id']}").json()
    assert (after["path"], after["root_folder_path"]) == (str(target / Path(series["path"]).name), str(target))
    assert (Path(after["path"]) / "Season 01" / video.name).is_file() and not video.exists()
    assert tv_root(api) == target
    # the movie root folders are separate
    assert api.get("/api/v1/rootfolder").json() == []
