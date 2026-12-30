"""The Dashboard's own panels (mastarr.dashboard): recently added, the Wanted totals, library growth and how soon the
tracked drives fill up."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr import dashboard, drivespace, history
from mastarr.db import session_scope
from mastarr.models import EpisodeFileRow, EpisodeRow, HistoryEventType, MovieFileRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow


def _movie(db: Any, n: int, *, added: datetime, file: int | None = 1_000, monitored: bool = True) -> MovieRow:
    meta = MovieMetadataRow(tmdb_id=n, title=f"Film {n}", year=2000 + n, status="released", runtime=100, poster_path=f"/p{n}.jpg", in_cinemas=datetime(2000, 1, 1).date())
    db.add(meta)
    db.flush()
    movie = MovieRow(movie_metadata_id=meta.id, path=f"/movies/Film {n}", root_folder_path="/movies", quality_profile_id=None, added=added, monitored=monitored)
    db.add(movie)
    db.flush()
    if file is not None:
        row = MovieFileRow(movie_id=movie.id, relative_path=f"Film {n}.mkv", size=file, quality={"quality": {"id": 7, "name": "Bluray-1080p"}})
        db.add(row)
        db.flush()
        movie.movie_file_id = row.id
    return movie


def _series(db: Any, n: int, *, added: datetime, episodes: int = 3, size: int = 500) -> tuple[SeriesRow, list[EpisodeRow]]:
    meta = SeriesMetadataRow(tmdb_id=1000 + n, title=f"Show {n}", year=2010, status="continuing", poster_path=f"/s{n}.jpg")
    db.add(meta)
    db.flush()
    series = SeriesRow(series_metadata_id=meta.id, path=f"/tv/Show {n}", root_folder_path="/tv", added=added)
    db.add(series)
    db.flush()
    file = EpisodeFileRow(series_id=series.id, season_number=1, relative_path="S01.mkv", size=size, quality={"quality": {"id": 7, "name": "WEBDL-1080p"}})
    db.add(file)
    db.flush()
    rows = [EpisodeRow(series_id=series.id, season_number=1, episode_number=e, title=f"Ep {e}", episode_file_id=file.id) for e in range(1, episodes + 1)]
    db.add_all(rows)
    db.flush()
    return series, rows


def _imported(db: Any, when: datetime, *, movie: MovieRow | None = None, series: SeriesRow | None = None, episode: EpisodeRow | None = None, upgrade: bool = False,
              size: int = 0, path: str | None = None, quality: str = "Bluray-2160p") -> None:  # fmt: skip
    row = history.record(
        db,
        HistoryEventType.IMPORTED,
        "release",
        media_type="movie" if movie else "tv",
        quality={"quality": {"id": 19, "name": quality}},
        movie_id=movie.id if movie else None,
        series_id=series.id if series else None,
        episode_id=episode.id if episode else None,
        data={"upgrade": upgrade, "size": size, "imported_path": path},
    )
    row.date = when


def test_recently_added_groups_a_series_and_leaves_out_upgrades(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        old, new = _movie(db, 1, added=now - timedelta(days=9)), _movie(db, 2, added=now - timedelta(days=1))
        had = _movie(db, 3, added=now - timedelta(days=400))
        show, episodes = _series(db, 1, added=now - timedelta(days=5))
        _imported(db, now - timedelta(days=8), movie=old)
        _imported(db, now - timedelta(hours=3), movie=old, upgrade=True, quality="Remux-2160p")  # a better copy: not new
        _imported(db, now - timedelta(days=1), movie=new, quality="WEBDL-1080p")
        _imported(db, now - timedelta(hours=1), movie=had, upgrade=True)  # only upgraded lately: not on the panel
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[1])
        _imported(db, now - timedelta(days=2, minutes=5), series=show, episode=episodes[0])
        _imported(db, now - timedelta(hours=2), series=show, episode=episodes[2], upgrade=True)  # an episode's better copy
        history.record(db, HistoryEventType.FOLDER_IMPORTED, "library import", media_type="movie", movie_id=new.id)  # not a download
    cards = admin_client.get("/api/v1/dashboard/recent").json()
    assert [(c["title"], c["quality"]) for c in cards] == [("Film 2", "WEBDL-1080p"), ("Show 1", "Bluray-2160p"), ("Film 1", "Bluray-2160p")]
    assert cards[1]["episodes"] == ["S01E01", "S01E02"] and cards[1]["media_type"] == "tv" and cards[0]["poster_path"] == "/p2.jpg"
    assert "upgrade" not in cards[0]


def test_wanted_totals(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        _movie(db, 1, added=now, file=None)  # monitored, out, no file: missing
        _movie(db, 2, added=now, file=None, monitored=False)  # unmonitored: not counted
        _movie(db, 3, added=now)
    totals = admin_client.get("/api/v1/dashboard/wanted").json()
    assert totals["movie"] == {"missing": 1, "cutoff": 0, "stopped": 0}
    assert totals["tv"] == {"missing": 0, "cutoff": 0, "stopped": 0}


def test_library_growth_by_month(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        _movie(db, 1, added=now - timedelta(days=95), file=2_000)
        _movie(db, 2, added=now - timedelta(days=35), file=3_000)
        _movie(db, 3, added=now - timedelta(days=1), file=None)  # nothing on disk: not in the library's growth
        _series(db, 1, added=now - timedelta(days=2), size=700)
    points = admin_client.get("/api/v1/dashboard/growth").json()
    assert points[0]["titles"] == 1 and points[0]["bytes"] == 2_000
    assert (points[-1]["titles"], points[-1]["bytes"]) == (3, 5_700)
    assert [p["titles"] for p in points] == sorted(p["titles"] for p in points)  # it only grows


def test_days_until_a_drive_is_full(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime.now(UTC)
    tb = 1000**4
    monkeypatch.setattr(drivespace, "tracked_drives", lambda db, paths: [{"path": "/m", "online": True, "free": 3 * tb, "total": 10 * tb}, {"path": "/x", "online": False, "free": None}])
    monkeypatch.setattr(drivespace, "drive_of", lambda tracked, roots: lambda path: 0 if path.startswith("/m/") else None)
    with session_scope() as db:
        movie = _movie(db, 1, added=now)
        show, episodes = _series(db, 1, added=now)
        _imported(db, now - timedelta(days=3), movie=movie, size=tb // 2, path="/m/movies/Film 1/a.mkv")
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[0], size=tb // 2, path="/m/tv/Show 1/s01.mkv")
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[1], size=tb // 2, path="/m/tv/Show 1/s01.mkv")  # the same file
        _imported(db, now - timedelta(days=40), movie=movie, size=5 * tb, path="/m/movies/Film 1/old.mkv")  # before the last 30 days
        _imported(db, now - timedelta(days=1), movie=movie, size=tb, path="/elsewhere/b.mkv")  # not on a tracked drive
    with session_scope() as db:
        online, offline = dashboard.drives(db)
    assert online["added_recently"] == tb and online["days_until_full"] == 90  # 1 TB in 30 days, 3 TB free
    assert offline["days_until_full"] is None


def test_downloaded_a_day(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        film = _movie(db, 1, added=now)
        show, episodes = _series(db, 1, added=now)
        _imported(db, now - timedelta(minutes=5), movie=film, size=4_000, path="/movies/Film 1/Film 1.mkv")
        # one season-pack file holding two episodes counts once
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[0], size=900, path="/tv/Show 1/S01.mkv")
        _imported(db, now - timedelta(days=2), series=show, episode=episodes[1], size=900, path="/tv/Show 1/S01.mkv")
        _imported(db, now - timedelta(days=45), movie=film, size=7_000, path="/movies/old.mkv")  # before the 30 days
    days = admin_client.get("/api/v1/dashboard/downloaded").json()
    assert len(days) == 30
    assert sum(d["bytes"] for d in days) == 4_900 and sum(d["files"] for d in days) == 2
    assert days[-1]["bytes"] >= 0 and days[-1]["date"] >= days[0]["date"]


def _info(codec: str, *, hdr: int = 0, audio: str = "eac3", profile: str = "", channels: int = 6, seconds: float = 3600) -> dict[str, Any]:
    return {"schema_revision": 13, "video_format": codec, "video_hdr_format": hdr, "audio_format": audio, "audio_profile": profile, "audio_channels": channels, "run_time": seconds}


def test_library_makeup(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        uhd, hd, bare = _movie(db, 1, added=now), _movie(db, 2, added=now), _movie(db, 3, added=now)
        _movie(db, 4, added=now, file=None)
        files = {f.movie_id: f for f in db.query(MovieFileRow)}
        files[uhd.id].quality = {"quality": {"id": 19, "name": "Bluray-2160p", "resolution": 2160}}
        files[uhd.id].media_info = _info("hevc", hdr=6, audio="truehd", profile="Dolby TrueHD + Dolby Atmos", channels=8, seconds=7200)
        files[uhd.id].release_group = "FraMeSToR"
        files[hd.id].quality = {"quality": {"id": 7, "name": "Bluray-1080p", "resolution": 1080}}
        files[hd.id].media_info = _info("h264", audio="dts", profile="DTS-HD MA", channels=2)
        files[hd.id].release_group = "FraMeSToR"
        files[bare.id].release_group = "OFT"  # not analyzed: no quality resolution, no media info
        _series(db, 1, added=now, episodes=3)
        file = db.query(EpisodeFileRow).one()
        file.quality = {"quality": {"id": 3, "name": "WEBDL-720p", "resolution": 720}}
        file.media_info = _info("av1", hdr=3, seconds=1800)
    data = admin_client.get("/api/v1/dashboard/library").json()
    assert {k: data["movies"][k] for k in ("total", "on_disk")} == {"total": 4, "on_disk": 3}
    assert (data["series"]["episodes"], data["series"]["episodes_on_disk"]) == (3, 3)
    movies = {r["label"]: r["files"] for r in data["movies"]["resolutions"]}
    assert movies == {"2160p": 1, "1080p": 1, "720p": 0, "SD": 0, "Unknown": 1}
    assert {r["label"]: r["files"] for r in data["series"]["resolutions"]}["720p"] == 1
    assert (data["files"], data["analyzed"], data["run_time"]) == (4, 3, 7200 + 3600 + 1800)
    assert sorted((c["name"], c["files"]) for c in data["codecs"]) == [("AV1", 1), ("H.264", 1), ("HEVC", 1)]
    assert data["hdr"] == {"dolby_vision": 1, "hdr10_plus": 1, "hdr": 0, "sdr": 1}
    assert data["audio"] == {"atmos": 1, "lossless": 2, "surround": 2, "stereo": 1}
    assert data["groups"][0] == {"name": "FraMeSToR", "files": 2}


def _event(db: Any, kind: str, when: datetime, download: str | None, movie: MovieRow, **data: Any) -> None:
    row = history.record(db, kind, "release", media_type="movie", movie_id=movie.id, download_id=download, data=data)
    row.date = when


def test_pipeline(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        film = _movie(db, 1, added=now)
        show, episodes = _series(db, 1, added=now)
        _event(db, HistoryEventType.GRABBED, now - timedelta(hours=5), "A", film, indexer="TorrentLeech", release_source="rss")
        _event(db, HistoryEventType.IMPORTED, now - timedelta(hours=3), "A", film, imported_path="/m/a.mkv")
        _event(db, HistoryEventType.GRABBED, now - timedelta(hours=4), "B", film, indexer="TorrentLeech", release_source="search")
        _event(db, HistoryEventType.FAILED, now - timedelta(hours=2), "B", film)
        _event(db, HistoryEventType.GRABBED, now - timedelta(days=2), "C", film, indexer="Other", release_source="search")
        _event(db, HistoryEventType.IMPORTED, now - timedelta(days=1), "C", film, imported_path="/m/c.mkv", upgrade=True)
        for e in episodes[:2]:  # a season pack: one grab, one file, a row per episode
            for kind, hours, data in ((HistoryEventType.GRABBED, 10, {"indexer": "TorrentLeech", "release_source": "rss"}), (HistoryEventType.IMPORTED, 9, {"imported_path": "/t/s01.mkv"})):
                row = history.record(db, kind, "pack", media_type="tv", series_id=show.id, episode_id=e.id, download_id="D", data=data)
                row.date = now - timedelta(hours=hours)
        _event(db, HistoryEventType.GRABBED, now - timedelta(days=60), "Z", film, indexer="Old")  # before the window
    data = admin_client.get("/api/v1/dashboard/pipeline").json()
    assert data["totals"] == {"grabbed": 4, "imported": 3, "failed": 1, "upgrades": 1}
    assert len(data["days"]) == 14 and sum(d["grabbed"] for d in data["days"]) == 4
    assert data["success_rate"] == 0.75
    assert data["median_wait"] == 7200  # waits of 1h, 2h and a day
    assert data["indexers"] == [{"name": "TorrentLeech", "grabs": 3}, {"name": "Other", "grabs": 1}]
    assert {s["source"]: s["grabs"] for s in data["sources"]} == {"rss": 2, "search": 2}
    assert sum(data["hours"]) == 3


def test_system(admin_client: TestClient) -> None:
    data = admin_client.get("/api/v1/dashboard/system").json()
    assert data["version"] and data["started_at"] and data["database"] > 0
    assert data["indexers"] == {"total": 0, "enabled": 0, "failing": 0}


def test_titles_for_the_live_tiles_downloads(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        film = _movie(db, 1, added=now)
        show, _ = _series(db, 1, added=now)
        ids = film.id, show.id
    data = admin_client.get(f"/api/v1/dashboard/titles?movie={ids[0]},x,999&tv={ids[1]}").json()
    assert set(data) == {f"movie:{ids[0]}", f"tv:{ids[1]}"}
    assert (data[f"movie:{ids[0]}"]["title"], data[f"movie:{ids[0]}"]["poster_path"]) == ("Film 1", "/p1.jpg")
    assert data[f"tv:{ids[1]}"]["poster_art"] is None
