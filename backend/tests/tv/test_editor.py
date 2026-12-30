"""The series list's select mode (Sonarr's SeriesEditorController): the same changes to many series, another root
folder, searching several series at once, and deleting them."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import Feed, profile_id, settle, tv_root
from .test_api import add_series


def test_edit_search_and_delete_series(api: TestClient, feed: Feed, tmp_path: Path) -> None:
    series = add_series(api, monitor="firstSeason")
    tag = api.post("/api/v1/tags", json={"label": "anime"}).json()["id"]
    body = {"series_ids": [series["id"]], "monitored": False, "monitor_new_items": "none", "quality_profile_id": profile_id("HD-1080p"), "series_type": "anime", "season_folder": False, "tags": [tag]}
    assert api.put("/api/v1/series/editor", json=body).json() == {"updated": 1, "moving": 0}
    changed = api.get(f"/api/v1/series/{series['id']}").json()
    assert (changed["monitored"], changed["monitor_new_items"], changed["quality_profile_id"], changed["series_type"], changed["season_folder"], changed["tags"]) == (
        False,
        "none",
        profile_id("HD-1080p"),
        "anime",
        False,
        [tag],
    )
    api.put("/api/v1/series/editor", json={"series_ids": [series["id"]], "monitored": True, "series_type": "standard", "tags": [tag], "apply_tags": "remove"})

    # another root folder, keeping the series' folder name (nothing moves)
    second = tmp_path / "media" / "tv2"
    second.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(second), "media_type": "tv"}).status_code == 201
    r = api.put("/api/v1/series/editor", json={"series_ids": [series["id"]], "root_folder_path": str(second)})
    assert r.json() == {"updated": 1, "moving": 0}
    assert Path(api.get(f"/api/v1/series/{series['id']}").json()["path"]) == second / "Breaking Bad"
    r = api.put("/api/v1/series/editor", json={"series_ids": [series["id"]], "quality_profile_id": profile_id("Any") + 10_000})
    assert r.status_code == 422 and r.json()["detail"][0]["field"] == "quality_profile_id"

    # Search several series at once: the episode search command with series_ids
    feed.queries.clear()
    assert api.post("/api/v1/command", json={"name": "episode_search", "series_ids": [series["id"]]}).status_code == 201
    settle(api)
    assert any(q.get("t") == "tvsearch" for q in feed.queries)

    r = api.request("DELETE", "/api/v1/series/editor", json={"series_ids": [series["id"]]})
    assert r.json() == {"deleted": 1}
    assert api.get("/api/v1/series").json() == []
    assert tv_root(api).exists()
