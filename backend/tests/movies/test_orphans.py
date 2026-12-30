"""File Management > Orphaned Files: files in the root folders that nothing in the library points to (leftovers in a
title's folder, folders that aren't any title's, files lying in the root folder), never the library's files, what
goes with them (subtitles, .nfo, artwork), extras or a video a disk scan would import; deleted only when picked, to
the Recycle Bin."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr import orphans
from mastarr.db import session_scope
from mastarr.models import MovieFileRow, MovieRow, SubtitleFileRow

from .conftest import write_video
from .test_api import add_heat, api, fakes, root_of, settle  # noqa: F401 - fixtures

QUALITY = {"quality": {"id": 7, "name": "Bluray-1080p", "source": "bluray", "resolution": 1080, "modifier": "none"}, "revision": {"version": 1, "real": 0, "is_repack": False}}


@pytest.fixture(autouse=True)
def _small_videos(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(orphans, "MIN_VIDEO", 1000)  # test videos are tiny; samples are still told apart
    orphans.reset()
    yield
    orphans.reset()


def heat_with_leftovers(client: TestClient) -> tuple[dict, Path]:
    """Heat with its file and everything that goes with it, and leftovers beside them."""
    movie = add_heat(client)
    settle(client)  # the add's own disk scan is done
    folder = root_of(client) / "Heat (1995)"
    tracked = write_video(folder / "Heat (1995) Bluray-1080p.mkv", 4000)
    # the library's: named after its file, the subtitle it knows, artwork and info, extras
    for name in ("Heat (1995) Bluray-1080p.en.srt", "Heat (1995) Bluray-1080p.nfo", "Heat (1995) Bluray-1080p-thumb.jpg", "Subs/English.srt", "poster.jpg", "fanart.jpg", "movie.nfo", "Heat-trailer.mkv", "Featurettes/Making of.mkv", "@eaDir/Heat.mkv/SYNOVIDEO_VIDEO_SCREENSHOT.jpg", "Thumbs.db"):
        write_video(folder / name, 10)
    with session_scope() as db:
        row = MovieFileRow(movie_id=movie["id"], relative_path=tracked.name, size=4000, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.get(MovieRow, movie["id"]).movie_file_id = row.id
        db.add(SubtitleFileRow(movie_id=movie["id"], movie_file_id=row.id, relative_path="Subs/English.srt", extension=".srt"))
    return movie, folder


def scan(client: TestClient, folders: list[str] | None = None) -> dict:
    assert client.post("/api/v1/orphans/scan", json={"folders": folders or []}).status_code == 200
    settle(client)
    data = client.get("/api/v1/orphans").json()
    assert data["running"] is False and data["scanned_at"]
    return data


def test_finds_what_the_library_doesnt_know(api: TestClient) -> None:
    movie, folder = heat_with_leftovers(api)
    root = root_of(api)
    write_video(folder / "Heat.1995.720p.BluRay.x264-GRP.mkv", 3000)
    write_video(folder / "Sample" / "heat-sample.mkv", 500)
    write_video(folder / "Heat.1995.720p.BluRay.x264-GRP.nfo", 20)
    write_video(folder / "RARBG.txt", 30)
    write_video(folder / "Heat.1995.mkv.!qB", 700)
    write_video(root / "Old Movie (1990)" / "Old Movie (1990).mkv", 5000)
    write_video(root / "Old Movie (1990)" / "Old Movie (1990).en.srt", 50)
    write_video(root / "stray.mkv", 2500)
    data = scan(api)

    found = {Path(i["path"]).relative_to(root).as_posix(): i for i in data["items"]}
    assert set(found) == {
        "Heat (1995)/Heat.1995.720p.BluRay.x264-GRP.mkv",
        "Heat (1995)/Sample/heat-sample.mkv",
        "Heat (1995)/Heat.1995.720p.BluRay.x264-GRP.nfo",
        "Heat (1995)/RARBG.txt",
        "Heat (1995)/Heat.1995.mkv.!qB",
        "Old Movie (1990)",
        "stray.mkv",
    }
    copy = found["Heat (1995)/Heat.1995.720p.BluRay.x264-GRP.mkv"]
    assert (copy["kind"], copy["note"], copy["group"]) == ("video", "Extra copy", str(folder))
    assert found["Heat (1995)/Sample/heat-sample.mkv"]["note"] == "Sample"
    assert [found[k]["kind"] for k in ("Heat (1995)/RARBG.txt", "Heat (1995)/Heat.1995.mkv.!qB", "stray.mkv")] == ["info", "partial", "video"]
    old = found["Old Movie (1990)"]
    assert (old["kind"], old["files"], old["size"], old["group"]) == ("folder", 2, 5050, str(root))
    assert data["size"] == sum(i["size"] for i in data["items"])
    (title,) = [g for g in data["groups"] if g["title"]]
    assert (title["key"], title["title"]["title"], title["title"]["id"]) == (str(folder), "Heat", movie["id"])

    # picked ones go to the Recycle Bin, the rest stay
    picked = [copy["path"], old["path"], found["Heat (1995)/Sample/heat-sample.mkv"]["path"]]
    r = api.post("/api/v1/orphans/delete", json={"paths": picked})
    assert r.status_code == 200, r.text
    assert r.json() == {"moved": 3000 + 5050 + 500, "freed": 3000 + 5050 + 500, "deleted": 3, "errors": [], "recycle_days": 7}
    assert not Path(copy["path"]).exists() and not (root / "Old Movie (1990)").exists()
    assert not (folder / "Sample").exists()  # left empty
    assert (folder / "RARBG.txt").exists() and (folder / "Heat (1995) Bluray-1080p.mkv").exists() and (folder / "poster.jpg").exists()
    assert len(api.get("/api/v1/orphans").json()["items"]) == 4
    bin_items = api.get("/api/v1/recyclebin").json()["items"]
    assert sorted((i["source"], i["title"]) for i in bin_items) == [("Orphaned Files", "Heat (1995)"), ("Orphaned Files", "Heat (1995)"), ("Orphaned Files", "Old Movie (1990)")]


def test_a_video_a_disk_scan_would_import_isnt_an_orphan(api: TestClient) -> None:
    add_heat(api)  # no file yet
    folder = root_of(api) / "Heat (1995)"
    write_video(folder / "Heat.1995.1080p.BluRay.x264-GRP.mkv", 4000)
    write_video(folder / "Heat.1995.1080p.BluRay.x264-GRP.en.srt", 10)
    write_video(folder / "Heat.1995.sample.mkv", 4000)
    data = scan(api)
    assert [(Path(i["path"]).name, i["note"]) for i in data["items"]] == [("Heat.1995.sample.mkv", "Sample")]


def test_only_picked_paths_from_the_last_scan_that_still_arent_the_librarys(api: TestClient) -> None:
    movie, folder = heat_with_leftovers(api)
    other = write_video(folder / "Heat.1995.720p.BluRay.x264-GRP.mkv", 3000)
    scan(api)
    outside = write_video(folder / "since-the-scan.txt", 5)
    # never anything the scan didn't find
    r = api.post("/api/v1/orphans/delete", json={"paths": [str(outside)]})
    assert r.status_code == 422 and other.exists() and outside.exists()
    # a file the library took since the scan stays
    with session_scope() as db:
        db.get(MovieFileRow, db.get(MovieRow, movie["id"]).movie_file_id).relative_path = other.name
    r = api.post("/api/v1/orphans/delete", json={"paths": [str(other)]})
    assert r.status_code == 200 and r.json()["deleted"] == 0 and len(r.json()["errors"]) == 1
    assert other.exists()


def test_only_the_chosen_root_folders(api: TestClient, tmp_path: Path) -> None:
    heat_with_leftovers(api)
    write_video(root_of(api) / "stray.mkv", 2500)
    other_root = tmp_path / "other-root"
    other_root.mkdir()
    write_video(other_root / "Nothing (2000)" / "x.mkv", 100)
    assert api.post("/api/v1/rootfolder", json={"path": str(other_root)}).status_code in (200, 201)
    data = scan(api, [str(other_root)])
    assert data["folders"] == [str(other_root)]
    assert [Path(i["path"]).name for i in data["items"]] == ["Nothing (2000)"]


def test_a_folder_named_for_a_library_title_says_so(api: TestClient) -> None:
    movie, folder = heat_with_leftovers(api)
    stray = write_video(root_of(api) / "Heat.1995.2160p.UHD.BluRay.x265-OTHER" / "heat.2160p.mkv", 5000)
    linked = root_of(api) / "Heat.1995.1080p.BluRay.x264-GRP.mkv"
    os.link(folder / "Heat (1995) Bluray-1080p.mkv", linked)  # the library's file, hardlinked: frees nothing
    data = scan(api)
    found = {i["path"]: i for i in data["items"]}
    item = found[str(stray.parent)]
    assert (item["kind"], item["note"], item["linked"], item["frees"]) == ("folder", "Named for Heat (1995)", False, 5000)
    assert (item["match"]["media_type"], item["match"]["id"]) == ("movie", movie["id"])
    assert (found[str(linked)]["linked"], found[str(linked)]["size"], found[str(linked)]["frees"]) == (True, 4000, 0)
    assert (data["size"], data["frees"]) == (9000, 5000)


def test_a_copy_of_a_movie_without_a_file_waits_to_be_imported(api: TestClient) -> None:
    add_heat(api)  # no file yet
    settle(api)
    write_video(root_of(api) / "Heat.1995.2160p.UHD.BluRay.x265-OTHER.mkv", 5000)
    write_video(root_of(api) / "Heat.1995.1080p.BluRay.x264-GRP" / "heat.mkv", 5000)
    assert scan(api)["items"] == []
