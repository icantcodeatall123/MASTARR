"""File Management > Drive Space (what's on the tracked drives) and the Movies page's Downgrade (titles replaced at a
smaller quality profile), Mastarr's storage tools."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import MovieFileRow, MovieRow, QualityProfileRow

from .conftest import write_video
from .test_api import add_heat, api, fakes, root_of, settle  # noqa: F401 - fixtures

GB = 1_000_000_000
QUALITY = {"quality": {"id": 30, "name": "Remux-1080p", "source": "bluray", "resolution": 1080, "modifier": "remux"}, "revision": {"version": 1, "real": 0, "is_repack": False}}


def give_file(client: TestClient, movie_id: int, size: int) -> Path:
    """Heat (1995) has a file of `size` bytes as far as the library knows (a tiny one on disk)."""
    settle(client)  # adding the movie rescans it: done before the size is faked, or the rescan puts the real size back
    folder = root_of(client) / "Heat (1995)"
    video = write_video(folder / "Heat.1995.1080p.BluRay.REMUX.mkv")
    with session_scope() as db:
        row = MovieFileRow(movie_id=movie_id, relative_path=video.name, size=size, quality=QUALITY, languages=[1])
        db.add(row)
        db.flush()
        db.get(MovieRow, movie_id).movie_file_id = row.id
    return video


def other_profile() -> int:
    with session_scope() as db:
        return db.query(QualityProfileRow).filter(QualityProfileRow.media_type == "movie", QualityProfileRow.name != "Any").first().id


def test_drive_space(api: TestClient, tmp_path: Path) -> None:
    assert api.get("/api/v1/drivespace").json() == {"drives": []}
    choices = api.get("/api/v1/drivespace/drives").json()
    assert choices and all({"path", "label", "kind", "total", "free", "online", "suggested"} <= set(d) for d in choices)
    assert any(d["suggested"] for d in choices)  # the drive holding the root folder

    assert api.put("/api/v1/drivespace", json={"drives": [str(tmp_path / "nowhere")]}).status_code == 422
    movie = add_heat(api)
    give_file(api, movie["id"], 3 * GB)
    r = api.put("/api/v1/drivespace", json={"drives": [str(tmp_path), str(tmp_path)]})
    assert r.status_code == 200, r.text
    (drive,) = api.get("/api/v1/drivespace").json()["drives"]
    assert drive["path"] == str(tmp_path) and drive["online"]
    assert drive["total"] > 0 and drive["free"] > 0 and drive["used"] == drive["total"] - drive["free"]
    assert (drive["movies"], drive["tv"]) == (3 * GB, 0)  # the library's movie files on that drive
    assert api.get("/api/v1/settings/storage").json()["values"]["drives"] == [str(tmp_path)]  # deduplicated


def test_downgrade_from_the_movies_page(api: TestClient) -> None:
    """Movies > select > Downgrade: the picked titles switch to the chosen profile, their files go and they're searched."""
    movie = add_heat(api)
    settle(api)
    video = give_file(api, movie["id"], 60 * GB)
    smaller = other_profile()
    r = api.post("/api/v1/downgrade", json={"media_type": "movie", "ids": [movie["id"]], "profile_id": smaller})
    assert r.status_code == 200, r.text
    assert r.json() == {"freed": 60 * GB, "searching": 1, "recycle_days": 7}
    assert not video.exists()
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["quality_profile_id"] == smaller
    [item] = api.get("/api/v1/recyclebin").json()["items"]
    assert item["source"] == "Downgrade"
    recent = settle(api)
    assert any(c["name"] == "movies_search" and c["body"]["movie_ids"] == [movie["id"]] for c in recent)
    # nothing left to replace
    assert api.post("/api/v1/downgrade", json={"media_type": "movie", "ids": [movie["id"]], "profile_id": smaller}).status_code == 422
