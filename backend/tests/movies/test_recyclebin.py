"""File Management > Recycle Bin: deleted files wait on their own drive (a test folder here) for the days kept, then go
for good; a restore puts them back and the title is rescanned into the library."""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from mastarr.db import session_scope, utcnow
from mastarr.models import MovieFileRow, MovieRow, RecycledRow, SubtitleFileRow

from .conftest import write_video
from .test_api import add_heat, api, fakes, root_of, settle  # noqa: F401 - fixtures

QUALITY = {"quality": {"id": 7, "name": "Bluray-1080p", "source": "bluray", "resolution": 1080, "modifier": "none"}, "revision": {"version": 1, "real": 0, "is_repack": False}}


def heat_with_file(client: TestClient) -> tuple[dict, Path, Path]:
    movie = add_heat(client)
    folder = root_of(client) / "Heat (1995)"
    video = write_video(folder / "Heat (1995) Bluray-1080p.mkv", 5000)
    subtitles = write_video(folder / "Heat (1995) Bluray-1080p.en.srt", 10)
    with session_scope() as db:
        row = MovieFileRow(movie_id=movie["id"], relative_path=video.name, size=5000, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.get(MovieRow, movie["id"]).movie_file_id = row.id
        db.add(SubtitleFileRow(movie_id=movie["id"], movie_file_id=row.id, relative_path=subtitles.name, extension=".srt"))
    return movie, video, subtitles


def file_id(client: TestClient, movie_id: int) -> int:
    [file] = client.get("/api/v1/moviefile", params={"movie_id": movie_id}).json()
    return file["id"]


def test_deleted_file_waits_in_the_bin_and_comes_back(api: TestClient, config_dir: Path) -> None:
    movie, video, subtitles = heat_with_file(api)
    assert api.delete(f"/api/v1/moviefile/{file_id(api, movie['id'])}").status_code == 204
    assert not video.exists() and not subtitles.exists()
    data = api.get("/api/v1/recyclebin").json()
    (item,) = data["items"]
    assert (item["source"], item["title"], item["files"], item["size"], data["days"]) == ("Deleted in Mastarr", "Heat (1995)", 2, 5010, 7)
    assert item["expires_at"] and data["total_size"] == 5010
    assert data["bins"][0]["path"] == str(config_dir / "drive" / ".mastarr-recycle")  # the drive's root (a test folder)
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"] is False

    r = api.post(f"/api/v1/recyclebin/{item['id']}/restore")
    assert r.status_code == 200, r.text
    assert video.exists() and subtitles.exists()
    settle(api)
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"] is True  # rescanned into the library
    assert api.get("/api/v1/recyclebin").json()["items"] == []
    assert not any((config_dir / "drive" / ".mastarr-recycle").iterdir())


def test_restore_never_overwrites(api: TestClient) -> None:
    movie, video, _ = heat_with_file(api)
    api.delete(f"/api/v1/moviefile/{file_id(api, movie['id'])}")
    write_video(video, 99)  # something new took its place
    (item,) = api.get("/api/v1/recyclebin").json()["items"]
    r = api.post(f"/api/v1/recyclebin/{item['id']}/restore")
    assert r.status_code == 409 and "already" in r.json()["detail"]
    assert video.stat().st_size == 99 and len(api.get("/api/v1/recyclebin").json()["items"]) == 1


def test_delete_now_empty_and_cleanup(api: TestClient) -> None:
    movie, _, _ = heat_with_file(api)
    api.delete(f"/api/v1/moviefile/{file_id(api, movie['id'])}")
    (item,) = api.get("/api/v1/recyclebin").json()["items"]
    folder = Path(api.get("/api/v1/recyclebin").json()["bins"][0]["path"])
    assert api.delete(f"/api/v1/recyclebin/{item['id']}").json() == {"freed": 5010}
    assert api.get("/api/v1/recyclebin").json()["items"] == [] and not any(folder.iterdir())

    # a deleted movie folder, kept past the days: the cleanup takes it
    root = root_of(api)
    assert api.delete(f"/api/v1/movie/{movie['id']}", params={"delete_files": "true"}).status_code == 204
    assert not (root / "Heat (1995)").exists()
    (item,) = api.get("/api/v1/recyclebin").json()["items"]
    assert item["is_folder"] and item["title"] == "Heat (1995)"
    with session_scope() as db:
        db.get(RecycledRow, item["id"]).deleted_at = utcnow() - timedelta(days=8)
    from mastarr import recyclebin

    with session_scope() as db:
        assert recyclebin.cleanup(db) == 1
    assert api.get("/api/v1/recyclebin").json()["items"] == [] and not any(folder.iterdir())

    # empty takes everything
    movie = add_heat(api)
    write_video(root / "Heat (1995)" / "a.mkv", 100)
    api.delete(f"/api/v1/movie/{movie['id']}", params={"delete_files": "true"})
    assert api.post("/api/v1/recyclebin/empty").json()["freed"] == 100


def test_off_deletes_for_good(api: TestClient) -> None:
    assert api.put("/api/v1/recyclebin/settings", json={"days": 0}).json() == {"days": 0}
    movie, video, _ = heat_with_file(api)
    api.delete(f"/api/v1/moviefile/{file_id(api, movie['id'])}")
    assert not video.exists()
    data = api.get("/api/v1/recyclebin").json()
    assert data["days"] == 0 and data["items"] == []


def test_bin_falls_back_to_the_root_folder(api: TestClient, monkeypatch: object, tmp_path: Path) -> None:
    """A drive root the bin can't be made in: it goes in the root folder (hidden, so library imports and Plex skip it)."""
    from mastarr import recyclebin

    blocked = tmp_path / "not-a-folder"
    blocked.write_text("")
    monkeypatch.setattr(recyclebin, "volume_root", lambda _p: str(blocked))  # type: ignore[attr-defined]
    movie, video, _ = heat_with_file(api)
    api.delete(f"/api/v1/moviefile/{file_id(api, movie['id'])}")
    (item,) = api.get("/api/v1/recyclebin").json()["items"]
    assert api.get("/api/v1/recyclebin").json()["bins"][0]["path"] == os.path.join(str(root_of(api)), ".mastarr-recycle")
    assert item["original_path"] == str(video)
