"""Dashboard link (`mastarr.dashboardlink`): Mastarr calls out to the dashboard's Supabase every minute, publishes the
library when it changed, takes queued adds, adds them through the movie and series services and reports back.
Supabase is faked with httpx.MockTransport."""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import dashboardlink, settings
from mastarr.db import session_scope
from mastarr.models import MovieRow, QualityProfileRow
from mastarr.settings.sections import DashboardLinkSettings

from .conftest import profile_id
from .test_api import add_heat, api, fakes, settle  # noqa: F401 (fixtures)

URL = "https://supabase.example.test"
ANON = "anon-key-SECRET-1234567890"
ROW_ID = "6f1c2d3e-4b5a-4c6d-8e7f-0123456789ab"


def make_token(days: float = 365, marker: str = "SECRET-TOKEN") -> str:
    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).rstrip(b"=").decode()

    exp = int((datetime.now(UTC) + timedelta(days=days)).timestamp())
    return f"{part({'alg': 'HS256'})}.{part({'role': 'mastarr_sync', 'exp': exp, 'n': marker})}.c2lnbmF0dXJl"


TOKEN = make_token()


class FakeSupabase:
    """The four functions: what Mastarr called, rows to hand out, and a status to answer with instead."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.rows: list[dict[str, Any]] = []
        self.keep_rows = False  # hand the same rows out again (a lease that ran out)
        self.status = 200
        self.finished: list[dict[str, Any]] = []
        self.headers: list[httpx.Headers] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        function = request.url.path.rsplit("/", 1)[-1]
        body = json.loads(request.content or b"{}")
        self.calls.append((function, body))
        self.headers.append(request.headers)
        if self.status != 200:
            return httpx.Response(self.status, json={"message": "nope"})
        if function == "mastarr_take_adds":
            rows = list(self.rows)
            if not self.keep_rows:
                self.rows.clear()
            return httpx.Response(200, json=rows)
        if function == "mastarr_finish_add":
            self.finished.append(body)
        return httpx.Response(204)

    def named(self, function: str) -> list[dict[str, Any]]:
        return [b for f, b in self.calls if f == function]


@pytest.fixture
def supabase() -> Iterator[FakeSupabase]:
    fake = FakeSupabase()
    dashboardlink.transport = httpx.MockTransport(fake)
    dashboardlink.reset()
    yield fake
    dashboardlink.transport = None
    dashboardlink.reset()


def link(token: str = TOKEN, enabled: bool = True) -> None:
    with session_scope() as db:
        settings.save(db, DashboardLinkSettings(enabled=enabled, supabase_url=URL, anon_key=ANON, sync_token=token))


def run(client: TestClient) -> None:
    """Run the task once in the app's loop and wait for it."""

    def task() -> dict[str, Any]:
        return next(t for t in client.get("/api/v1/system/tasks").json() if t["name"] == dashboardlink.TASK)

    before = task()["last_execution"]
    assert client.post(f"/api/v1/system/tasks/{dashboardlink.TASK}/run").status_code in (200, 202)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        now = task()
        if not now["running"] and now["last_execution"] != before:
            settle(client)
            return
        time.sleep(0.05)
    raise AssertionError("The dashboard link task didn't finish")


def movie_count() -> int:
    with session_scope() as db:
        return db.query(MovieRow).count()


def tv_profile() -> int:
    with session_scope() as db:
        return db.query(QualityProfileRow).filter_by(media_type="tv").order_by(QualityProfileRow.id).first().id


def test_pushes_both_libraries_once_then_only_takes(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    run(api)
    pushes = supabase.named("mastarr_push_library")
    assert sorted(p["media_type"] for p in pushes) == ["movie", "tv"]
    movie = next(p for p in pushes if p["media_type"] == "movie")
    assert movie["tmdb_ids"] == [] and set(movie) == {"media_type", "tmdb_ids", "profiles", "default_profile_id"}
    assert all(set(p) == {"id", "name"} for p in movie["profiles"])
    assert movie["default_profile_id"] == movie["profiles"][0]["id"]
    headers = supabase.headers[0]
    assert (headers["apikey"], headers["authorization"], headers["content-profile"]) == (ANON, f"Bearer {TOKEN}", "dashboard")

    supabase.calls.clear()
    run(api)
    assert [f for f, _ in supabase.calls] == ["mastarr_take_adds"]  # one call a minute at idle


def test_an_add_in_mastarr_is_pushed(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    run(api)
    add_heat(api)
    supabase.calls.clear()
    run(api)
    [push] = supabase.named("mastarr_push_library")
    assert push["media_type"] == "movie" and push["tmdb_ids"] == [949]


def test_take_add_finish(api: TestClient, supabase: FakeSupabase, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    link()
    supabase.rows = [{"id": ROW_ID, "media_type": "movie", "tmdb_id": 949, "profile_id": profile_id("Any")}]
    with caplog.at_level(logging.INFO, logger="mastarr.dashboardlink"):
        run(api)
    assert supabase.finished == [{"id": ROW_ID, "ok": True, "error": None}]
    movie = api.get("/api/v1/movie?tmdb_id=949").json()[0]
    assert (movie["monitored"], movie["minimum_availability"], movie["quality_profile_id"]) == (True, "released", profile_id("Any"))
    assert "Dashboard link: movie 949 added" in caplog.text


def test_a_title_already_in_the_library_is_left_alone(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    heat = add_heat(api, quality_profile_id=profile_id("HD-1080p"))
    link()
    supabase.rows = [{"id": ROW_ID, "media_type": "movie", "tmdb_id": 949, "profile_id": profile_id("Any")}]
    run(api)
    assert supabase.finished == [{"id": ROW_ID, "ok": True, "error": None}]
    assert movie_count() == 1
    assert api.get(f"/api/v1/movie/{heat['id']}").json()["quality_profile_id"] == profile_id("HD-1080p")


def test_a_wrong_profile_and_malformed_rows_fail(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    wrong, bad_id, bad_type = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333"
    supabase.rows = [
        {"id": wrong, "media_type": "movie", "tmdb_id": 949, "profile_id": tv_profile()},
        {"id": bad_id, "media_type": "movie", "tmdb_id": "949; drop table", "profile_id": profile_id("Any")},
        {"id": bad_type, "media_type": "music", "tmdb_id": 949, "profile_id": 1},
        {"id": "not-a-uuid", "media_type": "movie", "tmdb_id": 949, "profile_id": 1},
        "nonsense",
    ]
    run(api)
    finished = {f["id"]: f for f in supabase.finished}
    assert set(finished) == {wrong, bad_id, bad_type}  # nothing to report back to without a valid id
    assert finished[wrong] == {"id": wrong, "ok": False, "error": f"Quality profile {tv_profile()} is not a movie profile"}
    assert finished[bad_id]["ok"] is False and "TMDB id" in finished[bad_id]["error"]
    assert finished[bad_type]["ok"] is False and "movie or tv" in finished[bad_type]["error"]
    assert all(len(f["error"]) < 200 for f in finished.values())
    assert movie_count() == 0


def test_the_same_row_taken_twice_adds_once(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    supabase.keep_rows = True
    supabase.rows = [{"id": ROW_ID, "media_type": "movie", "tmdb_id": 949, "profile_id": profile_id("Any")}]
    run(api)
    run(api)
    assert movie_count() == 1
    assert supabase.finished == [{"id": ROW_ID, "ok": True, "error": None}] * 2


def test_a_rejected_token_stops_the_link_and_warns(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    supabase.status = 401
    run(api)
    assert len(supabase.calls) == 1
    assert any(h["message"] == "Dashboard link: token rejected" for h in api.get("/api/v1/system/health").json())
    assert api.get("/api/v1/dashboard-link/status").json()["state"] == "rejected"

    supabase.calls.clear()
    run(api)
    assert supabase.calls == []  # no calls until the settings change

    supabase.status = 200
    link(make_token(marker="NEW-TOKEN"))
    run(api)
    assert supabase.named("mastarr_take_adds")
    assert not any(h["message"] == "Dashboard link: token rejected" for h in api.post("/api/v1/system/health/check").json())


def test_server_errors_back_off(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link()
    supabase.status = 503
    run(api)
    assert len(supabase.calls) == 1
    status = api.get("/api/v1/dashboard-link/status").json()
    assert status["state"] == "backing_off" and 50 <= status["retry_in"] <= 60 and status["last_error"] == "Supabase answered 503 to mastarr_push_library"
    run(api)
    assert len(supabase.calls) == 1  # backing off: nothing called
    assert [dashboardlink._backoff_minutes(n) for n in range(1, 7)] == [1, 2, 4, 8, 10, 10]

    supabase.status = 200
    dashboardlink.state.retry_at = 0.0
    run(api)
    assert api.get("/api/v1/dashboard-link/status").json()["state"] == "connected"


def test_the_secrets_never_reach_the_logs(api: TestClient, supabase: FakeSupabase, caplog: pytest.LogCaptureFixture) -> None:  # noqa: F811
    link()
    supabase.rows = [{"id": ROW_ID, "media_type": "movie", "tmdb_id": 949, "profile_id": profile_id("Any")}]
    with caplog.at_level(logging.DEBUG):
        run(api)
        supabase.status = 503
        dashboardlink.state.generation = None
        dashboardlink.state.pushed.clear()
        run(api)
        dashboardlink.state.retry_at = 0.0
        supabase.status = 401
        run(api)
        test = api.post("/api/v1/dashboard-link/test", json={})
    assert test.status_code == 502 and test.json()["detail"] == "Supabase rejected the sync token (401)"
    shown = json.dumps(api.get("/api/v1/settings/dashboard_link").json())
    for secret in (ANON, TOKEN, "SECRET-TOKEN"):
        assert secret not in caplog.text
        assert secret not in shown
        assert secret not in test.text


def test_settings_test_button_and_token_expiry(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    soon = make_token(days=10)
    link(soon)
    r = api.post("/api/v1/dashboard-link/test", json={"anon_key": "********", "sync_token": "********"})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert supabase.named("mastarr_ping") == [{}]
    expires = dashboardlink.token_expiry(soon)
    assert expires is not None and api.get("/api/v1/dashboard-link/status").json()["token_expires"] == expires.isoformat()
    warnings = [h["message"] for h in api.post("/api/v1/system/health/check").json()]
    assert f"Dashboard link: the sync token expires on {expires:%Y-%m-%d}" in warnings

    assert api.post("/api/v1/dashboard-link/test", json={"supabase_url": "http://plain.example"}).json()["detail"] == "The Supabase URL must be an https:// address"
    supabase.status = 500
    assert api.post("/api/v1/dashboard-link/test", json={}).json()["detail"] == "Supabase answered 500 to mastarr_ping"


def test_switched_off_does_nothing(api: TestClient, supabase: FakeSupabase) -> None:  # noqa: F811
    link(enabled=False)
    run(api)
    assert supabase.calls == []
