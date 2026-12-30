"""A disk scan sends one series.updated for the series, not one per file (an import of a long-running show used to send
hundreds, and every open window refetched its lists for each)."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.realtime import broker

from .conftest import profile_id, settle, tv_root, write_video


def test_library_import_sends_one_update_per_scan(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tv_root(api)
    for n in range(1, 6):
        write_video(root / "Breaking Bad" / "Season 1" / f"Breaking.Bad.S01E0{n}.720p.HDTV.x264-LOL.mkv")
    events: list[tuple[str, Any]] = []
    publish = broker.publish
    monkeypatch.setattr(broker, "publish", lambda event, data=None, audience="admin": (events.append((event, data)), publish(event, data, audience))[1])
    [unmapped] = api.get("/api/v1/rootfolder", params={"media_type": "tv"}).json()[0]["unmapped_folders"]
    body = [{"tmdb_id": 1396, "quality_profile_id": profile_id("HD-720p"), "root_folder_path": str(root), "path": unmapped["path"], "monitor": "all"}]
    result = api.post("/api/v1/series/import", json=body).json()
    settle(api)
    series = api.get(f"/api/v1/series/{result['added'][0]['id']}").json()
    assert sum(1 for e in series["episodes"] if e["has_file"]) == 5
    updates = [e for e in events if e[0] == "series.updated"]
    # adding it, the scan of its five files, the refresh command
    assert len(updates) == 3
