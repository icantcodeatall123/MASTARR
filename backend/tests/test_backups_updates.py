"""System > Backups (download, keep, restore) and System > Updates (the update check)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import __version__, backups, updates
from mastarr.core.config import get_env
from mastarr.db import get_engine, session_scope
from mastarr.models import Notification


@pytest.fixture(autouse=True)
def _no_restart(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    stops: list[bool] = []
    monkeypatch.setattr(backups, "_stop", lambda: stops.append(True))
    monkeypatch.setattr(backups, "restart", lambda delay=0: stops.append(True))
    return stops


# -- backups -------------------------------------------------------------------------------------------------------


def test_download_keeps_a_copy_and_lists_it(admin_client: TestClient) -> None:
    r = admin_client.get("/api/v1/system/backups/download")
    assert r.status_code == 200 and r.content.startswith(backups.SQLITE_HEADER)
    assert "attachment" in r.headers["content-disposition"]
    listing = admin_client.get("/api/v1/system/backups").json()
    assert [b["kind"] for b in listing["backups"]] == ["manual"]
    name = listing["backups"][0]["name"]
    assert admin_client.get(f"/api/v1/system/backups/{name}/download").content.startswith(backups.SQLITE_HEADER)
    assert admin_client.get("/api/v1/system/backups/..%2Fmastarr.db/download").status_code == 404
    assert admin_client.delete(f"/api/v1/system/backups/{name}").json()["backups"] == []


def test_only_admins(client: TestClient) -> None:
    assert client.get("/api/v1/system/backups").status_code == 401


def test_restore_checks_the_file(admin_client: TestClient, _no_restart: list[bool]) -> None:
    r = admin_client.post("/api/v1/system/backups/restore", content=b"hello", headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 400 and "not an SQLite database" in r.json()["detail"]
    other = get_env().config_dir / "other.db"
    with closing(sqlite3.connect(other)) as conn:
        conn.execute("CREATE TABLE things (id INTEGER)")
        conn.commit()
    r = admin_client.post("/api/v1/system/backups/restore", content=other.read_bytes(), headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 400 and r.json()["detail"].startswith("That isn't a Mastarr backup")
    assert not backups.staged() and _no_restart == []


def test_a_backup_from_a_newer_mastarr_is_refused(admin_client: TestClient) -> None:
    path = backups.create()
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("UPDATE alembic_version SET version_num = '9999_future'")
        conn.commit()
    r = admin_client.post(f"/api/v1/system/backups/{path.name}/restore")
    assert r.status_code == 400 and "newer Mastarr" in r.json()["detail"]


def test_restore_stages_then_swaps_at_start(admin_client: TestClient, _no_restart: list[bool]) -> None:
    path = backups.create()
    # the live database changes after the backup
    with session_scope() as db:
        db.add(Notification(user_id=1, kind="test", title="after the backup"))
    r = admin_client.post("/api/v1/system/backups/restore", content=path.read_bytes(), headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200 and r.json()["restarting"] and _no_restart == [True]
    assert backups.staged() and admin_client.get("/api/v1/system/backups").json()["restore_pending"]
    # at the next start, before anything opens the database (here: let go of the test app's connections)
    get_engine().dispose()
    message = backups.apply_staged()
    assert message is not None and message.startswith("Restored the database from a backup")
    assert not backups.staged()
    env = get_env()
    with closing(sqlite3.connect(env.db_path)) as conn:
        assert conn.execute("SELECT count(*) FROM notifications WHERE title = 'after the backup'").fetchone()[0] == 0
    kept = [b for b in backups.listing() if b["kind"] == "before a restore"]
    assert len(kept) == 1
    with closing(sqlite3.connect(env.backups_dir / kept[0]["name"])) as conn:
        assert conn.execute("SELECT count(*) FROM notifications WHERE title = 'after the backup'").fetchone()[0] == 1


def test_a_staged_restore_can_be_called_off(admin_client: TestClient) -> None:
    path = backups.create()
    admin_client.post(f"/api/v1/system/backups/{path.name}/restore")
    assert backups.staged()
    assert admin_client.delete("/api/v1/system/backups/restore").status_code == 204
    assert not backups.staged() and backups.apply_staged() is None


# -- updates -------------------------------------------------------------------------------------------------------


def test_versions() -> None:
    assert updates.newer("0.2.0", "0.1.0") and updates.newer("v1.0", "0.9.9") and updates.newer("0.1.1", "0.1.0")
    assert not updates.newer("0.1.0", "0.1.0") and not updates.newer("0.2.0-beta.1", "0.2.0")
    assert updates.newer("0.2.0", "0.2.0-beta.1")
    assert updates.parse_version("not a version") is None
    assert updates.newer("5.14.0.9383", "0.2.0") and updates.newer("1.2.3.5", "1.2.3.4")  # a build number is a release
    assert updates.parse_version("1.0rc1") == (1, 0, 0, 0, 0, "rc1")


def test_repository_names() -> None:
    assert updates.repository("https://github.com/someone/mastarr.git") == "someone/mastarr"
    assert updates.repository(" someone/mastarr ") == "someone/mastarr"
    assert updates.repository("") == ""
    with pytest.raises(updates.UpdateError):
        updates.repository("not a repo at all")


def _github(releases: list[dict[str, Any]], status: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/repos/someone/mastarr/releases"
        assert request.headers["user-agent"] == f"Mastarr/{__version__}"
        return httpx.Response(status, json=releases if status == 200 else {"message": "Not Found"})

    return httpx.MockTransport(handler)


RELEASES = [
    {"tag_name": "v9.0.0-rc.1", "name": "9.0 RC", "prerelease": True, "draft": False, "html_url": "https://github.com/someone/mastarr/releases/tag/v9.0.0-rc.1"},
    {"tag_name": "v8.1.0", "name": "Mastarr 8.1", "prerelease": False, "draft": False, "html_url": "https://github.com/someone/mastarr/releases/tag/v8.1.0", "body": "Better things", "published_at": "2026-10-20T10:00:00Z"},
    {"tag_name": "v8.0.0", "name": "Mastarr 8.0", "prerelease": False, "draft": False, "html_url": "x"},
    {"tag_name": "v99.0.0", "name": "draft", "prerelease": False, "draft": True, "html_url": "x"},
]


def _update_alerts() -> list[str]:
    with session_scope() as db:
        return [n.title for n in db.query(Notification).filter_by(kind="updates").order_by(Notification.id)]


def test_update_check_finds_the_newest_release_and_alerts_once(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert admin_client.get("/api/v1/system/updates").json()["repository"] == ""
    monkeypatch.setattr(updates, "transport", _github(RELEASES))
    status = admin_client.put("/api/v1/system/updates", json={"repository": "github.com/someone/mastarr"}).json()
    assert status["repository"] == "someone/mastarr"
    assert (status["latest"], status["latest_name"], status["update_available"]) == ("8.1.0", "Mastarr 8.1", True)
    assert status["latest_notes"] == "Better things" and status["error"] is None
    assert _update_alerts() == ["Mastarr 8.1.0 is out"]
    admin_client.post("/api/v1/system/updates/check")
    assert _update_alerts() == ["Mastarr 8.1.0 is out"]  # once per version
    status = admin_client.put("/api/v1/system/updates", json={"repository": "someone/mastarr", "prereleases": True}).json()
    assert status["latest"] == "9.0.0-rc.1"


def test_update_check_without_newer_releases(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github([{"tag_name": f"v{__version__}", "draft": False, "prerelease": False}]))
    status = admin_client.put("/api/v1/system/updates", json={"repository": "someone/mastarr"}).json()
    assert status["latest"] == __version__ and not status["update_available"] and _update_alerts() == []


def test_update_check_errors_are_kept(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github([], status=404))
    status = admin_client.put("/api/v1/system/updates", json={"repository": "someone/mastarr"}).json()
    assert status["error"] == "GitHub has no repository someone/mastarr (or it's private)"
    assert admin_client.put("/api/v1/system/updates", json={"repository": "nope nope"}).status_code == 400


def test_no_repository_no_request(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request without a repository")

    monkeypatch.setattr(updates, "transport", httpx.MockTransport(fail))
    assert admin_client.post("/api/v1/system/updates/check").json()["checked_at"] is None


def test_staged_restore_survives_without_db(tmp_path: Path) -> None:
    """apply_staged with nothing staged does nothing."""
    assert backups.apply_staged() is None
