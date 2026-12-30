"""The movie list's select mode (Radarr's MovieEditorController): the same changes to many movies, moving them to
another root folder, and deleting them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.core.config import get_env
from mastarr.metadata import collections, tmdb

from ..metadata.fake_tmdb import V3_KEY, FakeTmdb
from .conftest import profile_id, write_video
from .test_api import settle
from .test_collections import JAWS, JAWS_2


@pytest.fixture
def api(config_dir: Path, admin_client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    collections.reset()
    fake = FakeTmdb()
    fake.movies.update({m["id"]: m for m in (JAWS, JAWS_2)})
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake))
    for name in ("movies", "movies2"):
        (tmp_path / "media" / name).mkdir(parents=True)
        assert admin_client.post("/api/v1/rootfolder", json={"path": str(tmp_path / "media" / name)}).status_code == 201
    yield admin_client
    collections.reset()


def add(api: TestClient, tmdb_id: int) -> dict[str, Any]:
    r = api.post("/api/v1/movie", json={"tmdb_id": tmdb_id, "quality_profile_id": profile_id("Any"), "root_folder_path": str(api_root(api, "movies"))})
    assert r.status_code == 201, r.text
    return r.json()


def api_root(api: TestClient, name: str) -> Path:
    return next(Path(r["path"]) for r in api.get("/api/v1/rootfolder").json() if Path(r["path"]).name == name)


def movies(api: TestClient) -> dict[int, dict[str, Any]]:
    return {m["id"]: m for m in api.get("/api/v1/movie").json()}


def test_edit_many_movies(api: TestClient) -> None:
    heat, jaws, jaws_2 = add(api, 949), add(api, 578), add(api, 579)
    settle(api)
    four_k = api.post("/api/v1/tags", json={"label": "4k"}).json()["id"]
    kids = api.post("/api/v1/tags", json={"label": "kids"}).json()["id"]
    hd = profile_id("HD-1080p")
    body = {"movie_ids": [jaws["id"], jaws_2["id"]], "monitored": False, "quality_profile_id": hd, "minimum_availability": "announced", "tags": [four_k, kids]}
    assert api.put("/api/v1/movie/editor", json=body).json() == {"updated": 2, "moving": 0}
    by_id = movies(api)
    for m in (jaws, jaws_2):
        changed = by_id[m["id"]]
        assert (changed["monitored"], changed["quality_profile_id"], changed["minimum_availability"], changed["tags"]) == (False, hd, "announced", sorted([four_k, kids]))
    assert (by_id[heat["id"]]["monitored"], by_id[heat["id"]]["quality_profile_id"], by_id[heat["id"]]["tags"]) == (True, profile_id("Any"), [])

    # ApplyTags: remove, then replace; fields left out stay as they are
    api.put("/api/v1/movie/editor", json={"movie_ids": [jaws["id"], jaws_2["id"]], "tags": [kids], "apply_tags": "remove"})
    assert [movies(api)[m["id"]]["tags"] for m in (jaws, jaws_2)] == [[four_k], [four_k]]
    api.put("/api/v1/movie/editor", json={"movie_ids": [jaws["id"]], "tags": [kids], "apply_tags": "replace"})
    by_id = movies(api)
    assert (by_id[jaws["id"]]["tags"], by_id[jaws_2["id"]]["tags"], by_id[jaws["id"]]["monitored"]) == ([kids], [four_k], False)

    # validation: a TV profile, an unknown root folder
    tv_profile = next(p["id"] for p in api.get("/api/v1/qualityprofile", params={"media_type": "tv"}).json())
    r = api.put("/api/v1/movie/editor", json={"movie_ids": [heat["id"]], "quality_profile_id": tv_profile})
    assert r.status_code == 422 and r.json()["detail"][0]["field"] == "quality_profile_id"
    r = api.put("/api/v1/movie/editor", json={"movie_ids": [heat["id"]], "root_folder_path": "/nowhere"})
    assert r.status_code == 422 and r.json()["detail"][0]["field"] == "root_folder_path"
    assert api.put("/api/v1/movie/editor", json={"movie_ids": []}).status_code == 422


def test_move_to_another_root_folder(api: TestClient) -> None:
    jaws, jaws_2 = add(api, 578), add(api, 579)
    settle(api)
    old_root, new_root = api_root(api, "movies"), api_root(api, "movies2")
    # The folders are named by hand; without moving the files each keeps its folder name under the new root.
    write_video(old_root / "jaws by hand" / "Jaws.1975.1080p.BluRay.x264-GRP.mkv")
    api.put(f"/api/v1/movie/{jaws['id']}", json={"path": str(old_root / "jaws by hand")})
    r = api.put("/api/v1/movie/editor", json={"movie_ids": [jaws["id"], jaws_2["id"]], "root_folder_path": str(new_root)})
    assert r.json() == {"updated": 2, "moving": 0}
    by_id = movies(api)
    assert Path(by_id[jaws["id"]]["path"]) == new_root / "jaws by hand"
    assert Path(by_id[jaws_2["id"]]["path"]) == new_root / Path(jaws_2["path"]).name
    assert (old_root / "jaws by hand").exists()  # nothing moved

    # Moving the files back builds the folder name from the naming settings and moves the folder.
    (new_root / "jaws by hand").parent.mkdir(parents=True, exist_ok=True)
    (old_root / "jaws by hand").rename(new_root / "jaws by hand")
    r = api.put("/api/v1/movie/editor", json={"movie_ids": [jaws["id"]], "root_folder_path": str(old_root), "move_files": True})
    assert r.json() == {"updated": 1, "moving": 1}
    settle(api)
    moved = Path(movies(api)[jaws["id"]]["path"])
    assert moved == old_root / "Jaws (1975)"
    assert (moved / "Jaws.1975.1080p.BluRay.x264-GRP.mkv").exists() and not (new_root / "jaws by hand").exists()

    # A movie that stays put already has the path another one would get.
    api.put(f"/api/v1/movie/{jaws_2['id']}", json={"path": str(old_root / "Jaws 2 (1978)")})
    api.put(f"/api/v1/movie/{jaws['id']}", json={"path": str(new_root / "Jaws 2 (1978)")})
    r = api.put("/api/v1/movie/editor", json={"movie_ids": [jaws["id"]], "root_folder_path": str(old_root)})
    assert r.status_code == 422 and "already configured" in r.json()["detail"][0]["message"]


def test_delete_many_movies(api: TestClient, tmp_path: Path) -> None:
    heat, jaws, jaws_2 = add(api, 949), add(api, 578), add(api, 579)
    settle(api)
    write_video(Path(jaws["path"]) / "Jaws.1975.1080p.BluRay.x264-GRP.mkv")
    r = api.request("DELETE", "/api/v1/movie/editor", json={"movie_ids": [jaws["id"], jaws_2["id"]], "delete_files": True})
    assert r.json() == {"deleted": 2}
    assert list(movies(api)) == [heat["id"]]
    assert not Path(jaws["path"]).exists()
    [recycled] = api.get("/api/v1/recyclebin").json()["items"]
    assert recycled["title"] == "Jaws (1975)" and recycled["is_folder"]
