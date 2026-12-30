"""TV end to end through the API: add a series (TMDB seasons and episodes, monitor options), search a season, grab
the season pack, import its episodes as hardlinks, failed downloads, library import, rename, wanted, manual import."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import Feed, info_hash, profile_id, settle, torrent, tv_root, write_video

PACK = "Breaking.Bad.S01.720p.HDTV.x264-GRP"
SINGLE = "Breaking.Bad.S01E03.720p.HDTV.x264-LOL"  # same quality: the season pack ranks first


def add_series(api: TestClient, **extra: Any) -> dict[str, Any]:
    body = {"tmdb_id": 1396, "quality_profile_id": profile_id("Any"), "root_folder_path": str(tv_root(api)), **extra}
    r = api.post("/api/v1/series", json=body)
    assert r.status_code == 201, r.text
    settle(api)
    return api.get(f"/api/v1/series/{r.json()['id']}").json()


def episodes_by_number(series: dict[str, Any]) -> dict[tuple[int, int], dict[str, Any]]:
    return {(e["season_number"], e["episode_number"]): e for e in series["episodes"]}


def test_add_series_loads_episodes_with_monitoring(api: TestClient) -> None:
    series = add_series(api, monitor="firstSeason")
    assert (series["title"], series["year"], series["tvdb_id"]) == ("Breaking Bad", 2008, 81189)
    assert series["path"] == str(tv_root(api) / "Breaking Bad")
    episodes = episodes_by_number(series)
    assert len(episodes) == 9 + 7 + 13
    assert episodes[(1, 1)]["title"] == "Pilot" and episodes[(1, 1)]["air_date"] == "2008-01-20"
    # firstSeason: season 1 monitored, the rest (and specials) not
    assert all(e["monitored"] for k, e in episodes.items() if k[0] == 1)
    assert not any(e["monitored"] for k, e in episodes.items() if k[0] != 1)
    assert [(s["season_number"], s["monitored"]) for s in series["seasons"]] == [(0, False), (1, True), (2, False)]
    assert series["statistics"]["episode_count"] == 7 and series["statistics"]["episode_file_count"] == 0

    # Toggling a season monitors its episodes (SeriesService.UpdateSeries with season changes)
    updated = api.put(f"/api/v1/series/{series['id']}", json={"seasons": [{"season_number": 2, "monitored": True}]}).json()
    assert all(e["monitored"] for e in updated["episodes"] if e["season_number"] == 2)
    pilot = episodes[(1, 1)]["id"]
    assert api.put("/api/v1/episode/monitor", json={"episode_ids": [pilot], "monitored": False}).json()["episode_ids"] == [pilot]
    assert not episodes_by_number(api.get(f"/api/v1/series/{series['id']}").json())[(1, 1)]["monitored"]


def test_season_search_grabs_pack_and_imports_episodes(api: TestClient, qbit: FakeQBittorrent, feed: Feed, tmp_path: Path) -> None:
    feed.releases = [(PACK, 7 * 400 * 1024**2), (SINGLE, 1500 * 1024**2)]
    series = add_series(api, monitor="firstSeason", search_for_missing_episodes=True)
    # The missing-episode search searched season 1 as a season and grabbed the pack over the single episode.
    assert any(q.get("season") == "1" and "ep" not in q for q in feed.queries)
    assert [a["files"]["torrents"] for a in qbit.adds] == [torrent(PACK)]
    assert qbit.adds[0]["form"]["category"] == "mastarr-tv"
    history = api.get("/api/v1/history", params={"event_type": "grabbed"}).json()["records"]
    assert len(history) == 7 and {h["source_title"] for h in history} == {PACK}

    queue = api.post("/api/v1/queue/refresh").json()
    [item] = queue["items"]
    assert item["tracked"]["series_id"] == series["id"] and len(item["tracked"]["episodes"]) == 7

    # qBittorrent finishes: a season folder with seven episodes
    downloads = tmp_path / "downloads"
    for n in range(1, 8):
        write_video(downloads / PACK / f"Breaking.Bad.S01E{n:02d}.720p.HDTV.x264-GRP.mkv")
    qbit.torrents[info_hash(PACK).lower()].update(progress=1.0, state="uploading", save_path=str(downloads), content_path=str(downloads / PACK))
    api.post("/api/v1/queue/refresh")
    settle(api)

    series = api.get(f"/api/v1/series/{series['id']}").json()
    episodes = episodes_by_number(series)
    assert all(episodes[(1, n)]["has_file"] for n in range(1, 8))
    target = tv_root(api) / "Breaking Bad" / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv"
    assert target.exists() and os.path.samefile(target, downloads / PACK / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")
    assert episodes[(1, 1)]["episode_file"]["quality"]["quality"]["name"] == "HDTV-720p"
    assert series["statistics"]["episode_file_count"] == 7
    imported = api.get("/api/v1/history", params={"event_type": "imported"}).json()["records"]
    assert len(imported) == 7
    assert api.post("/api/v1/queue/refresh").json()["items"][0]["tracked"]["state"] == "imported"
    assert api.get("/api/v1/wanted/tv/missing").json()["total"] == 0


def _searches(feed: Feed) -> list[str]:
    """The TV searches in order: "S01" for a season, "S01E03" for an episode."""
    out = []
    for q in feed.queries:
        if q.get("t") == "tvsearch" and q.get("season"):
            out.append(f"S{int(q['season']):02d}" + (f"E{int(q['ep']):02d}" if q.get("ep") else ""))
    return list(dict.fromkeys(out))  # one search can be several requests (by id, by title)


def _single(n: int, quality: str = "720p.HDTV.x264-LOL") -> str:
    return f"Breaking.Bad.S01E{n:02d}.{quality}"


def test_season_pack_wins_over_a_better_single_episode(api: TestClient, qbit: FakeQBittorrent, feed: Feed) -> None:
    """Season packs first: the 720p pack is grabbed although a 1080p copy of one episode ranks higher by quality, and
    nothing is searched episode by episode because the pack covers the season."""
    feed.releases = [(_single(3, "1080p.WEB-DL.DD5.1.H.264-NTb"), 1500 * 1024**2), (PACK, 7 * 400 * 1024**2)]
    add_series(api, monitor="firstSeason", search_for_missing_episodes=True)
    assert _searches(feed) == ["S01"]
    assert [a["files"]["torrents"] for a in qbit.adds] == [torrent(PACK)]


def test_finished_season_without_a_pack_is_searched_episode_by_episode(api: TestClient, qbit: FakeQBittorrent, feed: Feed) -> None:
    """S01 first; the season search finds no pack and episode 3 only, so the other episodes are searched one by one."""
    feed.releases = [(_single(n), 1500 * 1024**2) for n in range(1, 8)]
    feed.answers = lambda query, title: f"S01E{int(query.get('ep') or 3):02d}" in title  # TorrentLeech-like: "S01" finds little
    add_series(api, monitor="firstSeason", search_for_missing_episodes=True)
    assert _searches(feed) == ["S01", "S01E01", "S01E02", "S01E04", "S01E05", "S01E06", "S01E07"]
    assert sorted(a["files"]["torrents"] for a in qbit.adds) == sorted(torrent(_single(n)) for n in range(1, 8))


def test_season_still_airing_is_searched_episode_by_episode(api: TestClient, qbit: FakeQBittorrent, feed: Feed) -> None:
    """A season whose last episodes haven't aired has no pack yet: only the aired episodes are searched, one by one."""
    from datetime import UTC, datetime, timedelta

    from mastarr.db import session_scope
    from mastarr.models import EpisodeRow

    series = add_series(api, monitor="firstSeason")
    later = datetime.now(UTC) + timedelta(days=7)
    with session_scope() as db:
        rows = db.query(EpisodeRow).filter_by(series_id=series["id"], season_number=1).order_by(EpisodeRow.episode_number).all()
        rows[-1].air_date_utc, rows[-1].air_date = later, later.date()  # episode 7 airs next week
    feed.releases = [(_single(n), 1500 * 1024**2) for n in range(1, 8)]
    feed.answers = lambda query, title: bool(query.get("ep")) and f"S01E{int(query['ep']):02d}" in title
    assert api.post("/api/v1/command", json={"name": "missing_episode_search", "series_id": series["id"]}).status_code == 201
    settle(api)
    assert _searches(feed) == [f"S01E{n:02d}" for n in range(1, 7)]
    assert sorted(a["files"]["torrents"] for a in qbit.adds) == sorted(torrent(_single(n)) for n in range(1, 7))


def test_failed_pack_is_blocklisted_and_episodes_searched_again(api: TestClient, qbit: FakeQBittorrent, feed: Feed) -> None:
    feed.releases = [(PACK, 7 * 400 * 1024**2)]
    series = add_series(api, monitor="firstSeason", search_for_missing_episodes=True)
    api.post("/api/v1/queue/refresh")
    feed.releases = [(PACK, 7 * 400 * 1024**2), (SINGLE, 1500 * 1024**2)]
    assert api.delete(f"/api/v1/queue/{info_hash(PACK)}", params={"blocklist": True}).status_code == 200
    settle(api)
    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert (blocked["source_title"], blocked["media_type"]) == (PACK, "tv")
    # The pack is blocklisted, so the new search grabbed the single episode release.
    assert [a["files"]["torrents"] for a in qbit.adds] == [torrent(PACK), torrent(SINGLE)]
    failed = api.get("/api/v1/history", params={"event_type": "failed"}).json()["records"]
    assert len(failed) == 7
    episode_three = episodes_by_number(api.get(f"/api/v1/series/{series['id']}").json())[(1, 3)]
    releases = api.get("/api/v1/release/episode", params={"series_id": series["id"], "episode_id": episode_three["id"]}).json()["releases"]
    by_title = {r["title"]: r for r in releases}
    assert any("blocklisted" in m.lower() for m in by_title[PACK]["rejections"])


def test_library_import_rename_and_wanted(api: TestClient) -> None:
    root = tv_root(api)
    write_video(root / "Breaking Bad" / "Season 1" / "Breaking.Bad.S01E02.720p.HDTV.x264-LOL.mkv")
    write_video(root / "Breaking Bad" / "Season 1" / "Breaking.Bad.S01E04E05.720p.HDTV.x264-LOL.mkv")
    [unmapped] = api.get("/api/v1/rootfolder", params={"media_type": "tv"}).json()[0]["unmapped_folders"]
    body = [{"tmdb_id": 1396, "quality_profile_id": profile_id("HD-720p"), "root_folder_path": str(root), "path": unmapped["path"], "monitor": "existing"}]
    result = api.post("/api/v1/series/import", json=body).json()
    assert result["errors"] == []
    settle(api)
    series = api.get(f"/api/v1/series/{result['added'][0]['id']}").json()
    episodes = episodes_by_number(series)
    assert episodes[(1, 2)]["has_file"] and episodes[(1, 4)]["has_file"] and episodes[(1, 5)]["has_file"]
    assert episodes[(1, 4)]["episode_file_id"] == episodes[(1, 5)]["episode_file_id"]  # one multi-episode file
    # monitor "existing": only the episodes with files are monitored
    assert {k for k, e in episodes.items() if e["monitored"]} == {(1, 2), (1, 4), (1, 5)}

    assert api.get(f"/api/v1/series/{series['id']}/rename").json() == []
    assert api.put("/api/v1/settings/tv_naming", json={"rename_episodes": True}).status_code == 200
    previews = {p["existing_path"].replace("\\", "/"): p["new_path"].replace("\\", "/") for p in api.get(f"/api/v1/series/{series['id']}/rename").json()}
    assert previews == {
        "Season 1/Breaking.Bad.S01E02.720p.HDTV.x264-LOL.mkv": "Season 1/Breaking Bad - S01E02 - Episode 2 HDTV-720p.mkv",
        "Season 1/Breaking.Bad.S01E04E05.720p.HDTV.x264-LOL.mkv": "Season 1/Breaking Bad - S01E04-E05 - Episode 4 + Episode 5 HDTV-720p.mkv",
    }
    assert api.post("/api/v1/command", json={"name": "rename_series", "series_ids": [series["id"]]}).status_code == 201
    settle(api)
    assert (root / "Breaking Bad" / "Season 1" / "Breaking Bad - S01E04-E05 - Episode 4 + Episode 5 HDTV-720p.mkv").exists()

    # Wanted: nothing missing among monitored episodes; HDTV-720p is at the HD-720p cutoff
    assert api.get("/api/v1/wanted/tv/missing").json()["total"] == 0
    assert api.get("/api/v1/wanted/tv/missing", params={"monitored": False}).json()["total"] == 7 + 13 - 3  # specials aren't listed
    assert api.get("/api/v1/wanted/tv/cutoff").json()["total"] == 0


def test_manual_import_episodes(api: TestClient, tmp_path: Path) -> None:
    series = add_series(api, monitor="none")
    video = write_video(tmp_path / "elsewhere" / "Breaking.Bad.S02E01.1080p.BluRay.x264-DEMAND.mkv")
    [item] = api.get("/api/v1/manualimport", params={"folder": str(video.parent), "media_type": "tv"}).json()
    assert item["series"]["id"] == series["id"]
    assert [(e["season_number"], e["episode_number"]) for e in item["episodes"]] == [(2, 1)]
    assert item["quality"]["quality"]["name"] == "Bluray-1080p"
    body = {"files": [{"path": item["path"], "series_id": series["id"], "episode_ids": [e["id"] for e in item["episodes"]], "quality": item["quality"], "languages": [1]}], "import_mode": "copy"}
    [result] = api.post("/api/v1/manualimport", json=body).json()
    assert result["imported"], result
    assert (tv_root(api) / "Breaking Bad" / "Season 2" / "Breaking.Bad.S02E01.1080p.BluRay.x264-DEMAND.mkv").exists()


def test_deleting_a_series_profile_switches_series_and_requests(api: TestClient) -> None:
    from mastarr.db import session_scope
    from mastarr.models import MediaRequestRow, User
    from mastarr.models.media import MediaRow

    series = add_series(api, monitor="none")
    old, new = series["quality_profile_id"], profile_id("HD-720p")
    with session_scope() as db:
        media = MediaRow(media_type="tv", tmdb_id=1234)
        db.add(media)
        db.flush()
        db.add(MediaRequestRow(media_id=media.id, media_type="tv", requested_by_id=db.query(User).first().id, profile_id=old))
    assert api.get(f"/api/v1/qualityprofile/{old}/usage").json() == {"movies": 0, "series": 1, "requests": 1, "request_default": False, "collections": 0}
    assert api.delete(f"/api/v1/qualityprofile/{old}").status_code == 400
    assert api.delete(f"/api/v1/qualityprofile/{old}", params={"replacement_id": new}).status_code == 204
    assert api.get(f"/api/v1/series/{series['id']}").json()["quality_profile_id"] == new
    with session_scope() as db:
        assert db.query(MediaRequestRow).one().profile_id == new


def test_scheduled_search_covers_recently_aired_missing_episodes(api: TestClient) -> None:
    """Settings > Schedules > "Search again for released titles": aired past the episode delay, within the window."""
    from datetime import UTC, datetime, timedelta

    from mastarr.db import session_scope
    from mastarr.models import EpisodeRow
    from mastarr.tv import search as tv_search

    series = add_series(api, monitor="all")
    now = datetime.now(UTC)
    with session_scope() as db:
        rows = db.query(EpisodeRow).filter_by(series_id=series["id"], season_number=1).order_by(EpisodeRow.episode_number).all()
        rows[0].air_date_utc, rows[0].air_date = now - timedelta(hours=2), (now - timedelta(hours=2)).date()  # within the delay
        rows[1].air_date_utc, rows[1].air_date = now - timedelta(days=3), (now - timedelta(days=3)).date()  # wanted
        recent = rows[1].id
        held = rows[0].id
    with session_scope() as db:
        picked = tv_search.recently_aired_missing(db, delay_hours=6, window_days=30)
    assert picked == {series["id"]: [recent]}
    with session_scope() as db:
        everything = tv_search.recently_aired_missing(db, delay_hours=6, window_days=0)[series["id"]]
    assert recent in everything and held not in everything and len(everything) > 1  # 2008's episodes too


def test_missing_not_queued_counts_episodes_without_a_download(api: TestClient) -> None:
    """Mastarr: Missing's Not queued (nothing queued here, so every missing episode)."""
    add_series(api)
    everything = api.get("/api/v1/wanted/tv/missing").json()
    assert everything["total"] > 0 and everything["not_queued_total"] == everything["total"]
    waiting = api.get("/api/v1/wanted/tv/missing", params={"not_queued": True}).json()
    assert waiting["total"] == everything["total"]
    assert "not_queued_total" not in api.get("/api/v1/wanted/tv/cutoff").json()
