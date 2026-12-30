"""Requests (phase 12): Seerr's request rules (permissions, quotas, duplicates, seasons, auto-approval), approval into
the library, decline, delete, completion when the title becomes available, notifications, and Mastarr's content rules."""

from __future__ import annotations

from typing import Any

import pytest

from mastarr import availability
from mastarr.auth.permissions import Permission
from mastarr.db import session_scope
from mastarr.models import MediaRow, MediaStatus, Notification

from ..metadata.fake_tmdb import HEAT, FakeTmdb
from .conftest import REQUESTER, Users, settle


def request(users: Users, who: str, media_type: str = "movie", tmdb_id: int = 949, **body: Any) -> Any:
    return users.use(who).post("/api/v1/request", json={"media_type": media_type, "tmdb_id": tmdb_id, **body})


def media_status(tmdb_id: int, media_type: str) -> MediaStatus | None:
    with session_scope() as db:
        row = db.query(MediaRow).filter_by(tmdb_id=tmdb_id, media_type=media_type).one_or_none()
        return MediaStatus(row.status) if row is not None else None


def notifications(user_id: int) -> list[str]:
    with session_scope() as db:
        return [n.kind for n in db.query(Notification).filter_by(user_id=user_id).order_by(Notification.id)]


def test_pending_request_then_approval_into_the_library(users: Users) -> None:
    kid = users.add("kid", REQUESTER)
    r = request(users, "kid")
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["status"], body["display_status"], body["source"], body["requested_by"]["name"]) == ("pending", "pending", "manual", "kid")
    assert media_status(949, "movie") == MediaStatus.PENDING
    assert "request.pending" in notifications(users.ids["admin"])
    # one open request per movie
    assert request(users, "kid").status_code == 409
    assert users.use("kid").get("/api/v1/request/count").json()["pending"] == 1

    admin = users.use("admin")
    r = admin.post(f"/api/v1/request/{body['id']}/approve", json={})
    assert r.status_code == 200, r.text
    settle(admin)
    movies = admin.get("/api/v1/movie").json()
    assert [m["tmdb_id"] for m in movies] == [949] and movies[0]["monitored"] is True
    assert media_status(949, "movie") == MediaStatus.PROCESSING
    assert admin.get(f"/api/v1/request/{body['id']}").json()["display_status"] == "processing"
    assert "request.approved" in notifications(kid)

    # the import marks it available: the request completes and the requester hears about it
    with session_scope() as db:
        availability.process_movie(db, 949, has_file=True)
    assert admin.get(f"/api/v1/request/{body['id']}").json()["status"] == "completed"
    assert "request.available" in notifications(kid)
    # now it can't be requested again
    assert request(users, "kid").status_code == 409


def test_auto_approve_sends_straight_to_the_library(users: Users) -> None:
    users.add("trusted", REQUESTER | int(Permission.AUTO_APPROVE_MOVIE))
    body = request(users, "trusted").json()
    assert body["status"] == "approved"
    settle(users.use("admin"))
    assert [m["tmdb_id"] for m in users.use("admin").get("/api/v1/movie").json()] == [949]


def test_processing_requests_show_their_download(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    """A request sent to the library says whether its title is downloading (with progress) or still waiting for a
    release, from the download client's queue."""
    from mastarr.api.v1 import requests as requests_api
    from mastarr.downloadclients.service import QueueSnapshot

    users.add("trusted", REQUESTER | int(Permission.AUTO_APPROVE_MOVIE))
    request(users, "trusted")
    settle(users.use("admin"))
    movie_id = users.use("admin").get("/api/v1/movie").json()[0]["id"]

    def listed() -> dict[str, Any]:
        return users.use("trusted").get("/api/v1/request").json()["records"][0]

    monkeypatch.setattr(requests_api, "current_queue", lambda: QueueSnapshot())
    assert (listed()["display_status"], listed()["download"]) == ("processing", {"state": "waiting", "items": 0})

    item = {"status": "downloading", "size": 1000, "remaining_size": 250, "remaining_time": 90.0, "tracked": {"movie_id": movie_id, "state": "downloading"}}
    other = {"status": "downloading", "size": 5, "remaining_size": 5, "tracked": {"movie_id": movie_id + 1, "state": "downloading"}}
    monkeypatch.setattr(requests_api, "current_queue", lambda: QueueSnapshot(items=[item, other]))
    assert listed()["download"] == {"state": "downloading", "items": 1, "progress": 0.75, "remaining_time": 90.0}
    assert listed()["display_status"] == "queued"  # Mastarr: on its way

    done = {**item, "status": "completed", "remaining_size": 0, "tracked": {"movie_id": movie_id, "state": "importPending"}}
    monkeypatch.setattr(requests_api, "current_queue", lambda: QueueSnapshot(items=[done]))
    assert listed()["download"]["state"] == "importing"

    # nothing on its way again: searched without a grab is "not found", a failed download "download failed"
    from mastarr.db import session_scope, utcnow
    from mastarr.history import record
    from mastarr.models import HistoryEventType, MovieRow

    monkeypatch.setattr(requests_api, "current_queue", lambda: QueueSnapshot())
    with session_scope() as db:
        db.get(MovieRow, movie_id).last_search_time = utcnow()
    assert listed()["display_status"] == "not_found"
    with session_scope() as db:
        record(db, HistoryEventType.GRABBED, "Heat.1995.1080p.BluRay-GRP", movie_id=movie_id)
    assert listed()["display_status"] == "processing"  # grabbed and gone from the queue: waits to be seen again
    with session_scope() as db:
        record(db, HistoryEventType.FAILED, "Heat.1995.1080p.BluRay-GRP", movie_id=movie_id)
    assert listed()["display_status"] == "download_failed"
    counts = users.use("trusted").get("/api/v1/request/count").json()
    assert (counts["download_failed"], counts["total"]) == (1, 1)
    assert [r["display_status"] for r in users.use("trusted").get("/api/v1/request", params={"filter": "download_failed"}).json()["records"]] == ["download_failed"]


def test_movie_already_in_the_library_is_monitored_and_searched(users: Users) -> None:
    admin = users.use("admin")
    profile = next(p["id"] for p in admin.get("/api/v1/qualityprofile").json() if p["media_type"] == "movie")
    root = admin.get("/api/v1/rootfolder?media_type=movie").json()[0]["path"]
    movie = admin.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile, "root_folder_path": root, "monitored": False, "minimum_availability": "released", "tags": []}).json()
    settle(admin)
    r = request(users, "admin")
    assert r.json()["status"] == "approved"
    settle(admin)
    assert admin.get(f"/api/v1/movie/{movie['id']}").json()["monitored"] is True
    assert any(c["name"] == "movies_search" and c["body"]["movie_ids"] == [movie["id"]] for c in admin.get("/api/v1/command").json())


def test_decline_and_delete(users: Users) -> None:
    kid = users.add("kid", REQUESTER)
    users.add("other", REQUESTER)
    first = request(users, "kid").json()
    assert users.use("kid").post(f"/api/v1/request/{first['id']}/decline").status_code == 403
    r = users.use("admin").post(f"/api/v1/request/{first['id']}/decline")
    assert r.json()["status"] == "declined"
    assert media_status(949, "movie") == MediaStatus.UNKNOWN
    assert "request.declined" in notifications(kid)
    # a declined request doesn't block a new one
    second = request(users, "kid").json()
    assert second["status"] == "pending"
    # others can't see or remove it; the requester can remove a pending one
    assert users.use("other").delete(f"/api/v1/request/{second['id']}").status_code == 404
    assert users.use("other").get("/api/v1/request").json()["total"] == 0
    assert users.use("kid").delete(f"/api/v1/request/{second['id']}").status_code == 204
    # no active or completed request is left, so the title is unknown again (handleRemoveParentUpdate)
    assert media_status(949, "movie") == MediaStatus.UNKNOWN
    assert users.use("admin").get("/api/v1/request").json()["total"] == 1


def test_permissions_quota_and_content_rules(users: Users) -> None:
    users.add("movies-only", int(Permission.REQUEST_MOVIE))
    assert request(users, "movies-only", "tv", 1396, seasons="all").status_code == 403

    users.add("limited", REQUESTER, movie_quota_limit=1, movie_quota_days=7)
    with session_scope() as db:
        availability.process_movie(db, 680, processing=True, has_file=False)  # another title, so the quota is what stops it
    assert users.use("limited").get("/api/v1/request/quota").json()["movie"] == {"days": 7, "limit": 1, "used": 0, "remaining": 1, "restricted": False}
    assert request(users, "limited").status_code == 201
    assert users.use("limited").get("/api/v1/request/quota").json()["movie"]["restricted"] is True
    users.add("rated", REQUESTER, allowed_certifications=["G", "PG"], content_rules_apply_manual=True)
    r = request(users, "rated", "tv", 1396, seasons=[1])
    assert r.status_code == 403 and "Certification TV-MA" in r.json()["detail"]


def test_tv_seasons(users: Users) -> None:
    users.add("kid", REQUESTER)
    first = request(users, "kid", "tv", 1396, seasons=[1]).json()
    assert [s["season_number"] for s in first["seasons"]] == [1]
    # "all" leaves out specials and what is already requested
    second = request(users, "kid", "tv", 1396, seasons="all").json()
    assert [s["season_number"] for s in second["seasons"]] == [2]
    r = request(users, "kid", "tv", 1396, seasons="all")
    assert r.status_code == 409 and r.json()["detail"] == "No seasons available to request"


def test_tv_approval_monitors_only_the_requested_seasons(users: Users) -> None:
    users.add("kid", REQUESTER)
    body = request(users, "kid", "tv", 1396, seasons=[2]).json()
    admin = users.use("admin")
    admin.post(f"/api/v1/request/{body['id']}/approve", json={})
    settle(admin)
    [series] = admin.get("/api/v1/series").json()
    assert {s["season_number"]: s["monitored"] for s in series["seasons"]} == {0: False, 1: False, 2: True}
    detail = admin.get(f"/api/v1/series/{series['id']}").json()
    assert {e["monitored"] for e in detail["episodes"] if e["season_number"] == 2} == {True}
    assert {e["monitored"] for e in detail["episodes"] if e["season_number"] == 1} == {False}


def test_title_page_and_discover(users: Users, fake_tmdb: FakeTmdb) -> None:
    from datetime import UTC, datetime, timedelta

    users.add("kid", REQUESTER)
    request(users, "kid")
    client = users.use("kid")
    rows = client.get("/api/v1/discover/rows").json()
    assert [r["id"] for r in rows][:2] == ["blockbusters", "movies"]  # Trending was Popular Movies again
    movies = client.get("/api/v1/discover/row/movies").json()["results"]
    heat = next(m for m in movies if m["tmdb_id"] == 949)
    assert (heat["availability"], heat["certification"], heat["imdb_rating"] is None or isinstance(heat["imdb_rating"], float)) == ("requested", "R", True)
    assert [r["id"] for r in rows].index("tv-airing") == [r["id"] for r in rows].index("tv") + 1
    client.get("/api/v1/discover/row/tv-airing")
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/tv")).url.params
    today = datetime.now(UTC).date()
    assert (asked["air_date.gte"], asked["air_date.lte"], asked["with_type"], asked["without_genres"], asked["vote_count.gte"], asked["sort_by"]) == (
        (today - timedelta(days=7)).isoformat(), (today + timedelta(days=7)).isoformat(), "2|4", "10766", "50", "popularity.desc")
    assert asked["first_air_date.gte"] == today.replace(year=today.year - 5, day=1).isoformat()
    trending = client.get("/api/v1/discover/row/trending").json()["results"]
    assert {t["media_type"] for t in trending} == {"movie", "tv"}  # people are left out
    assert client.get("/api/v1/discover/row/studio").status_code == 422
    assert [g["name"] for g in client.get("/api/v1/discover/tiles/genre?media_type=tv").json()] == ["Action", "Drama"]
    studios = {s["name"]: (s["logo_path"], s["dark_logo_path"], s["dark_lift"]) for s in client.get("/api/v1/discover/tiles/studio").json()}
    assert studios["A24"] == ("/1ZXsGaFPgrgS6ZZGS37AqD5uU12.png", "/4RtX0UFtKeaEoTggOEQVaFi0dZY.png", False)  # its white logo
    assert studios["Pixar"] == ("/1TjvGVDMYsj6JBxOAkUHpPEwLf7.png", "/1TjvGVDMYsj6JBxOAkUHpPEwLf7.png", True)  # black only
    page = client.get("/api/v1/discover/title/movie/949").json()
    info = page["media_info"]
    assert info["availability"] == "requested" and len(info["requests"]) == 1 and info["library_id"] is None
    show = client.get("/api/v1/discover/title/tv/1396").json()
    assert show["media_info"]["requests"] == [] and [s["season_number"] for s in show["seasons"]] == [0, 1, 2]


def test_discover_leaves_out_titles_in_the_library(users: Users) -> None:
    """Mastarr: Discover is for finding what you don't have, so its rows leave out the library's titles (and Plex's)."""
    users.add("kid", REQUESTER)
    body = request(users, "kid").json()

    def shown() -> set[tuple[str, int]]:
        trending = users.use("kid").get("/api/v1/discover/row/trending").json()["results"]
        return {(t["media_type"], t["tmdb_id"]) for t in trending} & {("movie", 949), ("tv", 1396)}

    assert shown() == {("movie", 949), ("tv", 1396)}  # requested isn't in the library yet
    admin = users.use("admin")
    admin.post(f"/api/v1/request/{body['id']}/approve", json={})
    settle(admin)
    assert shown() == {("tv", 1396)}
    # an approved request is "processing" on the media server; the card's mark is the library's: nothing downloading
    from mastarr.db import session_scope
    from mastarr.metadata import discover

    with session_scope() as db:
        heat = discover.media_info(db, [("movie", 949)])[("movie", 949)]
    assert (heat["status"], heat["library_state"]) == ("processing", "missing")


def test_blockbusters_are_out_to_download_with_great_reviews(users: Users, fake_tmdb: FakeTmdb) -> None:
    """Mastarr: Discover's Blockbusters row asks TMDB for digital and disc releases of the last few months with great
    reviews, and never bills a movie that's only in cinemas (the owner's rule) or one you have."""
    from datetime import UTC, datetime, timedelta

    opened = (datetime.now(UTC).date() - timedelta(days=12)).isoformat()
    in_cinemas = {**HEAT, "id": 5001, "title": "Big New Film", "release_date": opened, "vote_average": 7.8, "vote_count": 640, "imdb_id": "tt5001",
                  "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [{"certification": "PG-13", "type": 3, "release_date": f"{opened}T00:00:00.000Z"}]}]}}  # fmt: skip
    fake_tmdb.movies[5001] = in_cinemas  # HEAT (949) is long out on disc
    users.add("kid", REQUESTER)
    client = users.use("kid")
    rows = {r["id"]: r for r in client.get("/api/v1/discover/rows").json()}
    assert rows["blockbusters"]["in_cinemas"] is False
    results = client.get("/api/v1/discover/row/blockbusters").json()["results"]
    assert [(r["tmdb_id"], r["released"]) for r in results] == [(949, True)]  # the film only in cinemas isn't billed
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/movie")).url.params
    assert (asked["with_release_type"], asked["release_date.lte"], asked["vote_average.gte"], asked["sort_by"], asked["region"]) == (
        "4|5", datetime.now(UTC).date().isoformat(), "7.0", "popularity.desc", "US")

    # once Heat is in the library, it isn't billed either
    admin = users.use("admin")
    profile = next(p["id"] for p in admin.get("/api/v1/qualityprofile").json() if p["media_type"] == "movie")
    root = admin.get("/api/v1/rootfolder?media_type=movie").json()[0]["path"]
    added = admin.post("/api/v1/movie", json={"tmdb_id": 949, "quality_profile_id": profile, "root_folder_path": root, "monitored": True, "minimum_availability": "released", "tags": []})
    assert added.status_code == 201, added.text
    settle(admin)
    assert users.use("kid").get("/api/v1/discover/row/blockbusters").json()["results"] == []


def test_pending_requests_show_on_the_calendar(users: Users) -> None:
    """Spec: the calendar shows "requested but pending" titles, each user their own and request managers everyone's."""
    viewer = int(Permission.REQUEST_MOVIE | Permission.VIEW_CALENDAR)
    users.add("kid", viewer)
    users.add("other", viewer)
    assert request(users, "kid").status_code == 201
    window = {"start": "1995-12-01", "end": "1996-12-31"}

    events = users.use("kid").get("/api/v1/calendar", params=window).json()
    assert {(e["release_type"], e["start"], e["requested"]) for e in events} == {("cinemas", "1995-12-15", True), ("physical", "1996-06-04", True)}
    assert all(e["movie_id"] is None and e["tmdb_id"] == 949 for e in events)
    assert users.use("other").get("/api/v1/calendar", params=window).json() == []
    assert len(users.use("admin").get("/api/v1/calendar", params=window).json()) == 2


def test_finished_requests_leave_the_page_after_a_week(users: Users) -> None:
    from datetime import timedelta

    from mastarr.db import utcnow
    from mastarr.models.request import MediaRequestRow, MediaRequestStatus

    def finish(request_id: int, status: MediaRequestStatus | None, days_ago: int) -> None:
        with session_scope() as db:
            row = db.get(MediaRequestRow, request_id)
            row.status = status if status is not None else row.status
            row.updated_at = utcnow() - timedelta(days=days_ago)

    def shown() -> list[int]:
        return [r["id"] for r in users.use("admin").get("/api/v1/request").json()["records"]]

    users.add("kid", REQUESTER)
    declined = request(users, "kid").json()["id"]
    users.use("admin").post(f"/api/v1/request/{declined}/decline")
    waiting = request(users, "kid").json()["id"]
    finish(declined, None, 6)
    finish(waiting, None, 30)  # still waiting for approval: stays however old
    assert shown() == [waiting, declined]
    finish(declined, None, 8)
    assert shown() == [waiting]
    finish(waiting, MediaRequestStatus.COMPLETED, 8)
    assert shown() == []
    counts = users.use("admin").get("/api/v1/request/count").json()
    assert counts["total"] == 0 and counts["declined"] == 0 and counts["available"] == 0


def test_popular_rows_ask_for_well_reviewed_titles(users: Users, fake_tmdb: FakeTmdb) -> None:
    """Popular Movies and Popular Series: TMDB's most popular, the well reviewed only (what you have is left out)."""
    client = users.use("admin")
    client.get("/api/v1/discover/row/movies")
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/movie")).url.params
    assert (asked["sort_by"], asked["vote_average.gte"], asked["vote_count.gte"]) == ("popularity.desc", "6.8", "400")
    client.get("/api/v1/discover/row/tv")
    asked = next(r for r in reversed(fake_tmdb.requests) if r.url.path.endswith("/discover/tv")).url.params
    assert (asked["vote_average.gte"], asked["vote_count.gte"]) == ("7.2", "150")


def test_discover_prepared_ahead_opens_without_asking_tmdb(users: Users, fake_tmdb: FakeTmdb, monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings > Schedules' Prepare Discover: the rows are fetched ahead, and opening Discover reads what it kept."""
    import time

    from mastarr.core.config import get_env

    monkeypatch.setenv("MASTARR_DISCOVER_PREFETCH", "true")
    get_env.cache_clear()
    client = users.use("admin")
    assert client.post("/api/v1/system/tasks/prepare_discover/run").status_code == 202
    deadline = time.monotonic() + 20
    while True:
        task = next(t for t in client.get("/api/v1/system/tasks").json() if t["name"] == "prepare_discover")
        if task["last_execution"] and not task["running"]:
            break
        assert time.monotonic() < deadline, task
        time.sleep(0.05)
    assert task["last_status"] == "success", task
    asked = len(fake_tmdb.requests)
    assert any(r.url.path.endswith("/discover/movie") for r in fake_tmdb.requests)
    for kind in ("movies", "tv", "tv-airing", "movies-upcoming"):
        assert client.get(f"/api/v1/discover/row/{kind}").status_code == 200
    assert fake_tmdb.requests[asked:] == []
