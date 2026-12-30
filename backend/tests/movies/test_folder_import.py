"""Library Import from any folder (mastarr/folderimport.py): the scan names each movie, the import adds the ones that
are new and moves their files into the library, renamed."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr import folderimport

from .conftest import write_video
from .test_api import BLURAY, HDTV, api, fakes, profile_id, root_of, settle  # noqa: F401 - fixtures


def test_movie_terms() -> None:
    assert folderimport.movie_term("Heat.1995.1080p.BluRay.x264-GRP") == "Heat (1995)"
    assert folderimport.movie_term("Heat (1995)") == "Heat (1995)"
    assert folderimport.movie_term("Inception") is None  # no year: the page looks the name up as it is


def test_scan_then_move_a_new_movie_in(api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    source = tmp_path / "old drive"
    video = write_video(source / BLURAY / f"{BLURAY}.mkv")
    write_video(source / BLURAY / f"{BLURAY}.nfo")
    write_video(source / "Empty folder" / "notes.txt")
    write_video(source / "Breaking.Bad.S01.720p.HDTV.x264-GRP" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")  # the TV tab's

    r = api.get("/api/v1/folderimport/scan", params={"folder": str(source), "media_type": "movie"})
    assert r.status_code == 200, r.text
    [item] = r.json()
    assert (item["name"], item["term"], item["paths"], item["files"]) == (BLURAY, "Heat (1995)", [str(source / BLURAY)], 1)

    add = {"quality_profile_id": profile_id("Any"), "root_folder_path": str(root_of(api)), "monitored": True}
    r = api.post("/api/v1/folderimport", json={"media_type": "movie", "mode": "move", "add": add, "items": [{"tmdb_id": 949, "paths": item["paths"], "name": item["name"]}]})
    assert r.status_code == 201, r.text
    [command] = [c for c in settle(api) if c["id"] == r.json()["id"]]
    assert command["status"] == "completed" and command["message"].startswith("1 file imported, 1 added to the library"), command

    [movie] = api.get("/api/v1/movie").json()
    assert movie["tmdb_id"] == 949 and movie["has_file"] is True
    assert (root_of(api) / "Heat (1995)" / f"{BLURAY}.mkv").exists()
    assert not video.exists()  # moved, and the folder left without videos is cleaned up (Radarr's rule)
    assert not (source / BLURAY).exists()
    assert api.get("/api/v1/folderimport/scan", params={"folder": str(source), "media_type": "movie"}).json() == []


def test_a_movie_already_in_the_library_gets_the_file_copied_in(api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    root = root_of(api)
    r = api.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root)})
    assert r.status_code == 201
    settle(api)
    video = write_video(tmp_path / "loose" / f"{HDTV}.mkv")
    [item] = api.get("/api/v1/folderimport/scan", params={"folder": str(tmp_path / "loose"), "media_type": "movie"}).json()
    assert item["paths"] == [str(video)] and item["term"] == "Heat (1995)"

    add = {"quality_profile_id": profile_id("Any"), "root_folder_path": str(root)}
    assert api.post("/api/v1/folderimport", json={"media_type": "movie", "mode": "copy", "add": add, "items": [{"tmdb_id": 949, "paths": item["paths"]}]}).status_code == 201
    settle(api)
    assert len(api.get("/api/v1/movie").json()) == 1
    assert (root / "Heat (1995)" / f"{HDTV}.mkv").exists() and video.exists()


def test_import_needs_a_root_folder_and_a_known_folder(api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    r = api.post("/api/v1/folderimport", json={"media_type": "movie", "add": {"quality_profile_id": None}, "items": [{"tmdb_id": 949, "paths": ["x"]}]})
    assert r.status_code == 422
    assert api.get("/api/v1/folderimport/scan", params={"folder": str(tmp_path / "nope"), "media_type": "movie"}).status_code == 404


def test_analyze_pairs_any_file_with_a_library_movie(api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    """Library Import's Analyze: Manual Import over several paths, a file with a name nothing can read paired with the
    movie chosen by hand."""
    r = api.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root_of(api))})
    movie = r.json()
    settle(api)
    odd = write_video(tmp_path / "home videos" / "video.mkv")
    other = write_video(tmp_path / "more" / f"{HDTV}.mkv")
    params = [("folder", str(odd)), ("folder", str(other.parent)), ("movie_id", str(movie["id"]))]
    items = api.get("/api/v1/manualimport", params=params).json()
    assert sorted(i["path"] for i in items) == sorted([str(odd), str(other)])
    assert {i["movie"]["id"] for i in items} == {movie["id"]}
    unpinned = api.get("/api/v1/manualimport", params={"folder": str(odd)}).json()
    assert unpinned[0]["movie"] is None and unpinned[0]["rejections"][0]["message"] == "Unknown Movie"
