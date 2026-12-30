"""Replace file (a release picked in an interactive search takes a file's place) and what a delete frees, the movie
page's side; Mastarr's additions."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from tests.downloads.fake_qbit import FakeQBittorrent

from .conftest import write_video
from .test_api import (  # noqa: F401 - fixtures
    BLURAY,
    HDTV,
    add_heat,
    api,
    complete,
    fakes,
    history,
    root_of,
    settle,
    torrent,
)
from .test_storage import GB, give_file


def test_replace_file_sends_the_old_one_away_once_the_new_one_downloads(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    movie = add_heat(api)
    settle(api)
    video = give_file(api, movie["id"], 60 * GB)  # a Remux-1080p: both releases rank below it

    releases = {r["title"]: r for r in api.get("/api/v1/release", params={"movie_id": movie["id"]}).json()["releases"]}
    assert any(m.startswith("Existing file") for m in releases[HDTV]["rejections"])
    # a search for its replacement doesn't hold the file against them
    releases = {r["title"]: r for r in api.get("/api/v1/release", params={"movie_id": movie["id"], "replace": True}).json()["releases"]}
    assert releases[HDTV]["rejections"] == [] and releases[BLURAY]["rejections"] == []

    body = {"guid": releases[HDTV]["guid"], "media_type": "movie", "movie_id": movie["id"], "replace": True}
    r = api.post("/api/v1/release", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["replaced"] == {"files": 1, "size": 60 * GB}
    assert [a["files"]["torrents"] for a in fakes.adds] == [torrent(HDTV)]
    assert not video.exists()
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"] is False
    [item] = api.get("/api/v1/recyclebin").json()["items"]
    assert (item["source"], item["title"]) == ("Replaced", "Heat (1995)")
    deleted = next(r for r in api.get("/api/v1/history", params={"movie_id": movie["id"]}).json()["records"] if r["event_type"] == "deleted")
    assert deleted["data"]["reason"] == "replaced"

    # the download imports as the movie's file, though it's a lower quality than the one it replaced
    api.post("/api/v1/queue/refresh")
    complete(fakes, tmp_path / "downloads" / "mastarr-movies", HDTV)
    api.post("/api/v1/queue/refresh")
    settle(api)
    [file] = api.get("/api/v1/moviefile", params={"movie_id": movie["id"]}).json()
    assert file["relative_path"] == f"{HDTV}.mkv"
    assert history(api, movie["id"])[-1] == ("imported", HDTV)


def test_replace_needs_a_title(api: TestClient, fakes: FakeQBittorrent) -> None:
    movie = add_heat(api)
    settle(api)
    [release, *_] = api.get("/api/v1/release", params={"movie_id": movie["id"]}).json()["releases"]
    r = api.post("/api/v1/release", json={"guid": release["guid"], "media_type": "movie", "replace": True})
    assert r.status_code == 422
    assert fakes.adds == []


def test_what_a_delete_frees(api: TestClient, tmp_path: Path) -> None:
    movie = add_heat(api)
    settle(api)
    give_file(api, movie["id"], 60 * GB)
    folder = root_of(api) / "Heat (1995)"
    video = folder / "Heat.1995.1080p.BluRay.REMUX.mkv"
    os.truncate(video, 5000)
    write_video(folder / "Heat.1995.1080p.BluRay.REMUX.en.srt", 300)  # not the library's: goes with the folder
    file_id = api.get(f"/api/v1/movie/{movie['id']}").json()["movie_file"]["id"]

    def frees(**body: object) -> dict[str, int]:
        r = api.post("/api/v1/library/frees", json={"media_type": "movie", **body})
        assert r.status_code == 200, r.text
        return {k: v for k, v in r.json().items() if k in ("size", "frees", "linked", "files")}

    assert frees(ids=[movie["id"]]) == {"size": 5300, "frees": 5300, "linked": 0, "files": 2}
    assert frees(ids=[movie["id"]], what="files") == {"size": 5000, "frees": 5000, "linked": 0, "files": 1}
    assert frees(file_ids=[file_id]) == {"size": 5000, "frees": 5000, "linked": 0, "files": 1}

    # hardlinked to a download that still seeds: deleting it frees nothing
    seeding = tmp_path / "downloads" / "Heat.mkv"
    seeding.parent.mkdir(parents=True)
    os.link(video, seeding)
    assert frees(ids=[movie["id"]]) == {"size": 5300, "frees": 300, "linked": 5000, "files": 2}
    # both links in the library: deleting the folder lets the file go
    os.replace(seeding, folder / "Heat.copy.mkv")
    assert frees(ids=[movie["id"]]) == {"size": 5300, "frees": 5300, "linked": 0, "files": 3}
    assert frees(file_ids=[file_id]) == {"size": 5000, "frees": 0, "linked": 5000, "files": 1}
    assert frees(ids=[]) == {"size": 0, "frees": 0, "linked": 0, "files": 0}
