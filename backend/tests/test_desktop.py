"""The Windows app's side of the server: updates that install themselves, restarts, and moving in from Docker."""

from __future__ import annotations

import hashlib
import json
import socket
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from mastarr import __version__, backups, desktop, dockerimport, updates
from mastarr.core.config import get_env
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import alembic_config, revisions, upgrade_to_head
from mastarr.models import DownloadClientRow, NasShareRow, Notification, RootFolderRow

INSTALLER = b"MZ" + b"installer" * 5000


@pytest.fixture
def app(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Mastarr run by the Windows app; returns what it was told."""
    said: list[dict[str, Any]] = []
    monkeypatch.setattr(get_env(), "desktop", True)
    monkeypatch.setattr(desktop, "build", lambda: {"version": __version__, "repository": "someone/mastarr"})
    monkeypatch.setattr(desktop, "send", lambda event, **data: said.append({"event": event, **data}))
    return said


def _github(body: bytes = INSTALLER, digest: str | None = None, version: str = "9.0.0.7") -> httpx.MockTransport:
    name = f"Mastarr-Setup-{version}.exe"
    asset = {"name": name, "digest": "sha256:" + (digest or hashlib.sha256(INSTALLER).hexdigest()), "browser_download_url": f"https://github.com/dl/{name}"}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/someone/mastarr/releases":
            return httpx.Response(200, json=[{"tag_name": f"v{version}", "name": version, "draft": False, "prerelease": False, "assets": [asset]}])
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": "https://objects.example/file"})
        assert request.url.host == "objects.example"
        return httpx.Response(200, content=body)

    return httpx.MockTransport(handler)


def test_an_update_is_downloaded_and_waits_for_a_restart(app: list[dict[str, Any]], admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github())
    status = admin_client.post("/api/v1/system/updates/check").json()
    assert (status["desktop"], status["ready"], status["error"]) == (True, "9.0.0.7", None)
    assert app == [{"event": "update", "version": "9.0.0.7"}]
    with session_scope() as db:
        assert [n.title for n in db.query(Notification).filter_by(kind="updates")] == ["Mastarr 9.0.0.7 is ready"]
    admin_client.post("/api/v1/system/updates/check")
    assert len(app) == 1  # said once, downloaded once
    assert admin_client.post("/api/v1/system/updates/install").json() == {"version": "9.0.0.7", "restarting": True}
    assert app[-1]["event"] == "install" and Path(app[-1]["path"]).read_bytes() == INSTALLER


def test_a_download_that_does_not_match_its_checksum_is_thrown_away(app: list[dict[str, Any]], admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github(body=b"something else"))
    status = admin_client.post("/api/v1/system/updates/check").json()
    assert status["ready"] is None and "checksum" in status["error"]
    assert app == [] and list(updates.updates_dir().iterdir()) == []
    assert admin_client.post("/api/v1/system/updates/install").status_code == 409


def test_a_file_changed_after_the_download_is_not_run(app: list[dict[str, Any]], admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github())
    admin_client.post("/api/v1/system/updates/check")
    waiting = updates.pending()
    assert waiting is not None
    waiting[1].write_bytes(b"changed")
    assert admin_client.post("/api/v1/system/updates/install").status_code == 409
    assert [e["event"] for e in app] == ["update"] and updates.pending() is None


def test_a_waiting_update_is_installed_at_start_once(app: list[dict[str, Any]], admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not updates.install_at_start()
    monkeypatch.setattr(updates, "transport", _github())
    admin_client.post("/api/v1/system/updates/check")
    assert updates.install_at_start() and app[-1]["event"] == "install"
    assert not updates.install_at_start()  # it didn't take: Mastarr starts as it is


def test_the_app_only_updates_from_its_own_repository(app: list[dict[str, Any]], admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "transport", _github())
    assert admin_client.put("/api/v1/system/updates", json={"repository": "other/app"}).json()["repository"] == "someone/mastarr"


def test_old_installers_are_cleaned_up(app: list[dict[str, Any]]) -> None:
    updates.updates_dir().mkdir()
    for version in ("0.0.1", "99.0.0"):
        (updates.updates_dir() / f"Mastarr-Setup-{version}.exe").touch()
    updates.clean_up()
    assert [p.name for p in updates.updates_dir().iterdir()] == ["Mastarr-Setup-99.0.0.exe"]


def test_docker_does_not_install(admin_client: TestClient) -> None:
    assert admin_client.get("/api/v1/system/updates").json()["desktop"] is False
    assert admin_client.post("/api/v1/system/updates/install").status_code == 409


def test_a_restart_goes_through_the_app(app: list[dict[str, Any]]) -> None:
    backups._stop()
    assert app == [{"event": "restart"}]


def test_messages_are_one_line_each(capsys: pytest.CaptureFixture[str]) -> None:
    desktop.send("ready", port=5656)
    assert capsys.readouterr().out == '@mastarr {"event": "ready", "port": 5656}\n'


def test_revisions_match_alembic(tmp_path: Path) -> None:
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(alembic_config(tmp_path / "x.db"))
    assert list(revisions()) == [r.revision for r in script.walk_revisions()][::-1]


# -- moving in from Docker ------------------------------------------------------------------------------------------


def _container_config(folder: Path) -> None:
    folder.mkdir()
    upgrade_to_head(folder / "mastarr.db")
    engine = init_engine(folder / "mastarr.db")
    client = {"host": "host.docker.internal", "port": 8080}
    with session_scope() as db:
        db.add(RootFolderRow(path="/nas/M/Movies", media_type="movie"))
        db.flush()
        db.add(RootFolderRow(path="/data/TV", media_type="tv"))
        db.add(NasShareRow(letter="M", protocol="smb", host="192.168.1.50", share="media", username="", options="", enabled=True))
        db.add(DownloadClientRow(name="qBittorrent", implementation="QBittorrent", settings=client))
        db.execute(text("insert into settings (key, value, updated_at) values ('schedules', :value, '2026-01-01 00:00:00')"), {"value": json.dumps({"update_check": 86400, "backup": 7200})})
        db.execute(
            text(
                "insert into remote_path_mappings (host, remote_path, local_path) values"
                " ('host.docker.internal', 'M:\\', '/nas/M/'), ('host.docker.internal', 'D:\\Downloads\\', '/nas/M/downloads/')"
            )
        )
    engine.dispose()
    (folder / "posters").mkdir()
    (folder / "posters" / "one.jpg").write_bytes(b"jpg")


@pytest.fixture
def docker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    source = tmp_path / "container"
    _container_config(source)
    calls: list[str] = []
    info = {
        "Config": {"Env": ["APP_SECRET_KEY=a-secret", "TMDB_API_KEY=tmdb", "MASTARR_PORT=5656", "TZ=UTC"]},
        "State": {"Running": True},
        "HostConfig": {"PortBindings": {"5656/tcp": [{"HostPort": "7000"}]}},
        "Mounts": [{"Type": "bind", "Source": "/run/desktop/mnt/host/d/Media", "Destination": "/data"}],
    }

    def fake(*args: str) -> str:
        calls.append(args[0])
        if args[0] == "inspect":
            return json.dumps([info])
        if args[0] == "cp":
            import shutil

            shutil.copytree(source, args[2], dirs_exist_ok=True)
        return ""

    monkeypatch.setattr(dockerimport, "_docker", fake)
    return calls


def test_moving_in_from_docker(tmp_path: Path, docker: list[str]) -> None:
    data = tmp_path / "Mastarr" / "data"
    data.parent.mkdir()
    done = dockerimport.run("mastarr", data)
    assert docker == ["inspect", "stop", "cp"]
    assert (data / ".secret_key").read_text() == "a-secret" and (data / "posters" / "one.jpg").exists()
    env = (data / ".env").read_text()
    assert "TMDB_API_KEY='tmdb'" in env and "MASTARR_PORT='7000'" in env and "a-secret" not in env
    assert not any("a-secret" in line or "tmdb" in line for line in done)
    engine = init_engine(data / "mastarr.db")
    with session_scope() as db:
        assert [r[0] for r in db.execute(text("select path from root_folders order by id"))] == ["M:\\Movies", "D:\\Media\\TV"]
        assert json.loads(db.execute(text("select settings from download_clients")).scalar_one())["host"] == "localhost"
        assert [tuple(r) for r in db.execute(text("select host, remote_path, local_path from remote_path_mappings"))] == [("localhost", "D:\\Downloads\\", "M:\\downloads\\")]
        assert db.execute(text("select count(*) from nas_shares")).scalar_one() == 0
        assert json.loads(db.execute(text("select value from settings where key = 'schedules'")).scalar_one()) == {"update_check": 3600, "backup": 7200}
    engine.dispose()


def test_an_existing_database_is_left_alone(tmp_path: Path, docker: list[str]) -> None:
    data = tmp_path / "data"
    data.mkdir()
    (data / "mastarr.db").write_bytes(b"mine")
    with pytest.raises(dockerimport.ImportFailed):
        dockerimport.run("mastarr", data)
    assert docker == [] and (data / "mastarr.db").read_bytes() == b"mine"


def test_a_failed_move_starts_the_container_again(tmp_path: Path, docker: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dockerimport, "adapt", lambda *_a: (_ for _ in ()).throw(subprocess.SubprocessError("no")))
    with pytest.raises(subprocess.SubprocessError):
        dockerimport.run("mastarr", tmp_path / "data")
    assert docker[-1] == "start" and not (tmp_path / "data").exists()


@pytest.mark.parametrize(("source", "here"), [("/run/desktop/mnt/host/c/x/y", "C:\\x\\y"), ("D:\\Media", "D:\\Media"), ("/host_mnt/e", "E:\\")])
def test_bind_mounts_are_named_as_windows_names_them(source: str, here: str) -> None:
    assert dockerimport.host_path(source) == here


@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_a_port_another_program_has_is_noticed(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from mastarr.__main__ import _port_free

    with socket.create_server((host, 0)) as other:
        monkeypatch.setattr(get_env(), "host", "0.0.0.0")
        monkeypatch.setattr(get_env(), "port", other.getsockname()[1])
        assert not _port_free(get_env())
    assert _port_free(get_env())
