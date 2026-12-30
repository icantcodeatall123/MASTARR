"""The scheduled search for upgrades (`mastarr.upgrades`): titles below their cutoff are searched a batch at a time, and
after a few searches without an upgrade they're left alone, with an alert, until a new file, another profile or "Look
again"."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import MovieRow, QualityProfileRow

from . import test_api
from .conftest import profile_id, write_video
from .test_api import HDTV, add_heat, api, fakes, settle  # noqa: F401 (fixtures)


def run(client: TestClient) -> str:
    assert client.post("/api/v1/command", json={"name": "upgrade_search"}).status_code == 201
    done = settle(client)
    return next(c["message"] for c in done if c["name"] == "upgrade_search")


def with_upgrades(name: str) -> int:
    with session_scope() as db:
        row = db.query(QualityProfileRow).filter_by(media_type="movie", name=name).one()
        row.upgrade_allowed = True
        return row.id


def movie(client: TestClient, movie_id: int) -> dict[str, Any]:
    return client.get(f"/api/v1/movie/{movie_id}").json()


def alerts(client: TestClient) -> list[dict[str, Any]]:
    return [n for n in client.get("/api/v1/notifications").json() if n["kind"] == "upgrades"]


def test_gives_up_after_three_searches_without_an_upgrade(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    heat = add_heat(api, quality_profile_id=with_upgrades("HD-1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    assert movie(api, heat["id"])["movie_file"]["quality_cutoff_not_met"] is True
    monkeypatch.setattr(test_api, "RELEASES", {2: (HDTV, 5 * 1024**3)})  # only 720p: not wanted by HD-1080p

    for searches in (1, 2):
        assert run(api) == "1 movies searched, 0 upgrades grabbed"
        assert movie(api, heat["id"])["upgrade_stopped"] is False and alerts(api) == []
        with session_scope() as db:
            assert db.get(MovieRow, heat["id"]).last_search_time is not None, searches
    assert run(api) == "1 movies searched, 0 upgrades grabbed"
    assert movie(api, heat["id"])["upgrade_stopped"] is True
    [alert] = alerts(api)
    assert alert["title"] == "Stopped looking for upgrades" and "Heat (1995)" in alert["body"] and alert["link"] == "/wanted/cutoff"
    cutoff = api.get("/api/v1/wanted/cutoff").json()
    assert cutoff["stopped_total"] == 1 and cutoff["records"][0]["upgrade_stopped"] is True

    # left alone from now on
    assert run(api) == "Nothing below its cutoff to search for"

    # another profile starts the count again; so does Look again
    api.put(f"/api/v1/movie/{heat['id']}", json={"quality_profile_id": profile_id("HD - 720p/1080p")})
    assert movie(api, heat["id"])["upgrade_stopped"] is False
    api.put(f"/api/v1/movie/{heat['id']}", json={"quality_profile_id": profile_id("HD-1080p")})
    assert movie(api, heat["id"])["upgrade_stopped"] is True
    assert api.post("/api/v1/wanted/cutoff/look-again", json={"media_type": "movie"}).json() == {"reset": 1}
    assert movie(api, heat["id"])["upgrade_stopped"] is False
    assert run(api) == "1 movies searched, 0 upgrades grabbed"


def test_better_releases_all_over_the_size_limit_count_as_cutoff_met(api: TestClient) -> None:  # noqa: F811
    """The owner's rule: the profile aims for its cutoff, but when every better release is over its size limit the
    file is the best it can get within the limit, so the cutoff counts as met (Wanted, the mark, the scheduled
    search) until the limit, the file or the profile changes."""
    profile = with_upgrades("HD-1080p")
    with session_scope() as db:
        db.get(QualityProfileRow, profile).max_file_size = 8  # GiB: the 10 GiB BluRay is too big
    heat = add_heat(api, quality_profile_id=profile)
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    assert [m["id"] for m in api.get("/api/v1/wanted/cutoff").json()["records"]] == [heat["id"]]

    assert run(api) == "1 movies searched, 0 upgrades grabbed"
    file = movie(api, heat["id"])["movie_file"]
    assert (file["quality_cutoff_not_met"], file["cutoff_met_by_size"]) == (False, True)
    assert api.get("/api/v1/wanted/cutoff").json()["total"] == 0
    assert run(api) == "Nothing below its cutoff to search for"

    # a higher limit looks again: the BluRay fits now
    with session_scope() as db:
        db.get(QualityProfileRow, profile).max_file_size = 12
    file = movie(api, heat["id"])["movie_file"]
    assert (file["quality_cutoff_not_met"], file["cutoff_met_by_size"]) == (True, False)
    assert run(api) == "1 movies searched, 1 upgrades grabbed"


def test_an_upgrade_found_is_grabbed_and_not_counted(api: TestClient) -> None:  # noqa: F811
    heat = add_heat(api, quality_profile_id=with_upgrades("HD-1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    assert run(api) == "1 movies searched, 1 upgrades grabbed"  # the 1080p BluRay
    assert movie(api, heat["id"])["upgrade_stopped"] is False


def test_cutoff_unmet_by_the_year_it_first_came_out(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Mastarr: Cutoff Unmet lists movies by year (when they first came out, not a later digital or disc release),
    newest first, then by title as the Movies page sorts them; TBA last."""
    from sqlalchemy import inspect

    from mastarr.models import MovieMetadataRow
    from mastarr.movies import wanted

    heat = add_heat(api)

    def clone(db: Any, row: Any, **changes: Any) -> Any:
        data = {c.key: getattr(row, c.key) for c in inspect(row).mapper.column_attrs if c.key != "id"}
        copy = type(row)(**{**data, **changes})
        db.add(copy)
        db.flush()
        return copy

    with session_scope() as db:
        row = db.get(MovieRow, heat["id"])
        meta = db.get(MovieMetadataRow, row.movie_metadata_id)
        # a re-release on disc years later doesn't move a movie: the year does
        meta.physical_release = meta.physical_release.replace(year=2024) if meta.physical_release else None
        for n, (title, year) in enumerate([("The Zebra", 2010), ("Alpha", 2010), ("Soon", 0), ("Older", 1980)], 1):
            copy = clone(db, meta, tmdb_id=900_000 + n, title=title, year=year)
            clone(db, row, movie_metadata_id=copy.id, path=f"{row.path} {n}", movie_file_id=None)
        ids = [m.id for m in db.query(MovieRow)]
    monkeypatch.setattr(wanted, "cutoff_unmet_ids", lambda _db, _monitored=True: ids)
    records = api.get("/api/v1/wanted/cutoff").json()["records"]
    assert [(m["title"], m["year"]) for m in records] == [("Alpha", 2010), ("The Zebra", 2010), ("Heat", 1995), ("Older", 1980), ("Soon", 0)]


def test_cutoff_unmet_searches_only_grab_a_better_quality(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Mastarr: a proper of the file's own quality is an upgrade for an ordinary search (Radarr's rules), not for a
    Cutoff Unmet search, which is for a better quality."""
    heat = add_heat(api, quality_profile_id=with_upgrades("HD - 720p/1080p"))  # HDTV-720p wanted, cutoff Bluray-720p
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    assert movie(api, heat["id"])["movie_file"]["quality_cutoff_not_met"] is True
    monkeypatch.setattr(test_api, "RELEASES", {3: ("Heat.1995.720p.HDTV.PROPER.x264-LOL", 5 * 1024**3)})

    def grabbed(command: dict[str, Any]) -> str:
        assert api.post("/api/v1/command", json=command).status_code == 201
        return next(c["message"] for c in settle(api) if c["name"] == command["name"])

    assert grabbed({"name": "cutoff_unmet_movies_search"}) == "1 searched, 0 grabbed"
    assert grabbed({"name": "movies_search", "movie_ids": [heat["id"]], "quality_upgrades_only": True}) == "1 searched, 0 grabbed"
    assert run(api) == "1 movies searched, 0 upgrades grabbed"  # the scheduled search for upgrades
    assert grabbed({"name": "movies_search", "movie_ids": [heat["id"]]}) == "1 searched, 1 grabbed"


def test_a_movie_only_in_theatres_isnt_cutoff_unmet_yet(api: TestClient) -> None:  # noqa: F811
    """Mastarr: released means out at home (digital or disc). Until then a movie in theatres has nothing better to
    download, so its cutoff counts as met: not in Cutoff Unmet, not searched for upgrades."""
    from datetime import UTC, datetime, timedelta

    from mastarr.models import MovieMetadataRow

    heat = add_heat(api, quality_profile_id=with_upgrades("HD - 720p/1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    today = datetime.now(UTC).date()

    def dates(**values: Any) -> None:
        with session_scope() as db:
            meta = db.get(MovieMetadataRow, db.get(MovieRow, heat["id"]).movie_metadata_id)
            for key, value in values.items():
                setattr(meta, key, value)

    dates(in_cinemas=today - timedelta(days=10), digital_release=None, physical_release=None)
    shown = movie(api, heat["id"])
    assert shown["status"] == "inCinemas"
    assert shown["movie_file"]["quality_cutoff_not_met"] is False and shown["movie_file"]["cutoff_waits_for_release"] is True
    assert api.get("/api/v1/wanted/cutoff").json()["records"] == []
    assert api.post("/api/v1/command", json={"name": "cutoff_unmet_movies_search"}).status_code == 201
    assert next(c["message"] for c in settle(api) if c["name"] == "cutoff_unmet_movies_search") == "0 searched, 0 grabbed"

    dates(digital_release=today - timedelta(days=1))  # out on digital: released, an upgrade can be found
    shown = movie(api, heat["id"])
    assert shown["status"] == "released" and shown["movie_file"]["quality_cutoff_not_met"] is True
    assert [m["id"] for m in api.get("/api/v1/wanted/cutoff").json()["records"]] == [heat["id"]]


@pytest.mark.parametrize(
    ("cinemas", "digital", "physical", "out"),
    [
        (-10, None, None, False),  # in theatres
        (-10, 5, None, False),  # in theatres, digital next week
        (-10, -1, None, True),  # out on digital
        (-40, None, -2, True),  # out on disc
        (-100, None, None, True),  # Radarr: 90 days after cinemas without other dates
        (10, None, None, False),  # announced
        (None, None, None, True),  # no dates at all (an old film TMDB never dated)
    ],
)
def test_out_at_home(cinemas: int | None, digital: int | None, physical: int | None, out: bool) -> None:
    from datetime import date, timedelta

    from mastarr.metadata import mapping

    today = date(2026, 10, 30)
    day = lambda n: today + timedelta(days=n) if n is not None else None  # noqa: E731
    assert mapping.out_at_home(day(cinemas), day(digital), day(physical), today) is out


def test_not_upgrading_after_three_cutoff_unmet_searches_with_a_lower_profile_for_it(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Mastarr: Cutoff Unmet searches started by hand count as the scheduled one's do; after three without an upgrade
    the movie is listed under Not upgrading with the lower profiles it can move to. The suggested one is the best whose
    cutoff the file already meets, and moving there takes it out of Cutoff Unmet, file and all (a profile change)."""
    profile = with_upgrades("HD-1080p")  # cutoff Bluray-1080p
    heat = add_heat(api, quality_profile_id=profile)
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    monkeypatch.setattr(test_api, "RELEASES", {2: (HDTV, 5 * 1024**3)})  # only 720p: nothing better

    def search(**extra: Any) -> None:
        assert api.post("/api/v1/command", json={"name": "movies_search", "movie_ids": [heat["id"]], **extra}).status_code == 201
        settle(api)

    def cutoff(**params: Any) -> dict[str, Any]:
        return api.get("/api/v1/wanted/cutoff", params=params).json()

    search()  # an ordinary search doesn't count
    assert cutoff()["records"][0]["upgrade_searches"] == 0
    for count in (1, 2):
        search(quality_upgrades_only=True)
        record = cutoff()["records"][0]
        assert (record["upgrade_searches"], record["not_upgrading"]) == (count, False)
        assert (cutoff(stuck=True)["total"], cutoff()["stuck_total"]) == (0, 0)
    assert api.post("/api/v1/command", json={"name": "cutoff_unmet_movies_search"}).status_code == 201
    settle(api)
    page = cutoff(stuck=True)
    assert (page["total"], page["stuck_total"]) == (1, 1)
    record = page["records"][0]
    assert (record["id"], record["upgrade_searches"], record["not_upgrading"], record["upgrade_stopped"]) == (heat["id"], 3, True, True)

    lower = api.post("/api/v1/wanted/cutoff/lower-profiles", json={"media_type": "movie"}).json()
    names = {p["id"]: p["name"] for p in lower["profiles"]}
    [title] = lower["titles"]
    assert (title["id"], title["quality"], title["profile_id"]) == (heat["id"], "HDTV-720p", profile)
    # without upgrades a profile's cutoff is its first quality: HDTV-720p for both HD ones, WORKPRINT for Any and SD
    assert [names[p] for p in title["fits"]] == ["HD - 720p/1080p", "HD-720p", "Any", "SD"]
    assert [names[p] for p in title["choices"]] == ["HD - 720p/1080p", "HD-720p", "Any", "SD"]  # not Ultra-HD
    assert names[title["suggested_id"]] == "HD - 720p/1080p"
    assert api.post("/api/v1/wanted/cutoff/lower-profiles", json={"media_type": "movie", "ids": [heat["id"]]}).json()["titles"] == [title]

    assert api.put("/api/v1/movie/editor", json={"movie_ids": [heat["id"]], "quality_profile_id": title["suggested_id"]}).status_code == 200
    assert cutoff()["total"] == 0 and cutoff()["stuck_total"] == 0
    assert movie(api, heat["id"])["has_file"] is True


def test_search_all_skips_titles_that_stopped_but_one_by_itself_still_searches(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Cutoff Unmet's Search all leaves out the titles the searches stopped on (3 without an upgrade): they stay in Cutoff
    Unmet, to be dealt with by hand. Searching one of them by itself still runs."""
    heat = add_heat(api, quality_profile_id=with_upgrades("HD-1080p"))
    write_video(Path(heat["path"]) / "Heat.1995.720p.HDTV.x264-LOL.mkv")
    api.post("/api/v1/command", json={"name": "rescan_movie", "movie_ids": [heat["id"]]})
    settle(api)
    monkeypatch.setattr(test_api, "RELEASES", {2: (HDTV, 5 * 1024**3)})

    def search_all() -> str:
        assert api.post("/api/v1/command", json={"name": "cutoff_unmet_movies_search"}).status_code == 201
        return next(c["message"] for c in settle(api) if c["name"] == "cutoff_unmet_movies_search")

    for _ in range(3):
        assert search_all() == "1 searched, 0 grabbed"
    assert movie(api, heat["id"])["upgrade_stopped"] is True
    assert search_all() == "0 searched, 0 grabbed"
    assert [m["id"] for m in api.get("/api/v1/wanted/cutoff").json()["records"]] == [heat["id"]]  # still listed
    assert run(api) == "Nothing below its cutoff to search for"  # the schedule leaves it alone too
    assert api.post("/api/v1/command", json={"name": "movies_search", "movie_ids": [heat["id"]], "quality_upgrades_only": True}).status_code == 201
    assert next(c["message"] for c in settle(api) if c["name"] == "movies_search") == "1 searched, 0 grabbed"
