"""Wanted > Cutoff Unmet's Not upgrading for episodes (`mastarr.upgrades`): Cutoff Unmet searches started by hand
count, and the lower profile is offered for the series."""

from __future__ import annotations

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import QualityProfileRow

from .conftest import Feed, profile_id, settle
from .test_finished import import_breaking_bad


def test_episodes_searched_three_times_without_an_upgrade(api: TestClient, feed: Feed) -> None:
    with session_scope() as db:
        db.get(QualityProfileRow, profile_id("HD-720p")).upgrade_allowed = True  # cutoff HDTV-720p
    series = import_breaking_bad(api, "480p.HDTV")  # SDTV
    episode = next(e for e in api.get(f"/api/v1/series/{series['id']}").json()["episodes"] if (e["season_number"], e["episode_number"]) == (1, 2))
    feed.releases = []

    for _ in range(2):
        api.post("/api/v1/command", json={"name": "episode_search", "series_id": series["id"], "episode_ids": [episode["id"]], "quality_upgrades_only": True})
        settle(api)
    api.post("/api/v1/command", json={"name": "episode_search", "series_id": series["id"], "episode_ids": [episode["id"]]})  # doesn't count
    settle(api)
    record = api.get("/api/v1/wanted/tv/cutoff").json()["records"][0]
    assert (record["upgrade_searches"], record["not_upgrading"]) == (2, False)
    api.post("/api/v1/command", json={"name": "cutoff_unmet_episode_search"})
    settle(api)
    page = api.get("/api/v1/wanted/tv/cutoff", params={"stuck": True}).json()
    assert (page["total"], page["stuck_total"], page["records"][0]["upgrade_searches"], page["records"][0]["not_upgrading"]) == (1, 1, 3, True)

    lower = api.post("/api/v1/wanted/cutoff/lower-profiles", json={"media_type": "tv"}).json()
    names = {p["id"]: p["name"] for p in lower["profiles"]}
    [title] = lower["titles"]
    assert (title["id"], title["title"], title["episodes"], title["quality"]) == (series["id"], "Breaking Bad", 1, "SDTV")
    assert [names[p] for p in title["choices"]] == [names[p] for p in title["fits"]] == ["Any", "SD"]
    assert names[title["suggested_id"]] == "Any"
    assert api.put("/api/v1/series/editor", json={"series_ids": [series["id"]], "quality_profile_id": title["suggested_id"]}).status_code == 200
    assert api.get("/api/v1/wanted/tv/cutoff").json()["total"] == 0
