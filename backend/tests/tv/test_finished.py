"""Media Management's "Unmonitor finished series" (tv.service.unmonitor_if_finished, after Mediarium)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from .conftest import Feed, profile_id, settle, tv_root, write_video


def import_breaking_bad(api: TestClient, quality: str = "720p.HDTV") -> dict:
    root = tv_root(api)
    write_video(root / "Breaking Bad" / "Season 1" / f"Breaking.Bad.S01E02.{quality}.x264-LOL.mkv")
    [unmapped] = api.get("/api/v1/rootfolder", params={"media_type": "tv"}).json()[0]["unmapped_folders"]
    body = [{"tmdb_id": 1396, "quality_profile_id": profile_id("HD-720p"), "root_folder_path": str(root), "path": unmapped["path"], "monitor": "existing"}]
    [series] = api.post("/api/v1/series/import", json=body).json()["added"]
    settle(api)
    return api.get(f"/api/v1/series/{series['id']}").json()


def test_an_ended_series_with_everything_on_disk_is_unmonitored(api: TestClient) -> None:
    # Breaking Bad has ended; "existing" monitors only the episode on disk, which meets HD-720p's cutoff
    assert import_breaking_bad(api)["monitored"] is False


def test_below_the_cutoff_it_stays_monitored(api: TestClient) -> None:
    assert import_breaking_bad(api, "480p.HDTV")["monitored"] is True  # SDTV: an upgrade is still wanted


def test_episode_whose_better_releases_are_all_too_big_counts_as_at_its_cutoff(api: TestClient, feed: Feed) -> None:
    """The size cap for episodes (`upgrades.note_search`): a search finds only a 720p over the profile's per-episode
    limit, so the SDTV episode is the best it can get, leaves Wanted > Cutoff Unmet and the ended series is done."""
    from mastarr.db import session_scope
    from mastarr.models import QualityProfileRow

    with session_scope() as db:
        row = db.get(QualityProfileRow, profile_id("HD-720p"))
        row.upgrade_allowed, row.max_file_size = True, 1  # GiB per episode
    series = import_breaking_bad(api, "480p.HDTV")
    assert series["monitored"] is True and api.get("/api/v1/wanted/tv/cutoff").json()["total"] == 1
    feed.releases = [("Breaking.Bad.S01E02.720p.HDTV.x264-GRP", 3 * 1024**3)]
    episode = next(e for e in api.get(f"/api/v1/series/{series['id']}").json()["episodes"] if e["episode_number"] == 2)
    api.post("/api/v1/command", json={"name": "episode_search", "series_id": series["id"], "episode_ids": [episode["id"]]})
    settle(api)
    assert api.get("/api/v1/wanted/tv/cutoff").json()["total"] == 0
    assert api.get(f"/api/v1/series/{series['id']}").json()["statistics"]["cutoff_unmet_count"] == 0


def test_off_in_media_management(api: TestClient) -> None:
    assert api.put("/api/v1/settings/media_management", json={"unmonitor_finished_series": False}).status_code == 200
    assert import_breaking_bad(api)["monitored"] is True
