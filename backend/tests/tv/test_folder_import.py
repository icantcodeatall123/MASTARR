"""Library Import from any folder for series (mastarr/folderimport.py): season folders and loose episodes gather into
one show, which is added, gets its episodes, and has the files moved in renamed."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr import folderimport

from .conftest import profile_id, settle, tv_root, write_video


def test_series_terms() -> None:
    assert folderimport.series_term("Breaking.Bad.S01.1080p.BluRay.x264-GRP") == "Breaking Bad"
    assert folderimport.series_term("Season 2") is None  # the show comes from the files' names
    assert folderimport.series_term("Breaking Bad (2008)") is None  # looked up as it is


def test_scan_gathers_a_show_and_moves_it_in(api: TestClient, tmp_path: Path) -> None:
    source = tmp_path / "old drive"
    pack = "Breaking.Bad.S01.720p.HDTV.x264-GRP"
    first = write_video(source / pack / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")
    write_video(source / pack / "Breaking.Bad.S01E02.720p.HDTV.x264-GRP.mkv")
    season_two = write_video(source / "Season 2" / "Breaking.Bad.S02E01.720p.HDTV.x264-GRP.mkv")
    loose = write_video(source / "Breaking.Bad.S02E02.720p.HDTV.x264-GRP.mkv")
    write_video(source / "Heat.1995.1080p.BluRay.x264-GRP" / "Heat.1995.1080p.BluRay.x264-GRP.mkv")  # the movies' tab's

    r = api.get("/api/v1/folderimport/scan", params={"folder": str(source), "media_type": "tv"})
    assert r.status_code == 200, r.text
    [item] = r.json()
    assert item["term"] == "Breaking Bad" and item["files"] == 4
    assert sorted(item["paths"]) == sorted([str(source / pack), str(source / "Season 2"), str(loose)])

    add = {"quality_profile_id": profile_id("Any"), "root_folder_path": str(tv_root(api)), "monitor": "all", "season_folder": True}
    r = api.post("/api/v1/folderimport", json={"media_type": "tv", "mode": "move", "add": add, "items": [{"tmdb_id": 1396, "paths": item["paths"], "name": item["name"]}]})
    assert r.status_code == 201, r.text
    [command] = [c for c in settle(api) if c["id"] == r.json()["id"]]
    assert command["status"] == "completed" and command["message"].startswith("4 files imported, 1 added to the library"), command

    [series] = api.get("/api/v1/series").json()
    assert series["tmdb_id"] == 1396 and series["statistics"]["episode_file_count"] == 4
    show = Path(series["path"])
    assert show.parent == tv_root(api)
    moved = sorted(p.relative_to(show).parts[0] for p in show.rglob("*.mkv"))
    assert moved == ["Season 1", "Season 1", "Season 2", "Season 2"]  # renamed into season folders
    assert not first.exists() and not season_two.exists() and not loose.exists()
