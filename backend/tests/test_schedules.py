"""Settings > Schedules: every automatic job's interval in one place, applied at once, with Off where it's safe."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr import settings
from mastarr.db import session_scope
from mastarr.downloadclients import monitor
from mastarr.downloadclients.service import QueueSnapshot
from mastarr.settings.sections import IndexerOptions, ScheduleSettings


def task(client: TestClient, name: str) -> dict:
    return next(t for t in client.get("/api/v1/system/tasks").json() if t["name"] == name)


def test_every_schedule_is_listed_with_its_choices(admin_client: TestClient) -> None:
    items = {i["key"]: i for i in admin_client.get("/api/v1/schedules").json()}
    assert set(items) == {
        "rss_sync", "watchlist_sync", "friend_watchlists", "queue_active", "queue_idle", "nas_check", "plex_recent_scan", "plex_full_scan",
        "refresh_library", "health_checks", "indexer_definitions", "imdb_ratings", "backups", "research_missing", "plex_activity", "plex_history", "recycle_cleanup", "upgrade_search", "refresh_collections", "media_info", "refresh_people", "subtitles",
        "import_lists", "update_check", "weekly_summary", "posters", "jellyfin_recent_scan", "jellyfin_full_scan", "discover",
    }  # fmt: skip
    assert items["watchlist_sync"]["seconds"] == 300 and 0 in items["watchlist_sync"]["choices"]
    assert items["queue_active"]["seconds"] == 10 and items["queue_idle"]["seconds"] == 120
    assert 0 not in items["backups"]["choices"]  # backups can't be switched off
    assert items["upgrade_search"]["seconds"] == 0  # off until you turn it on: it can mean many indexer searches
    assert items["refresh_collections"]["seconds"] == 86400  # daily, as Radarr's RefreshCollectionsCommand
    assert items["media_info"]["seconds"] == 900
    assert items["posters"]["seconds"] == 0  # off until you turn it on: a first run goes through the whole library
    assert items["discover"]["seconds"] == 1800
    assert {i["group"] for i in items.values()} == {"Finding Downloads", "Downloads", "Media Servers and Library", "Maintenance"}
    # what Run now runs: the scheduler tasks each one drives (none for the download check, read by a loop)
    assert items["watchlist_sync"]["tasks"] == ["plex_watchlist_sync", "plex_watchlist_rss_sync"] and items["queue_active"]["tasks"] == []
    tasks = {t["name"] for t in admin_client.get("/api/v1/system/tasks").json()}
    off_in_tests = {"refresh_imdb_ratings", "update_indexer_definitions"}  # MASTARR_IMDB_REFRESH, MASTARR_INDEXER_DEFINITIONS
    assert {name for i in items.values() for name in i["tasks"]} - off_in_tests <= tasks


def test_a_change_reschedules_the_job_at_once(admin_client: TestClient) -> None:
    assert task(admin_client, "plex_watchlist_sync")["interval_seconds"] == 300
    r = admin_client.put("/api/v1/schedules", json={"watchlist_sync": 1800, "rss_sync": 3600})
    assert r.status_code == 200, r.text
    assert task(admin_client, "plex_watchlist_sync")["interval_seconds"] == 1800
    assert task(admin_client, "plex_watchlist_rss_sync")["interval_seconds"] == 1800
    assert task(admin_client, "rss_sync")["interval_seconds"] == 3600
    with session_scope() as db:
        assert settings.get(db, IndexerOptions).rss_sync_interval == 60  # still stored where Settings > Indexers shows it


def test_off_stops_a_job_but_it_can_still_be_run(admin_client: TestClient) -> None:
    assert admin_client.put("/api/v1/schedules", json={"watchlist_sync": 0}).status_code == 200
    off = task(admin_client, "plex_watchlist_sync")
    assert off["interval_seconds"] is None and off["next_run"] is None
    assert admin_client.post("/api/v1/system/tasks/plex_watchlist_sync/run").status_code in (200, 202)
    assert admin_client.put("/api/v1/schedules", json={"watchlist_sync": 600}).status_code == 200
    assert task(admin_client, "plex_watchlist_sync")["next_run"] is not None


def test_only_the_offered_intervals_are_accepted(admin_client: TestClient) -> None:
    for body in ({"watchlist_sync": 7}, {"backups": 0}, {"no_such_job": 60}):
        assert admin_client.put("/api/v1/schedules", json=body).status_code == 422
    with session_scope() as db:
        assert settings.get(db, ScheduleSettings).watchlist_sync == 300


def test_a_job_switched_off_stays_off_after_a_restart(config_dir: Path) -> None:
    from mastarr.main import create_app

    with TestClient(create_app()):
        with session_scope() as db:
            settings.save(db, ScheduleSettings(plex_full_scan=0))
    with TestClient(create_app()) as client:
        client.post("/api/v1/auth/setup", json={"username": "admin", "password": "correct-horse"})
        assert task(client, "plex_full_scan")["next_run"] is None


def test_the_download_check_slows_down_when_nothing_is_downloading(admin_client: TestClient) -> None:
    def snapshot(*statuses: str) -> QueueSnapshot:
        return QueueSnapshot(configured=True, items=[{"status": s} for s in statuses])

    assert monitor.is_active(snapshot("completed", "downloading"))
    assert not monitor.is_active(snapshot("completed", "paused"))
    with session_scope() as db:
        assert (monitor.poll_interval(db, active=True), monitor.poll_interval(db, active=False)) == (10, 120)
