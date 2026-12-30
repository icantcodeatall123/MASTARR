"""The TV page's Downgrade: a series' episode files go season by season, the series switches profile and each season is
searched for again."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import EpisodeFileRow, EpisodeRow, QualityProfileRow

from .conftest import settle, write_video
from .test_api import add_series

GB = 1_000_000_000
QUALITY = {"quality": {"id": 7, "name": "Bluray-1080p", "source": "bluray", "resolution": 1080}, "revision": {"version": 1, "real": 0, "is_repack": False}}


def give_season(series: dict, season: int, size_each: int) -> list[Path]:
    """Every episode of the season has a file of `size_each` bytes as far as the library knows."""
    videos = []
    with session_scope() as db:
        for episode in db.query(EpisodeRow).filter_by(series_id=series["id"], season_number=season).all():
            relative = f"Season {season:02d}/S{season:02d}E{episode.episode_number:02d}.mkv"
            videos.append(write_video(Path(series["path"]) / relative))
            row = EpisodeFileRow(series_id=series["id"], season_number=season, relative_path=relative, size=size_each, quality=QUALITY, languages=[1])
            db.add(row)
            db.flush()
            episode.episode_file_id = row.id
    return videos


def test_downgrade_a_series_replaces_each_season_with_files(api: TestClient) -> None:
    series = add_series(api)
    one, two = give_season(series, 1, 5 * GB), give_season(series, 2, 1 * GB)
    with session_scope() as db:
        smaller = db.query(QualityProfileRow).filter(QualityProfileRow.media_type == "tv", QualityProfileRow.name != "Any").first().id
    r = api.post("/api/v1/downgrade", json={"media_type": "tv", "ids": [series["id"]], "profile_id": smaller})
    assert r.status_code == 200, r.text
    assert r.json()["searching"] == 2 and r.json()["freed"] == 5 * GB * len(one) + 1 * GB * len(two)
    assert not any(v.exists() for v in [*one, *two])
    recent = settle(api)
    seasons = {c["body"].get("season_number") for c in recent if c["name"] == "episode_search" and c["body"].get("series_id") == series["id"]}
    assert {1, 2} <= seasons  # (the command list is shared: an earlier series search can be there too)
    assert api.get(f"/api/v1/series/{series['id']}").json()["quality_profile_id"] == smaller
    names = {(i["source"], i["title"]) for i in api.get("/api/v1/recyclebin").json()["items"]}
    assert names == {("Downgrade", "Breaking Bad · Season 1"), ("Downgrade", "Breaking Bad · Season 2")}


def test_downgrade_one_season_or_some_episodes_from_the_series_page(api: TestClient) -> None:
    series = add_series(api)
    one, two = give_season(series, 1, 5 * GB), give_season(series, 2, 1 * GB)
    with session_scope() as db:
        smaller = db.query(QualityProfileRow).filter(QualityProfileRow.media_type == "tv", QualityProfileRow.name != "Any").first().id
        first_two = [i for (i,) in db.query(EpisodeRow.id).filter_by(series_id=series["id"], season_number=2).order_by(EpisodeRow.episode_number).limit(2)]
    # a season: only its files go; the series takes the smaller profile
    r = api.post("/api/v1/downgrade", json={"media_type": "tv", "ids": [series["id"]], "profile_id": smaller, "season_number": 1})
    assert r.status_code == 200, r.text
    assert (r.json()["searching"], r.json()["freed"]) == (1, 5 * GB * len(one))
    assert not any(v.exists() for v in one) and all(v.exists() for v in two)
    assert api.get(f"/api/v1/series/{series['id']}").json()["quality_profile_id"] == smaller
    # some episodes: just their files, searched for by episode
    r = api.post("/api/v1/downgrade", json={"media_type": "tv", "ids": [series["id"]], "profile_id": smaller, "episode_ids": first_two})
    assert r.status_code == 200, r.text
    assert (r.json()["searching"], r.json()["freed"]) == (2, 2 * GB)
    assert [v.exists() for v in two] == [False, False] + [True] * (len(two) - 2)
    # the command list is shared between tests and newest first: this series' latest episode search
    searches = [c["body"] for c in settle(api) if c["name"] == "episode_search" and c["body"].get("episode_ids") and c["body"].get("series_id") == series["id"]]
    assert sorted(first_two) == sorted(searches[0]["episode_ids"])
    titles = {i["title"] for i in api.get("/api/v1/recyclebin").json()["items"]}
    assert titles == {"Breaking Bad · Season 1", "Breaking Bad · S02E01, S02E02"}
    # one series only, and only titles with files
    assert api.post("/api/v1/downgrade", json={"media_type": "movie", "ids": [1], "profile_id": smaller, "season_number": 1}).status_code == 422
    assert api.post("/api/v1/downgrade", json={"media_type": "tv", "ids": [series["id"]], "profile_id": smaller, "season_number": 1}).status_code == 422


def test_episode_files_carry_their_cutoff_tier(api: TestClient) -> None:
    """Mastarr: the series page colors each episode's quality against the profile's cutoff (Ultra-HD: HDTV-2160p)."""
    from mastarr.models import SeriesRow

    series = add_series(api)
    give_season(series, 1, GB)  # Bluray-1080p
    with session_scope() as db:
        ultra = db.query(QualityProfileRow).filter_by(media_type="tv", name="Ultra-HD").one().id
        db.get(SeriesRow, series["id"]).quality_profile_id = ultra
    episodes = api.get(f"/api/v1/series/{series['id']}").json()["episodes"]
    assert {e["episode_file"]["cutoff_tier"] for e in episodes if e["episode_file"]} == {"resolution"}
    with session_scope() as db:
        db.get(SeriesRow, series["id"]).quality_profile_id = db.query(QualityProfileRow).filter_by(media_type="tv", name="HD-1080p").one().id
    episodes = api.get(f"/api/v1/series/{series['id']}").json()["episodes"]
    assert {e["episode_file"]["cutoff_tier"] for e in episodes if e["episode_file"]} == {"met"}
