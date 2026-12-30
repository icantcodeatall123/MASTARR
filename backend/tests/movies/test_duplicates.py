"""File Management > Duplicates: extra copies of a movie (in its folder, or in another folder named for it), never
samples, extras or Plex's own; resolved by keeping the library's file or a copy, which is imported in its place."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr import duplicates
from mastarr.db import session_scope
from mastarr.models import MovieFileRow, MovieRow

from .conftest import write_video
from .test_api import add_heat, api, fakes, root_of, settle  # noqa: F401 - fixtures

QUALITY = {"quality": {"id": 7, "name": "Bluray-1080p", "source": "bluray", "resolution": 1080, "modifier": "none"}, "revision": {"version": 1, "real": 0, "is_repack": False}}


@pytest.fixture(autouse=True)
def _small_videos(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(duplicates, "MIN_SIZE", 1000)  # test videos are tiny; extras and samples are still told apart by name
    duplicates.reset()
    yield
    duplicates.reset()


def heat_with_copies(client: TestClient) -> tuple[dict, Path, Path, Path]:
    """Heat with its file, a 720p copy beside it, a copy in a stray folder, and things that aren't copies."""
    movie = add_heat(client)
    folder = root_of(client) / "Heat (1995)"
    tracked = write_video(folder / "Heat (1995) Bluray-1080p.mkv", 4000)
    with session_scope() as db:
        row = MovieFileRow(movie_id=movie["id"], relative_path=tracked.name, size=4000, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.get(MovieRow, movie["id"]).movie_file_id = row.id
    copy = write_video(folder / "Heat.1995.720p.BluRay.x264-GRP.mkv", 3000)
    write_video(folder / "Heat.1995.720p.BluRay.x264-GRP.en.srt", 10)
    write_video(folder / "Heat.1995.sample.mkv", 2000)
    write_video(folder / "Heat-trailer.mkv", 2000)
    write_video(folder / "Featurettes" / "Making of.mkv", 2000)
    stray = write_video(root_of(client) / "Heat.1995.2160p.UHD.BluRay.x265-OTHER" / "heat.2160p.mkv", 5000)
    write_video(root_of(client) / "Some Home Video" / "video.mkv", 5000)  # named for nothing in the library
    return movie, tracked, copy, stray


def scan(client: TestClient) -> dict:
    assert client.post("/api/v1/duplicates/scan").status_code == 200
    settle(client)
    data = client.get("/api/v1/duplicates").json()
    assert data["running"] is False and data["scanned_at"]
    return data


def test_finds_copies_and_keeps_the_library_file(api: TestClient) -> None:
    movie, tracked, copy, stray = heat_with_copies(api)
    data = scan(api)
    (group,) = data["groups"]
    assert (group["key"], group["title"], group["year"], group["keep"]) == (f"movie:{movie['id']}", "Heat", 1995, str(tracked))
    files = {Path(f["path"]).name: f for f in group["files"]}
    assert set(files) == {tracked.name, copy.name, stray.name}
    assert files[tracked.name]["tracked"] and not files[copy.name]["tracked"]
    assert (files[copy.name]["quality"], files[stray.name]["quality"]) == ("Bluray-720p", "Bluray-2160p")
    assert files[stray.name]["other_folder"] == str(stray.parent) and files[copy.name]["other_folder"] is None
    assert group["wasted"] == data["wasted"] == 3000 + 5000

    r = api.post("/api/v1/duplicates/resolve", json={"groups": [{"key": group["key"], "keep": str(tracked)}]})
    assert r.status_code == 200, r.text
    assert r.json() == {"freed": 8000, "resolved": 1, "errors": [], "recycle_days": 7}
    assert tracked.exists() and not copy.exists() and not stray.exists()
    assert not copy.with_name("Heat.1995.720p.BluRay.x264-GRP.en.srt").exists()  # its subtitles went with it
    assert not stray.parent.exists()  # the stray folder had nothing else in it
    assert (tracked.parent / "Heat.1995.sample.mkv").exists() and (tracked.parent / "Heat-trailer.mkv").exists()
    assert api.get("/api/v1/duplicates").json()["groups"] == []
    # they wait in the recycle bin: the copy with its subtitles, and the stray copy
    bin_items = api.get("/api/v1/recyclebin").json()["items"]
    assert sorted((i["source"], i["title"], i["files"]) for i in bin_items) == [("Duplicates", "Heat (1995)", 1), ("Duplicates", "Heat (1995)", 2)]


def test_keeping_a_copy_imports_it_in_place(api: TestClient) -> None:
    movie, tracked, copy, stray = heat_with_copies(api)
    group = scan(api)["groups"][0]
    r = api.post("/api/v1/duplicates/resolve", json={"groups": [{"key": group["key"], "keep": str(stray)}]})
    assert r.status_code == 200, r.text
    assert r.json()["errors"] == [] and r.json()["freed"] == 4000 + 3000
    assert not tracked.exists() and not copy.exists() and not stray.exists()
    heat = api.get(f"/api/v1/movie/{movie['id']}").json()
    assert heat["has_file"]
    [file] = api.get("/api/v1/moviefile", params={"movie_id": movie["id"]}).json()
    assert (Path(heat["path"]) / file["relative_path"]).exists()  # moved into the movie's folder
    assert file["quality"]["quality"]["name"] == "Bluray-2160p"
    # the library's old file went to the recycle bin, not away for good
    old = [i for i in api.get("/api/v1/recyclebin").json()["items"] if i["original_path"] == str(tracked)]
    assert len(old) == 1 and old[0]["size"] == 4000


def test_resolve_only_what_the_scan_found(api: TestClient) -> None:
    heat_with_copies(api)
    group = scan(api)["groups"][0]
    r = api.post("/api/v1/duplicates/resolve", json={"groups": [{"key": group["key"], "keep": "C:\\Windows\\notepad.exe"}]})
    assert r.status_code == 422
    r = api.post("/api/v1/duplicates/resolve", json={"groups": [{"key": "movie:999", "keep": group["keep"]}]})
    assert r.status_code == 422
