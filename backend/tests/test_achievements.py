"""Milestones and achievements (mastarr.achievements): what counts, quiet first runs, announcements."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr import achievements, history, settings
from mastarr.db import session_scope
from mastarr.models import (
    AchievementRow,
    BlocklistRow,
    EpisodeFileRow,
    EpisodeRow,
    HistoryEventType,
    HistoryRow,
    MonitoredPersonRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    PlexStreamRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.realtime import broker
from mastarr.settings.sections import ExtrasSettings


def quality(resolution: int) -> dict[str, Any]:
    return {"quality": {"id": 1, "name": f"Bluray-{resolution}p", "source": "bluray", "resolution": resolution, "modifier": "none"}, "revision": {"version": 1, "real": 0, "is_repack": False}}


def test_glow_up_counts(admin_client: TestClient) -> None:
    with session_scope() as db:
        history.record(db, HistoryEventType.IMPORTED, "up", media_type="movie", quality=quality(2160), data={"upgrade": True, "previous_quality": quality(1080)})
        history.record(db, HistoryEventType.IMPORTED, "4k again", media_type="movie", quality=quality(2160), data={"upgrade": True, "previous_quality": quality(2160)})
        history.record(db, HistoryEventType.IMPORTED, "new", media_type="movie", quality=quality(2160), data={"upgrade": False})
    with session_scope() as db:
        assert achievements.uhd_upgrades(db) == 1


def _startup_check_done() -> None:
    """The app checks achievements when it starts (in the background): let that finish first, or it can run on the fake
    values below and take the announcements the test is waiting for."""
    import time

    from mastarr.scheduler import scheduler

    task = scheduler.get(achievements.TASK)
    deadline = time.monotonic() + 10
    while task is not None and scheduler._loop is not None and (task.running or task.last_execution is None) and time.monotonic() < deadline:
        time.sleep(0.02)


def _fake_progress(monkeypatch: pytest.MonkeyPatch, values: dict[str, float]) -> None:
    _startup_check_done()
    patched = tuple(
        achievements.Achievement(a.key, a.kind, a.name, a.description, a.icon, a.goal, a.unit, (lambda db, k=a.key: values.get(k, 0.0)) if a.progress else None)
        for a in achievements.ACHIEVEMENTS
    )
    monkeypatch.setattr(achievements, "ACHIEVEMENTS", patched)
    monkeypatch.setattr(achievements, "BY_KEY", {a.key: a for a in patched})


def test_first_run_is_quiet_then_new_ones_are_announced(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, Any]] = []
    monkeypatch.setattr(broker, "publish", lambda kind, data, audience=None: sent.append((kind, data)))
    values = {"library_100": 150.0, "library_1000": 150.0, "size_1tb": 0.5}
    _fake_progress(monkeypatch, values)
    with session_scope() as db:
        assert achievements.evaluate(db) == []  # the library was already past 100 titles: noted, not celebrated
        assert [(r.key, r.quiet) for r in db.query(AchievementRow)] == [("library_100", True)]
    values["size_1tb"] = 1.2
    values["library_1000"] = 1000.0
    with session_scope() as db:
        announced = achievements.evaluate(db)
    assert [a["key"] for a in announced] == ["library_1000", "size_1tb"]
    assert [kind for kind, _ in sent if kind.startswith("achievement")] == ["achievement.unlocked", "achievement.unlocked"]
    with session_scope() as db:
        assert achievements.evaluate(db) == []  # once


def test_listing(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_progress(monkeypatch, {"cinephile": 42.0})
    listed = {a["key"]: a for a in admin_client.get("/api/v1/extras/achievements").json()}
    assert listed["cinephile"]["progress"] == 42.0 and listed["cinephile"]["unlocked_at"] is None
    assert admin_client.post("/api/v1/extras/achievements/projectionist").status_code in (404, 405)  # no secrets


def test_removed_achievements_earned_before_dont_count(admin_client: TestClient) -> None:
    """Rows of achievements Mastarr no longer has stay in the table, but count for nothing."""
    with session_scope() as db:
        db.add(AchievementRow(key="rosebud", unlocked_at=datetime.now(UTC), quiet=False))
        db.add(AchievementRow(key="first_grab", unlocked_at=datetime.now(UTC), quiet=False))
    with session_scope() as db:
        assert achievements.earned_achievements(db) == 1
        assert achievements.BY_KEY["platinum"].progress(db) == 1
    keys = [a["key"] for a in admin_client.get("/api/v1/extras/achievements").json()]
    assert "rosebud" not in keys


def test_celebrations_off(admin_client: TestClient) -> None:
    with session_scope() as db:
        settings.save(db, settings.get(db, ExtrasSettings).model_copy(update={"celebrations": False}))
    assert admin_client.get("/api/v1/extras").json()["celebrations"] is False


def test_counts_on_an_empty_library(admin_client: TestClient) -> None:
    with session_scope() as db:
        assert achievements.titles_on_disk(db) == 0
        assert achievements.library_tb(db) == 0
        assert achievements.finished_series(db) == 0
        assert achievements.old_films(db) == 0
        assert db.query(HistoryRow).count() == 0


def _film(db: Any, n: int, *, year: int = 2000, runtime: int = 100, genres: tuple[str, ...] = ("Drama",), countries: tuple[str, ...] = ("US",), imdb: float | None = 6.5,
          votes: int = 20000, collection: int | None = None, quality: str = "Bluray-1080p", media_info: dict[str, Any] | None = None, file: bool = True) -> MovieRow:  # fmt: skip
    meta = MovieMetadataRow(tmdb_id=n, title=f"Film {n}", year=year, status="released", runtime=runtime, genres=list(genres), origin_countries=list(countries),
                            imdb_rating=imdb, imdb_votes=votes, collection_tmdb_id=collection)  # fmt: skip
    db.add(meta)
    db.flush()
    movie = MovieRow(movie_metadata_id=meta.id, path=f"/movies/Film {n}", root_folder_path="/movies", quality_profile_id=None)
    db.add(movie)
    db.flush()
    if file:
        row = MovieFileRow(movie_id=movie.id, relative_path=f"Film {n}.mkv", size=1, quality={"quality": {"id": 7, "name": quality}}, media_info=media_info)
        db.add(row)
        db.flush()
        movie.movie_file_id = row.id
    return movie


def test_the_library_badges_count_what_is_on_disk(admin_client: TestClient) -> None:
    with session_scope() as db:
        _film(db, 1, year=1915, runtime=12, genres=("Comedy", "Romance"), countries=("US", "FR"), imdb=8.3, collection=10)
        _film(db, 2, year=1927, runtime=250, genres=("Science Fiction", "Not A Genre"), countries=("DE",), imdb=3.1, collection=10)
        _film(db, 3, year=1999, imdb=7.9, votes=800, quality="Remux-2160p", media_info={"schema_revision": 1, "audio_format": "truehd", "audio_codec_id": "thd+"})
        _film(db, 4, year=2024, runtime=0, imdb=None, collection=11, media_info={"audioCodec": "EAC3 Atmos"})  # an import from Radarr
        _film(db, 5, year=1920, runtime=20, imdb=2.0, votes=50, file=False)  # wanted, not on disk: never counts
        meta = SeriesMetadataRow(tmdb_id=1396, title="Long One", year=1989, status="continuing")
        db.add(meta)
        db.flush()
        series = SeriesRow(series_metadata_id=meta.id, path="/tv/Long One", root_folder_path="/tv")
        db.add(series)
        db.flush()
        file = EpisodeFileRow(series_id=series.id, season_number=1, relative_path="S01E01.mkv", size=1, quality={"quality": {"id": 7, "name": "Remux-1080p"}})
        db.add(file)
        db.flush()
        for n in range(1, 4):
            db.add(EpisodeRow(series_id=series.id, season_number=1, episode_number=n, title=f"Ep {n}", episode_file_id=file.id if n < 3 else 0))
        db.add(MonitoredPersonRow(kind="person", tmdb_id=4724, name="Kevin Bacon"))
        db.add(BlocklistRow(media_type="movie", source_title="Bad.Release", quality={"quality": {"id": 7}}, date=datetime.now(UTC)))
    with session_scope() as db:
        assert achievements.genres_covered(db) == 4  # Comedy, Romance, Science Fiction, Drama
        assert achievements.countries(db) == 3
        assert achievements.decades(db) == 4  # 1910s, 1920s, 1990s, 2020s
        assert (achievements.silent_films(db), achievements.epics(db), achievements.shorts(db)) == (2, 1, 1)
        assert (achievements.acclaimed(db), achievements.panned(db), achievements.hidden_gems(db)) == (1, 1, 1)
        assert achievements.biggest_collection(db) == 2
        assert (achievements.remuxes(db), achievements.atmos(db)) == (2, 2)
        assert achievements.longest_series(db) == 2
        assert (achievements.following(db), achievements.blocklisted(db), achievements.titles_on_disk(db)) == (1, 1, 5)


def test_speed_runs_upgrades_and_full_house(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        quick, slow = _film(db, 1), _film(db, 2)
        quick.added = slow.added = now - timedelta(hours=2)
        for movie, after in ((quick, timedelta(minutes=9)), (slow, timedelta(minutes=40))):
            row = history.record(db, HistoryEventType.IMPORTED, "import", media_type="movie", movie_id=movie.id, data={"upgrade": False})
            row.date = movie.added + after
        for _ in range(3):
            history.record(db, HistoryEventType.IMPORTED, "better", media_type="movie", movie_id=quick.id, data={"upgrade": True})
        history.record(db, HistoryEventType.IMPORTED, "better", media_type="movie", movie_id=slow.id, data={"upgrade": True})
        history.record(db, HistoryEventType.GRABBED, "grab", media_type="movie", movie_id=quick.id)
        # three at once from the 30th minute; the fourth starts as the first stops, so never four
        for start, minutes in ((0, 60), (10, 60), (30, 60), (60, 30)):
            started = now - timedelta(hours=3) + timedelta(minutes=start)
            db.add(PlexStreamRow(session_key=str(start), started=started, stopped=started + timedelta(minutes=minutes), account_id=1, media_type="movie", title="Heat"))
    with session_scope() as db:
        assert achievements.speed_runs(db) == 1
        assert achievements.most_upgrades(db) == 3
        assert achievements.grabs(db) == 1
        assert achievements.most_streams(db) == 3
    listed = {a["key"]: a for a in admin_client.get("/api/v1/extras/achievements").json()}
    assert (listed["never_satisfied"]["progress"], listed["never_satisfied"]["goal"]) == (3, 5)


def test_the_first_check_after_a_start_is_quiet(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """An update that adds achievements the library passed long ago notes them quietly instead of a burst of confetti."""
    import asyncio

    sent: list[str] = []
    monkeypatch.setattr(broker, "publish", lambda kind, data, audience=None: sent.append(data["key"]))
    monkeypatch.setattr(achievements, "_checked", False)
    values = {"library_100": 150.0}
    _fake_progress(monkeypatch, values)
    with session_scope() as db:
        db.add(AchievementRow(key="first_grab", unlocked_at=datetime.now(UTC), quiet=False))  # not the first run ever
    asyncio.run(achievements._task())
    with session_scope() as db:
        assert db.query(AchievementRow).filter_by(key="library_100").one().quiet
    values["library_1000"] = 1000.0
    asyncio.run(achievements._task())
    assert sent == ["library_1000"]


def test_seventy_five_achievements_each_with_a_tier(admin_client: TestClient) -> None:
    """Mastarr's 75: unique keys, a tier each, an icon the UI knows, every measurement runs on an empty library, and
    the Platinum Trophy wants every one of the 74 others."""
    import pathlib

    import regex

    keys = [a.key for a in achievements.ACHIEVEMENTS]
    assert len(keys) == 75 and len(set(keys)) == 75
    assert {a.tier for a in achievements.ACHIEVEMENTS} == set(achievements.TIERS)
    icons = pathlib.Path(__file__).parents[2] / "frontend/src/components/titles/AchievementIcon.tsx"
    known = set(regex.findall(r"^  (\w+)(?::|,)", icons.read_text(encoding="utf-8"), flags=regex.MULTILINE))
    assert {a.icon for a in achievements.ACHIEVEMENTS} - known == set()
    with session_scope() as db:
        for a in achievements.ACHIEVEMENTS:
            if a.progress is not None:
                assert a.progress(db) >= 0, a.key
    assert achievements.BY_KEY["platinum"].goal == 74 and keys[-1] == "platinum"
    listed = admin_client.get("/api/v1/extras/achievements").json()
    assert len(listed) == 75 and listed[0]["tier"] == "easy"
