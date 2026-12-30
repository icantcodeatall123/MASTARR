"""Paths as the UI shows them: /data inside the container is M:\\ on the user's PC (DATA_SHOWN_AS)."""

from __future__ import annotations

import json
import os

import pytest
from fastapi.testclient import TestClient

from mastarr.core.config import get_env
from mastarr.pathview import PathView


@pytest.fixture
def windows() -> PathView:
    return PathView("M:\\")


@pytest.mark.parametrize(
    ("inside", "shown"),
    [
        ("/data", "M:\\"),
        ("/data/", "M:\\"),
        ("/data/Movies/Heat (1995)", "M:\\Movies\\Heat (1995)"),
        ("/database/x", "/database/x"),  # only /data itself
        ("/config/logs", "/config/logs"),
        ("Imported /data/Movies/X (2000)/x.mkv", "Imported M:\\Movies\\X (2000)\\x.mkv"),
        ("Moved /data/A/x to /data/B/y", "Moved M:\\A\\x to M:\\B\\y"),
        ("Can't read '/data/Movies/X': gone", "Can't read 'M:\\Movies\\X': gone"),
        ("/srv/data/x", "/srv/data/x"),  # /data inside another path
    ],
)
def test_out_to_the_drive_letter(windows: PathView, inside: str, shown: str) -> None:
    assert windows.text_to_ui(inside) == shown


@pytest.mark.parametrize(
    ("shown", "inside"),
    [
        ("M:\\", "/data"),
        ("M:", "/data"),
        ("m:\\Movies\\Heat (1995)", "/data/Movies/Heat (1995)"),
        ("M:/TV/Show", "/data/TV/Show"),
        ("MX:\\other", "MX:\\other"),
        ("C:\\Users", "C:\\Users"),
        ("Heat", "Heat"),
    ],
)
def test_back_from_the_drive_letter(windows: PathView, shown: str, inside: str) -> None:
    assert windows.from_ui(shown) == inside


def test_a_round_trip_is_exact(windows: PathView) -> None:
    for path in ("/data/Movies/Heat (1995)/Heat (1995) [Bluray-1080p].mkv", "/data", "/data/Torrents/x"):
        assert windows.from_ui(windows.to_ui(path)) == path


def test_a_unix_path_can_stand_in_too() -> None:
    nas = PathView("/volume1/media/")
    assert nas.text_to_ui("/data/Movies/X") == "/volume1/media/Movies/X"
    assert nas.from_ui("/volume1/media/Movies/X") == "/data/Movies/X"
    assert nas.from_ui("/volume1/mediax") == "/volume1/mediax"


def test_nested_values(windows: PathView) -> None:
    data = {"path": "/data/A", "files": [{"p": "/data/A/x.mkv"}], "size": 3, "title": "Heat"}
    assert windows.to_ui(data) == {"path": "M:\\A", "files": [{"p": "M:\\A\\x.mkv"}], "size": 3, "title": "Heat"}


@pytest.fixture
def shown_client(config_dir: object, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    monkeypatch.setenv("DATA_SHOWN_AS", "M:\\")
    get_env.cache_clear()
    from mastarr.main import create_app

    with TestClient(create_app()) as c:
        assert c.post("/api/v1/auth/setup", json={"username": "admin", "password": "correct-horse"}).status_code == 201
        yield c


def test_the_api_shows_and_takes_the_drive_letter(shown_client: TestClient) -> None:
    from mastarr import settings as app_settings
    from mastarr.db import session_scope
    from mastarr.settings.sections import StorageSettings

    r = shown_client.put("/api/v1/settings/storage", json={"drives": ["M:\\"]})
    assert r.status_code == 200, r.text
    assert r.json()["values"]["drives"] == ["M:\\"]
    with session_scope() as db:
        assert app_settings.get(db, StorageSettings).drives == ["/data"]  # stored as the container sees it
    # the folder browser starts at the drive (in the container; Windows lists its own drives)
    roots = shown_client.get("/api/v1/filesystem").json()["directories"]
    if os.name != "nt":
        assert roots[0] == {"name": "M:\\", "path": "M:\\"}
    # a typed path reaches Mastarr as /data (and isn't there in the test)
    assert shown_client.get("/api/v1/filesystem", params={"path": "M:\\nothing"}).status_code == 404


def test_live_updates_show_the_drive_letter(config_dir: object, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_SHOWN_AS", "M:\\")
    get_env.cache_clear()
    from mastarr.realtime import _format

    event = _format("command.updated", {"message": "Imported /data/A/x.mkv"})
    payload = json.loads(event.split("data: ", 1)[1])
    assert payload["data"]["message"] == "Imported M:\\A\\x.mkv"


def test_nas_shares_show_as_their_drive_letters() -> None:
    from mastarr import pathview

    views = pathview.PathViews([PathView("M:\\", "/nas/M"), PathView("D:\\", "/nas/D"), PathView("X:\\")])
    assert views.to_ui({"a": "/nas/M/Movies/X", "b": "Copied /nas/D/x.mkv to /nas/M/y", "c": "/data/z"}) == {
        "a": "M:\\Movies\\X",
        "b": "Copied D:\\x.mkv to M:\\y",
        "c": "X:\\z",
    }
    assert views.from_ui(["M:\\Movies", "d:\\x", "X:\\", "/nas/Q"]) == ["/nas/M/Movies", "/nas/D/x", "/data", "/nas/Q"]
