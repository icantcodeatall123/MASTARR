"""Settings > Extras (Mastarr's addition): the occasions and what they do to Discover, On this day, Oscars week's Best
Picture row, Server Stats' extras (Wrapped, superlatives, "Are you still watching?", rewatches, the shows people gave up
on, Quality snob, the Shelf of Shame, the library clock, You asked for it and request karma), Waiting for Godot and
Ship of Theseus."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from mastarr import occasions, settings
from mastarr.db import session_scope
from mastarr.metadata import oscars
from mastarr.models import MovieFileRow, MovieRow, PlexPlayRow, PlexStreamRow, Setting
from mastarr.models.history import HistoryEventType, HistoryRow
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.serverstats import extras
from mastarr.serverstats.history import ACCOUNTS_KEY
from mastarr.settings.sections import ExtrasSettings, RequestSettings

from ..metadata.fake_tmdb import HEAT, FakeTmdb
from .conftest import REQUESTER, Users, link_owner

MIN = 60_000


@pytest.mark.parametrize(
    ("day", "country", "expected"),
    [
        ("2026-10-24", "US", "halloween"),
        ("2026-10-31", "GB", "halloween"),
        ("2026-10-23", "US", None),
        ("2026-10-21", "US", "bttfday"),
        ("2026-02-13", "US", "friday13"),
        ("2026-11-13", "GB", "friday13"),
        ("2026-12-05", "US", "december"),
        ("2026-12-31", "US", "newyear"),
        ("2027-01-01", "US", "newyear"),
        ("2027-02-14", "US", "valentines"),
        ("2027-04-01", "US", "aprilfools"),
        ("2027-05-04", "US", "maythe4th"),
        ("2026-07-04", "US", "july4th"),
        ("2026-07-04", "GB", None),
        ("2026-07-01", "CA", "canadaday"),
        ("2026-11-26", "US", "thanksgiving"),
        ("2026-11-26", "CA", None),
        ("2026-10-12", "CA", "thanksgiving"),
    ],
)
def test_occasions(day: str, country: str, expected: str | None) -> None:
    occasion = occasions.occasion_on(date.fromisoformat(day), country)
    assert (occasion.id if occasion else None) == expected


def pretend(monkeypatch: pytest.MonkeyPatch, day: str) -> None:
    monkeypatch.setattr(occasions, "today", lambda: date.fromisoformat(day))


def set_extras(**changes: Any) -> None:
    with session_scope() as db:
        settings.save(db, settings.get(db, ExtrasSettings).model_copy(update=changes))


def horror(tmdb_id: int, title: str) -> dict[str, Any]:
    return {**HEAT, "id": tmdb_id, "title": title, "imdb_id": f"tt{tmdb_id}", "genres": [{"id": 27, "name": "Horror"}], "vote_average": 7.6, "vote_count": 4000}


def test_halloween_bills_horror_on_the_marquee(users: Users, fake_tmdb: FakeTmdb, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tmdb.movies[694] = horror(694, "The Shining")
    users.add("kid", REQUESTER)
    client = users.use("kid")
    pretend(monkeypatch, "2026-10-30")
    extras_out = client.get("/api/v1/extras").json()
    assert (extras_out["marquee"], extras_out["occasion"]["id"], extras_out["occasion"]["bills"], extras_out["today"]) == (True, "halloween", True, "2026-10-30")
    row = next(r for r in client.get("/api/v1/discover/rows").json() if r["id"] == "blockbusters")
    assert (row["title"], row["in_cinemas"], row["occasion"]) == ("Halloween", False, "halloween")
    results = client.get("/api/v1/discover/row/blockbusters").json()["results"]
    assert [r["title"] for r in results] == ["The Shining"]  # released long ago, still billed
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/movie")).url.params
    assert (asked["with_genres"], asked["vote_count.gte"]) == ("27", "1000")

    set_extras(occasions=False)  # Settings > Extras turns occasions off
    assert client.get("/api/v1/extras").json()["occasion"] is None
    assert next(r for r in client.get("/api/v1/discover/rows").json() if r["id"] == "blockbusters")["title"] == "Blockbusters"


def test_may_the_4th_bills_the_saga_and_december_snows(users: Users, fake_tmdb: FakeTmdb, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tmdb.movies[11] = {**HEAT, "id": 11, "title": "Star Wars", "imdb_id": "tt0076759"}
    fake_tmdb.collections[10] = {"id": 10, "name": "Star Wars Collection", "parts": [{"id": 11, "title": "Star Wars", "release_date": "1977-05-25", "poster_path": "/sw.jpg"}]}
    pretend(monkeypatch, "2027-05-04")
    assert [r["title"] for r in users.client.get("/api/v1/discover/row/blockbusters").json()["results"]] == ["Star Wars"]
    pretend(monkeypatch, "2026-12-08")
    december = users.client.get("/api/v1/extras").json()["occasion"]
    assert (december["id"], december["bills"]) == ("december", False)
    assert next(r for r in users.client.get("/api/v1/discover/rows").json() if r["id"] == "blockbusters")["title"] == "Blockbusters"


def add_heat(client: TestClient) -> int:
    profile = client.get("/api/v1/qualityprofile?media_type=movie").json()[0]["id"]
    root = client.get("/api/v1/rootfolder").json()[0]["path"]
    r = client.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile, "root_folder_path": root, "search_for_movie": False})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_on_this_day(users: Users, fake_tmdb: FakeTmdb, monkeypatch: pytest.MonkeyPatch) -> None:
    from mastarr.metadata import discover

    discover._released_on_cache.clear()  # noqa: SLF001
    fake_tmdb.movies[8844] = {**HEAT, "id": 8844, "title": "Jumanji", "imdb_id": "tt0113497", "release_date": "1995-12-15", "vote_count": 11000}
    fake_tmdb.movies[862] = {**HEAT, "id": 862, "title": "Toy Story", "imdb_id": "tt0114709", "release_date": "1995-11-22", "vote_count": 19000}
    add_heat(users.client)
    pretend(monkeypatch, "2026-12-15")  # Heat opened on December 15, 1995
    row = users.client.get("/api/v1/discover/onthisday").json()
    # the ones you don't have (Heat is yours); asked of TMDB year by year
    assert [(c["title"], c["anniversary"], c["in_library"]) for c in row] == [("Jumanji", 31, False)]
    asked = [r.url.params for r in fake_tmdb.requests if r.url.path.endswith("/discover/movie")]
    assert {"1995-12-15", "1966-12-15", "2025-12-15"} <= {a["primary_release_date.gte"] for a in asked}
    pretend(monkeypatch, "2026-12-16")
    assert users.client.get("/api/v1/discover/onthisday").json() == []
    pretend(monkeypatch, "2026-12-15")
    set_extras(on_this_day=False, occasions=False)
    assert users.client.get("/api/v1/discover/onthisday").json() == []
    set_extras(on_this_day=True)  # its own switch: holidays off doesn't hide it
    assert len(users.client.get("/api/v1/discover/onthisday").json()) == 1
    discover._released_on_cache.clear()  # noqa: SLF001


class FakeWikidata:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        query = request.url.params["query"]
        if "Q16913666" in query:
            bindings = [
                {"c": {"value": "http://www.wikidata.org/entity/Q99"}, "cLabel": {"value": "99th Academy Awards"}, "date": {"value": "2027-03-14T00:00:00Z"}},
                {"c": {"value": "http://www.wikidata.org/entity/Q98"}, "cLabel": {"value": "98th Academy Awards"}, "date": {"value": "2026-03-15T00:00:00Z"}},
            ]
        else:
            assert "wd:Q99" in query and "2027" in query
            bindings = [{"imdb": {"value": "tt0113277"}, "won": {"value": "false"}}, {"imdb": {"value": "tt0113277"}, "won": {"value": "true"}}, {"imdb": {"value": "tt9999999"}, "won": {"value": "false"}}]
        return httpx.Response(200, json={"results": {"bindings": bindings}})


def test_oscars_week_has_a_best_picture_row(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    wikidata = FakeWikidata()
    monkeypatch.setattr(oscars, "transport", httpx.MockTransport(wikidata))
    oscars.reset()
    pretend(monkeypatch, "2027-02-20")
    assert users.client.get("/api/v1/discover/oscars").json() is None
    pretend(monkeypatch, "2027-03-10")
    row = users.client.get("/api/v1/discover/oscars").json()
    assert (row["ceremony"], row["date"]) == ("99th Academy Awards", "2027-03-14")
    assert [(c["title"], c["won"]) for c in row["results"]] == [("Heat", True)]  # TMDB doesn't know the other one
    calls = wikidata.calls
    users.client.get("/api/v1/discover/oscars")
    assert wikidata.calls == calls  # kept for a while
    set_extras(best_picture=False)
    assert users.client.get("/api/v1/discover/oscars").json() is None
    oscars.reset()


def test_wikidata_down_hides_the_row(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oscars, "transport", httpx.MockTransport(lambda _r: httpx.Response(503)))
    oscars.reset()
    pretend(monkeypatch, "2027-03-14")
    assert users.client.get("/api/v1/discover/oscars").json() is None
    oscars.reset()


# -- Server Stats' extras ----------------------------------------------------------------------------------------------


def local(day: str, hour: int, minute: int = 0) -> datetime:
    return datetime.fromisoformat(f"{day}T{hour:02d}:{minute:02d}").astimezone().astimezone(UTC)


_ids = iter(range(1000, 100000))


def plays(*rows: dict[str, Any]) -> None:
    with session_scope() as db:
        accounts = db.get(Setting, ACCOUNTS_KEY)
        if accounts is None:
            db.add(Setting(key=ACCOUNTS_KEY, value={"1": {"name": "owner"}, "22": {"name": "sam"}, "33": {"name": "alex"}}))
        for row in rows:
            db.add(PlexPlayRow(id=next(_ids), **{"media_type": "episode", "duration": 30 * MIN, **row}))


def binge(account: int, show: str, day: str, start_hour: int, count: int, season: int = 1, first: int = 1) -> list[dict[str, Any]]:
    """Back-to-back half-hour episodes, each marked watched when it ends."""
    start = local(day, start_hour)
    return [
        {"account_id": account, "grandparent_title": show, "title": f"Episode {first + n}", "season": season, "episode": first + n, "viewed_at": start + timedelta(minutes=30 * (n + 1))}
        for n in range(count)
    ]


def test_wrapped(admin_client: TestClient) -> None:
    plays(
        *binge(22, "The Office", "2025-03-01", 19, 7),
        *binge(22, "The Office", "2025-06-01", 20, 2, first=1),  # episodes 1 and 2 again
        {"account_id": 22, "media_type": "movie", "title": "Heat", "duration": 170 * MIN, "viewed_at": local("2025-08-02", 2, 14)},
        {"account_id": 22, "media_type": "movie", "title": "Up", "duration": 96 * MIN, "viewed_at": local("2025-08-03", 23, 0)},
        {"account_id": 33, "media_type": "movie", "title": "Heat", "duration": 170 * MIN, "viewed_at": local("2024-12-30", 20, 0)},  # last year
    )
    assert admin_client.get("/api/v1/serverstats/wrapped").json()["year"] == 2025  # the latest year with plays
    out = admin_client.get("/api/v1/serverstats/wrapped", params={"year": 2025}).json()
    assert out["years"] == [2025, 2024]
    # everyone with access, the ones who didn't press play this year too
    sam, *others = out["users"]
    assert sorted((u["user"]["name"], u["plays"], u["rank"]) for u in others) == [("alex", 0, None), ("owner", 0, None)]
    assert (sam["user"]["name"], sam["plays"], sam["movies"], sam["episodes"], sam["rank"], sam["share"]) == ("sam", 11, 2, 9, 1, 100)
    assert sam["hours"] == round((9 * 30 + 170 + 96) / 60, 1) and (sam["movie_hours"], sam["episode_hours"]) == (4.4, 4.5)
    assert (sam["titles"], sam["shows"], sam["active_days"]) == (3, 1, 4)
    assert (sam["streak"], sam["rewatches"], sam["only_you"]["count"]) == ({"days": 2, "start": "2025-08-02", "end": "2025-08-03"}, 2, 3)
    assert [s["title"] for s in sam["top_shows"]] == ["The Office"] and sam["top_shows"][0]["episodes"] == 9
    assert {m["title"] for m in sam["top_movies"]} == {"Heat", "Up"}
    assert (sam["first_play"]["title"], sam["first_play"]["date"], sam["last_play"]["title"]) == ("The Office", "2025-03-01", "Up")
    assert sam["monthly"][2] == {"movies": 0, "episodes": 3.5} and sam["monthly"][7] == {"movies": 4.4, "episodes": 0}
    assert sam["busiest_month"] == 8 and sam["favourite_weekday"] == "Saturday"
    # by the weekday and hour each play started: Heat at 11:24 p.m. on Friday, August 1
    assert sum(map(sum, sam["heatmap"])) == 11 and sam["heatmap"][4][23] == 1 and sam["night_plays"] == 2
    assert (sam["most_rewatched"]["title"], sam["most_rewatched"]["times"]) == ("The Office S01E01", 2)
    assert (sam["longest_binge"]["show"], sam["longest_binge"]["episodes"], sam["longest_binge"]["date"]) == ("The Office", 7, "2025-03-01")
    assert sam["latest_night"]["title"] == "Heat"  # 2:14 a.m. is later than 11 p.m.

    server = out["server"]
    assert (server["plays"], server["people"], server["with_access"], server["titles"], server["active_days"], server["days"]) == (11, 1, 3, 3, 4, 365)
    assert (server["busiest_day"]["date"], server["busiest_month"], server["rewatches"]) == ("2025-03-01", 8, 2)
    assert [(t["title"], t["viewers"], t["plays"]) for t in server["top_shows"]] == [("The Office", 1, 9)]
    assert [t["title"] for t in server["top_movies"]] == ["Heat", "Up"]  # the same plays: the longer one first
    assert server["platforms"] == [{"name": "Unknown", "plays": 11, "hours": sam["hours"]}]
    assert server["previous"] is None  # the history starts at the end of 2024: nothing to compare with
    assert server["library"] == {"movies": 0, "movies_total": 0, "shows": 0, "shows_total": 0}

    leaders = {board["id"]: [(e["user"]["name"], e["value"], e["detail"]) for e in board["entries"]] for board in out["leaders"]}
    assert leaders["binge"] == [("sam", 7, "The Office")] and leaders["hours"] == [("sam", sam["hours"], None)]
    assert "morning" not in leaders  # nobody watched before noon

    # with the year before all in the history, its totals to compare with
    plays({"account_id": 33, "media_type": "movie", "title": "Up", "duration": 96 * MIN, "viewed_at": local("2024-01-02", 20, 0)})
    previous = admin_client.get("/api/v1/serverstats/wrapped", params={"year": 2025}).json()["server"]["previous"]
    assert previous == {"year": 2024, "hours": 4.4, "plays": 2, "people": 1, "titles": 2}


def test_superlatives_and_gave_up(admin_client: TestClient) -> None:
    old = (datetime.now() - timedelta(days=60)).date().isoformat()
    recent = (datetime.now() - timedelta(days=3)).date().isoformat()
    plays(
        *[{"account_id": 33, "media_type": "movie", "title": f"Late {n}", "viewed_at": local(recent, 2, n)} for n in range(4)],
        *binge(22, "The Office", recent, 18, 5),
        *binge(22, "The Office", recent, 21, 5),  # the same five again
        *binge(22, "Show A", old, 12, 1),
        *binge(22, "Show B", old, 13, 2),
        *binge(22, "Show C", old, 15, 1),
    )
    with session_scope() as db:
        start = local(recent, 23)
        db.add(PlexStreamRow(session_key="1", started=start, stopped=start + timedelta(minutes=100), account_id=33, user_name="alex", media_type="movie", title="Dozy", duration=110 * MIN, view_offset=100 * MIN))
        db.add(PlexStreamRow(session_key="2", started=start, stopped=start + timedelta(minutes=95), account_id=33, user_name="alex", media_type="movie", title="Dozier", duration=110 * MIN, view_offset=95 * MIN))
    won = {s["id"]: (s["user"]["name"], s["value"]) for s in admin_client.get("/api/v1/serverstats/superlatives", params={"days": 0}).json()}
    assert won["night_owl"] == ("alex", "4 plays after 1 a.m.")
    assert won["comfort_rewatcher"] == ("sam", "The Office: 5 episodes again")
    assert won["serial_starter"] == ("sam", "Dropped 3 shows within three episodes")
    assert won["dozer"] == ("alex", "Dozed off in 2 late-night movies")
    gave_up = admin_client.get("/api/v1/serverstats/gave-up").json()
    assert sorted((g["show"], g["episodes"]) for g in gave_up) == [("Show A", 1), ("Show B", 2), ("Show C", 1)]


def test_still_watching_counts_the_sitting(admin_client: TestClient) -> None:
    now = datetime.now(UTC)
    plays(*[{"account_id": 22, "grandparent_title": "Lost", "title": f"E{n}", "season": 1, "episode": n, "viewed_at": now - timedelta(minutes=10 + 30 * (5 - n))} for n in range(1, 6)])
    with session_scope() as db:
        session = {"session_key": "9", "media_type": "episode", "grandparent_title": "Lost", "view_offset": 9 * MIN, "user": {"id": 22, "name": "sam"}}
        other = {**session, "session_key": "10", "grandparent_title": "Fringe"}
        assert extras.binges(db, [session, other]) == {"9": 6, "10": 1}


def test_rewatches_on_a_series(admin_client: TestClient) -> None:
    plays(*binge(22, "Friends", "2025-01-01", 18, 4), *binge(22, "Friends", "2025-02-01", 18, 4), *binge(22, "Friends", "2025-03-01", 18, 4), *binge(33, "Friends", "2025-03-01", 18, 4))
    with session_scope() as db:
        assert [(r["user"]["name"], r["rewatched"]) for r in extras.rewatches(db, "friends")] == [("sam", 2)]


def test_quality_snob(admin_client: TestClient) -> None:
    with session_scope() as db:
        start = datetime.now(UTC) - timedelta(days=1)
        for n, (title, resolution) in enumerate([("Dune", "1080p"), ("Dune", "720p"), ("Dune", "1080p"), ("Tenet", "4k"), ("Tenet", "1080p")]):
            db.add(PlexStreamRow(session_key=str(n), started=start, stopped=start + timedelta(hours=2), account_id=1, media_type="movie", title=title, source_resolution="4k", stream_resolution=resolution, player="TV"))
    [dune] = admin_client.get("/api/v1/serverstats/quality-snob").json()
    assert (dune["title"], dune["streams"], dune["shrunk_to"], dune["players"]) == ("Dune", 3, "1080p", ["TV"])


def test_library_clock_godot_and_theseus(users: Users) -> None:
    client = users.client
    movie_id = add_heat(client)
    assert client.get("/api/v1/wanted/missing").json()["godot"] is None  # missing since today: no wait yet
    with session_scope() as db:
        db.get(MovieRow, movie_id).added = datetime.now(UTC) - timedelta(days=400)  # type: ignore[union-attr]
    missing = client.get("/api/v1/wanted/missing").json()
    assert missing["godot"]["movie_id"] == movie_id
    with session_scope() as db:
        file = MovieFileRow(movie_id=movie_id, relative_path="Heat.mkv", size=8_000_000_000, date_added=datetime.now(UTC) - timedelta(days=500), quality={"quality": {"id": 7}})
        db.add(file)
        db.flush()
        db.get(MovieRow, movie_id).movie_file_id = file.id  # type: ignore[union-attr]
        for n in range(4):
            db.add(HistoryRow(event_type=HistoryEventType.IMPORTED, source_title=f"Heat.{n}", movie_id=movie_id, data={"upgrade": n > 0}))
    clock = client.get("/api/v1/serverstats/library-clock").json()
    assert (clock["movies"], clock["movie_minutes"], clock["total_minutes"]) == (1, 170, 170)
    assert client.get(f"/api/v1/extras/movie/{movie_id}/upgrades").json() == {"upgrades": 3}
    assert "godot" not in client.get("/api/v1/wanted/cutoff").json()


def test_you_asked_for_it_and_request_karma(users: Users) -> None:
    link_owner(users)
    users.add("sam", REQUESTER, plex_id=22, movie_quota_limit=2, movie_quota_days=7)
    with session_scope() as db:
        for n, title in enumerate(["Heat", "Alien", "Up"]):
            media = MediaRow(media_type="movie", tmdb_id=9000 + n, status=MediaStatus.AVAILABLE, rating_key=str(500 + n))
            db.add(media)
            db.flush()
            db.add(MediaRequestRow(media_id=media.id, media_type="movie", status=MediaRequestStatus.APPROVED, requested_by_id=users.ids["sam"], ignore_quota=True))
            from mastarr.models import MovieMetadataRow

            db.add(MovieMetadataRow(tmdb_id=9000 + n, title=title, year=1990 + n, status="released"))
    plays({"account_id": 22, "media_type": "movie", "title": "Something", "rating_key": "500", "viewed_at": datetime.now(UTC)})
    plays({"account_id": 22, "media_type": "movie", "title": "Alien", "rating_key": "999", "viewed_at": datetime.now(UTC)})
    [sam] = users.client.get("/api/v1/serverstats/asked-for-it").json()
    assert (sam["user"]["name"], sam["requested"], sam["watched"], [t["title"] for t in sam["never"]], sam["karma"]) == ("sam", 3, 2, ["Up"], None)

    assert "karma" not in users.use("sam").get("/api/v1/request/quota").json()["movie"]
    with session_scope() as db:
        settings.save(db, settings.get(db, RequestSettings).model_copy(update={"karma_bonus": 3}))
    quota = users.use("sam").get("/api/v1/request/quota").json()["movie"]
    assert (quota["limit"], quota["karma"]) == (4, 2)  # watched two of three: two of the three extra


def test_a_studios_titles_come_best_rated_first(users: Users, fake_tmdb: FakeTmdb) -> None:
    studio = [{"id": 41077, "name": "A24"}]
    fake_tmdb.movies[21] = {**HEAT, "id": 21, "title": "Fine", "imdb_id": None, "vote_average": 6.1, "production_companies": studio}
    fake_tmdb.movies[22] = {**HEAT, "id": 22, "title": "Great", "imdb_id": None, "vote_average": 8.4, "production_companies": studio}
    fake_tmdb.movies[23] = {**HEAT, "id": 23, "title": "Good", "imdb_id": None, "vote_average": 7.2, "production_companies": studio}
    results = users.client.get("/api/v1/discover/row/studio", params={"id": 41077}).json()["results"]
    assert [r["title"] for r in results] == ["Great", "Good", "Fine"]
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/movie")).url.params
    assert (asked["sort_by"], asked["vote_count.gte"]) == ("vote_average.desc", "150")
