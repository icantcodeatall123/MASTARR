"""A movie moved to a higher quality profile is searched right away (upgrades.after_profile_change, after Mediarium)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.commands import commands

from .conftest import profile_id, write_video
from .test_api import HDTV, api, fakes, root_of, settle  # noqa: F401


def test_search_when_the_profile_is_raised(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    root = root_of(api)
    write_video(root / "Heat (1995)" / f"{HDTV}.mkv")
    [unmapped] = api.get("/api/v1/rootfolder").json()[0]["unmapped_folders"]
    body = [{"tmdb_id": 949, "quality_profile_id": profile_id("HD-720p"), "root_folder_path": str(root), "path": unmapped["path"]}]
    [movie] = api.post("/api/v1/movie/import", json=body).json()["added"]
    settle(api)

    pushed: list[tuple[str, dict[str, Any]]] = []
    real_push = commands.push
    monkeypatch.setattr(commands, "push", lambda name, body=None, **kw: pushed.append((name, body or {})) or real_push(name, body, **kw))

    # HDTV-720p meets HD-720p's cutoff; HD-1080p wants better: searched now
    assert api.put(f"/api/v1/movie/{movie['id']}", json={"quality_profile_id": profile_id("HD-1080p")}).status_code == 200
    assert ("movies_search", {"movie_ids": [movie["id"]], "user_invoked": False}) in pushed

    # back down to HD-720p, the file is good enough: nothing to search
    pushed.clear()
    api.put("/api/v1/movie/editor", json={"movie_ids": [movie["id"]], "quality_profile_id": profile_id("HD-720p")})
    assert [n for n, _ in pushed if n == "movies_search"] == []

    # the list's select mode raises it too
    api.put("/api/v1/movie/editor", json={"movie_ids": [movie["id"]], "quality_profile_id": profile_id("HD-1080p")})
    assert ("movies_search", {"movie_ids": [movie["id"]], "user_invoked": False}) in pushed
    settle(api)
