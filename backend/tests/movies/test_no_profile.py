"""Titles without a quality profile (Mastarr: Library Import can leave the profile unset): managed by hand, so nothing
automatic grabs for them, while a search you start, Interactive Search and imports still work."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import profile_id
from .test_api import BLURAY, api, fakes, root_of, settle  # noqa: F401 (fixtures)


def test_a_movie_without_a_profile_is_managed_by_hand(api: TestClient, fakes: FakeQBittorrent) -> None:  # noqa: F811
    r = api.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": None, "root_folder_path": str(root_of(api)), "search_for_movie": True})
    assert r.status_code == 201, r.text
    heat = r.json()
    assert (heat["quality_profile_id"], heat["quality_profile_name"]) == (None, None)
    settle(api)

    # RSS sync, the missing search and the scheduled searches leave it alone
    for name in ("rss_sync", "missing_movies_search", "research_missing"):
        assert api.post("/api/v1/command", json={"name": name}).status_code == 201
        settle(api)
    assert fakes.adds == []
    assert api.get("/api/v1/wanted/cutoff").json()["total"] == 0

    # Interactive Search judges it against every quality
    releases = {r["title"]: r for r in api.get("/api/v1/release", params={"movie_id": heat["id"]}).json()["releases"]}
    assert releases[BLURAY]["rejections"] == []

    # a search you start grabs
    api.post("/api/v1/command", json={"name": "movies_search", "movie_ids": [heat["id"]]})
    settle(api)
    assert len(fakes.adds) == 1

    # a profile can be given and taken away again
    assert api.put(f"/api/v1/movie/{heat['id']}", json={"quality_profile_id": profile_id("Any")}).json()["quality_profile_name"] == "Any"
    assert api.put(f"/api/v1/movie/{heat['id']}", json={"quality_profile_id": None}).json()["quality_profile_id"] is None
    assert api.put("/api/v1/movie/editor", json={"movie_ids": [heat["id"]], "quality_profile_id": profile_id("Any")}).status_code == 200
    assert api.put("/api/v1/movie/editor", json={"movie_ids": [heat["id"]], "no_quality_profile": True}).status_code == 200
    assert api.get(f"/api/v1/movie/{heat['id']}").json()["quality_profile_id"] is None
