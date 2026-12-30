"""End-to-end API tests for the phase 1 scaffold: setup, auth, users, settings, tags, tasks."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.auth.permissions import Permission
from mastarr.db import session_scope
from mastarr.models import User


def test_first_run_setup(client: TestClient) -> None:
    status = client.get("/api/v1/auth/status").json()
    assert status["setup_required"] is True
    assert status["authenticated"] is False

    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "correct-horse"})
    assert r.status_code == 201
    assert r.json()["is_admin"] is True

    status = client.get("/api/v1/auth/status").json()
    assert status["setup_required"] is False
    assert status["authenticated"] is True

    # Setup only works once
    r = client.post("/api/v1/auth/setup", json={"username": "other", "password": "correct-horse"})
    assert r.status_code == 409


def test_setup_rejects_short_password(client: TestClient) -> None:
    r = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "short"})
    assert r.status_code == 422


def test_login_logout(admin_client: TestClient) -> None:
    admin_client.post("/api/v1/auth/logout")
    assert admin_client.get("/api/v1/auth/me").status_code == 401

    bad = admin_client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"})
    assert bad.status_code == 401

    ok = admin_client.post("/api/v1/auth/login", json={"username": "ADMIN", "password": "correct-horse"})
    assert ok.status_code == 200
    assert admin_client.get("/api/v1/auth/me").json()["username"] == "admin"


def test_change_password(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/auth/me/password", json={"current_password": "nope", "new_password": "another-pass"})
    assert r.status_code == 400
    r = admin_client.post("/api/v1/auth/me/password", json={"current_password": "correct-horse", "new_password": "another-pass"})
    assert r.status_code == 200
    admin_client.post("/api/v1/auth/logout")
    assert admin_client.post("/api/v1/auth/login", json={"username": "admin", "password": "another-pass"}).status_code == 200


def test_api_key_auth(admin_client: TestClient) -> None:
    key = admin_client.get("/api/v1/settings/general/api-key").json()["api_key"]
    assert len(key) == 32
    admin_client.post("/api/v1/auth/logout")
    admin_client.cookies.clear()

    assert admin_client.get("/api/v1/system/status").status_code == 401
    assert admin_client.get("/api/v1/system/status", headers={"X-Api-Key": key}).status_code == 200
    assert admin_client.get(f"/api/v1/system/status?apikey={key}").status_code == 200
    assert admin_client.get("/api/v1/system/status", headers={"X-Api-Key": "wrong"}).status_code == 401
    # The API key can't be read back with the API key itself
    assert admin_client.get("/api/v1/settings/general/api-key", headers={"X-Api-Key": key}).status_code == 403


def test_api_key_masked_in_settings(admin_client: TestClient) -> None:
    general = admin_client.get("/api/v1/settings/general").json()
    assert general["values"]["api_key"] == "********"


def test_secret_encrypted_at_rest_and_masked(admin_client: TestClient, config_dir: Path) -> None:
    r = admin_client.put("/api/v1/settings/metadata", json={"tmdb_api_key": "super-secret-tmdb", "certification_country": "GB"})
    assert r.status_code == 200
    assert r.json()["values"]["tmdb_api_key"] == "********"

    with sqlite3.connect(config_dir / "mastarr.db") as conn:
        raw = conn.execute("SELECT value FROM settings WHERE key='metadata'").fetchone()[0]
    assert "super-secret-tmdb" not in raw
    assert "enc:v1:" in raw

    # Sending the mask back keeps the stored value
    admin_client.put("/api/v1/settings/metadata", json={"tmdb_api_key": "********", "certification_country": "US"})
    from mastarr import settings
    from mastarr.settings.sections import MetadataSettings

    with session_scope() as db:
        stored = settings.get(db, MetadataSettings)
    assert stored.tmdb_api_key == "super-secret-tmdb"
    assert stored.certification_country == "US"


def test_first_save_of_a_section_from_two_sessions(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Two tasks saving a section that doesn't exist yet (the Plex client id on a fresh database) both succeed."""
    from mastarr import settings
    from mastarr.models import Setting
    from mastarr.settings.sections import MetadataSettings, PlexSettings

    with session_scope() as db:
        assert settings.get(db, PlexSettings).client_id  # created at startup, before any task runs
        db.query(Setting).filter_by(key="metadata").delete()
    with session_scope() as first:
        real_get = first.get

        def get_then_race(entity: Any, ident: Any, **kwargs: Any) -> Any:
            row = real_get(entity, ident, **kwargs)
            if entity is Setting and row is None:
                with session_scope() as second:  # another task saves the section right after this read
                    settings.save(second, MetadataSettings(certification_country="GB"))
            return row

        monkeypatch.setattr(first, "get", get_then_race)
        settings.save(first, MetadataSettings(certification_country="DE"))
        monkeypatch.undo()
        assert settings.get(first, MetadataSettings).certification_country == "DE"
    with session_scope() as db:
        assert settings.get(db, MetadataSettings).certification_country == "DE"


def test_settings_validation(admin_client: TestClient) -> None:
    r = admin_client.put("/api/v1/settings/metadata", json={"certification_country": "USA"})
    assert r.status_code == 422
    assert admin_client.get("/api/v1/settings/nope").status_code == 404


def _add_plex_user(permissions: int) -> int:
    with session_scope() as db:
        user = User(user_type="plex", plex_id=1234, plex_username="kid", permissions=permissions)
        db.add(user)
        db.flush()
        return user.id


def test_users_and_last_admin_protection(admin_client: TestClient) -> None:
    users = admin_client.get("/api/v1/users").json()
    assert len(users) == 1
    admin_id = users[0]["id"]

    r = admin_client.put(f"/api/v1/users/{admin_id}", json={"permissions": int(Permission.REQUEST_MOVIE)})
    assert r.status_code == 400
    assert admin_client.delete(f"/api/v1/users/{admin_id}").status_code == 400

    kid = _add_plex_user(int(Permission.REQUEST_MOVIE))
    r = admin_client.put(
        f"/api/v1/users/{kid}",
        json={"allowed_certifications": ["g", " PG ", "g"], "min_imdb_rating": 6.5, "movie_quota_limit": 3, "movie_quota_days": 7},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["allowed_certifications"] == ["G", "PG"]
    assert body["min_imdb_rating"] == 6.5
    assert body["plex_linked"] is True
    assert "plex_token" not in body

    assert admin_client.delete(f"/api/v1/users/{kid}").status_code == 200


def test_only_admins_sign_in(admin_client: TestClient) -> None:
    """Mastarr is the server owner's: someone else's session (from before) is ignored, and they can't sign in."""
    from fastapi import Response

    from mastarr.auth.deps import create_session
    from mastarr.core.security import hash_password

    kid = _add_plex_user(int(Permission.REQUEST_MOVIE | Permission.REQUEST_TV))
    response = Response()
    with session_scope() as db:
        user = db.get(User, kid)
        user.username, user.password_hash = "kid", hash_password("kid-password")
        create_session(db, user, response, "pytest")
    cookie = response.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    admin_client.cookies.set("mastarr_session", cookie)
    assert admin_client.get("/api/v1/auth/me").status_code == 401
    assert admin_client.get("/api/v1/tags").status_code == 401
    assert admin_client.get("/api/v1/auth/status").json()["authenticated"] is False
    admin_client.cookies.clear()
    assert admin_client.post("/api/v1/auth/login", json={"username": "kid", "password": "kid-password"}).status_code == 401
    assert admin_client.post("/api/v1/auth/plex").status_code in (404, 405)
    assert admin_client.post("/api/v1/auth/jellyfin", json={"username": "kid", "password": "x"}).status_code in (404, 405)


def test_tags(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/tags", json={"label": "Kids-4K"})
    assert r.status_code == 201
    assert r.json()["label"] == "kids-4k"
    assert admin_client.post("/api/v1/tags", json={"label": "kids-4k"}).status_code == 409
    assert admin_client.post("/api/v1/tags", json={"label": "bad label!"}).status_code == 422
    tag_id = r.json()["id"]
    assert admin_client.put(f"/api/v1/tags/{tag_id}", json={"label": "family"}).json()["label"] == "family"
    assert admin_client.delete(f"/api/v1/tags/{tag_id}").status_code == 200
    assert admin_client.get("/api/v1/tags").json() == []


def test_changes_are_committed_before_the_response_is_sent(admin_client: TestClient) -> None:
    """A client acting on a 2xx must find the change saved. FastAPI's default closes a yield dependency only after the
    response went out, so the UI's next request (or a fresh login's first one) could miss the commit."""
    from mastarr.models import Tag

    seen: dict[str, Any] = {}
    cookie = "; ".join(f"{k}={v}" for k, v in admin_client.cookies.items())

    async def post_tag() -> None:
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
            "path": "/api/v1/tags", "raw_path": b"/api/v1/tags", "query_string": b"", "root_path": "",
            "headers": [(b"host", b"testserver"), (b"content-type", b"application/json"), (b"cookie", cookie.encode())],
            "client": ("127.0.0.1", 50000), "server": ("testserver", 80),
        }  # fmt: skip
        messages = [{"type": "http.request", "body": b'{"label": "committed"}', "more_body": False}]

        async def receive() -> dict[str, Any]:
            return messages.pop() if messages else {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                seen["status"] = message["status"]
                with session_scope() as db:
                    seen["saved"] = db.query(Tag).filter_by(label="committed").count() == 1

        await admin_client.app(scope, receive, send)

    assert admin_client.portal is not None
    admin_client.portal.call(post_tag)
    assert seen == {"status": 201, "saved": True}


def test_tasks_run_now(admin_client: TestClient, config_dir: Path) -> None:
    names = {t["name"] for t in admin_client.get("/api/v1/system/tasks").json()}
    assert {"housekeeping", "backup", "check_health"} <= names

    assert admin_client.post("/api/v1/system/tasks/backup/run").status_code == 202
    assert admin_client.post("/api/v1/system/tasks/nope/run").status_code == 404
    deadline = time.time() + 10
    while time.time() < deadline:
        backup = next(t for t in admin_client.get("/api/v1/system/tasks").json() if t["name"] == "backup")
        if backup["last_status"]:
            break
        time.sleep(0.1)
    assert backup["last_status"] == "success"
    assert list((config_dir / "backups").glob("mastarr_backup_*.db"))


def test_health_flags_missing_tmdb_key(admin_client: TestClient) -> None:
    results = admin_client.post("/api/v1/system/health/check").json()
    assert any(r["source"] == "MetadataCheck" for r in results)


def test_logs_are_written_and_cleansed(admin_client: TestClient) -> None:
    import logging

    logging.getLogger("mastarr.test").warning("fetching http://rss.torrentleech.org/mySecretPasskey")
    logs = admin_client.get("/api/v1/system/logs?level=warning&search=torrentleech").json()
    assert logs
    assert "mySecretPasskey" not in logs[0]["message"]


def test_ui_errors_reach_the_log(admin_client: TestClient) -> None:
    body = {"message": "can't access property \"id\", r is undefined", "stack": "Ns@/assets/WantedPages.js:1:11605", "path": "/wanted/missing?media=tv"}
    assert admin_client.post("/api/v1/system/ui-error", json=body).status_code == 204
    logs = admin_client.get("/api/v1/system/logs?level=warning&search=UI error").json()
    assert logs and "/wanted/missing" in logs[0]["message"] and "r is undefined" in logs[0]["message"]


def test_large_responses_are_compressed(admin_client: TestClient) -> None:
    r = admin_client.get("/api/v1/openapi.json", headers={"accept-encoding": "gzip"})
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    small = admin_client.get("/api/v1/system/status", headers={"accept-encoding": "gzip"})
    assert "content-encoding" not in small.headers


async def test_a_task_that_runs_on_start_runs_once(client: TestClient) -> None:
    """run_on_start covers the first interval: the scheduled run comes a full interval later, not 5 seconds later
    (indexer definitions were downloaded twice at every start)."""
    import asyncio
    from datetime import UTC, datetime, timedelta

    from mastarr.scheduler import TaskScheduler

    runs: list[str] = []

    async def work() -> None:
        runs.append("ran")

    tasks = TaskScheduler()
    tasks.register("once_at_start", "Once at start", timedelta(days=1), work, run_on_start=True)
    tasks.register("plain", "Plain", timedelta(days=1), work)
    tasks.start()
    try:
        await asyncio.sleep(0.2)
        assert runs == ["ran"]
        soon = datetime.now(UTC) + timedelta(minutes=1)
        assert tasks._scheduler.get_job("once_at_start").next_run_time > datetime.now(UTC) + timedelta(hours=23)  # type: ignore[union-attr]
        assert tasks._scheduler.get_job("plain").next_run_time < soon  # type: ignore[union-attr]
    finally:
        await tasks.shutdown()
