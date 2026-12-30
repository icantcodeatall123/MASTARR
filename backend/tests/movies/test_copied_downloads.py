"""Media Management > "Downloads that had to be copied": a library on a NAS can't be hardlinked to, so the import
copies the file and the download takes the space twice. Remove it after the import, after its seeding goals, or keep it.
Also the seeding goals themselves (qBittorrent's share limits) through Settings > Download Clients."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import DownloadClientRow

from ..downloads.fake_qbit import FakeQBittorrent
from .test_api import BLURAY, add_heat, api, complete, fakes, info_hash, root_of, settle  # noqa: F401 - fixtures

HASH = info_hash(BLURAY).lower()


def setup(client: TestClient, handling: str, hardlinks: bool = False) -> None:
    r = client.put("/api/v1/settings/media_management", json={"copied_download_handling": handling, "copy_using_hardlinks": hardlinks})
    assert r.status_code == 200, r.text
    with session_scope() as db:  # "Remove completed" off: only the copied-download option removes anything
        db.query(DownloadClientRow).one().remove_completed_downloads = False


def grab_and_import(client: TestClient, qbit: FakeQBittorrent, tmp_path: Path) -> tuple[Path, Path]:
    movie = add_heat(client, search_for_movie=True)
    settle(client)
    client.post("/api/v1/queue/refresh")
    video = complete(qbit, tmp_path / "downloads" / "mastarr-movies", BLURAY)
    client.post("/api/v1/queue/refresh")
    settle(client)
    target = root_of(client) / "Heat (1995)" / f"{BLURAY}.mkv"
    assert target.exists() and api_has_file(client, movie["id"])
    return target, video


def api_has_file(client: TestClient, movie_id: int) -> bool:
    return bool(client.get(f"/api/v1/movie/{movie_id}").json()["has_file"])


def test_a_copied_download_is_removed_after_the_import(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    setup(api, "remove")
    target, video = grab_and_import(api, fakes, tmp_path)
    assert not os.path.samefile(target, video)  # a copy
    settle(api)
    assert HASH not in fakes.torrents  # removed while still seeding
    delete = next(r for r in reversed(fakes.requests) if r.url.path == "/api/v2/torrents/delete")
    assert b"deleteFiles=true" in delete.content
    assert target.exists()


def test_a_copied_download_waits_for_its_seeding_goals(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    setup(api, "seeding_goals")
    grab_and_import(api, fakes, tmp_path)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert HASH in fakes.torrents  # still seeding
    fakes.torrents[HASH].update(state="stoppedUP", ratio=1.6, ratio_limit=1.5)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert HASH not in fakes.torrents


@pytest.mark.parametrize(("handling", "hardlinks"), [("keep", False), ("remove", True)])
def test_kept_when_asked_or_when_hardlinked(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path, handling: str, hardlinks: bool) -> None:
    setup(api, handling, hardlinks)
    target, video = grab_and_import(api, fakes, tmp_path)
    assert os.path.samefile(target, video) is hardlinks
    fakes.torrents[HASH].update(state="stoppedUP", ratio=1.6, ratio_limit=1.5)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert HASH in fakes.torrents


def test_seeding_goals_read_and_write_qbittorrents_share_limits(api: TestClient, fakes: FakeQBittorrent) -> None:
    fakes.preferences.update(max_ratio_enabled=False, max_ratio=-1, max_seeding_time_enabled=True, max_seeding_time=120, max_inactive_seeding_time_enabled=True, max_inactive_seeding_time=120, max_ratio_act=1)
    goals = api.get("/api/v1/seeding-goals").json()
    assert goals == {"ratio": None, "seeding_minutes": 120, "inactive_minutes": 120, "client": "qBittorrent", "action": "remove", "supports_inactive": True}

    r = api.put("/api/v1/seeding-goals", json={"ratio": 2.0, "seeding_minutes": None, "inactive_minutes": 4320})
    assert r.status_code == 200, r.text
    assert r.json()["ratio"] == 2.0 and r.json()["seeding_minutes"] is None and r.json()["inactive_minutes"] == 4320
    assert r.json()["action"] == "stop"  # Mastarr removes it once imported; qBittorrent mustn't remove it first
    assert fakes.preferences["max_seeding_time_enabled"] is False and fakes.preferences["max_ratio_act"] == 0

    del fakes.preferences["max_inactive_seeding_time"]  # qBittorrent before 4.6
    assert api.get("/api/v1/seeding-goals").json()["supports_inactive"] is False
    assert api.put("/api/v1/seeding-goals", json={"ratio": 1.0, "inactive_minutes": 60}).status_code == 200
    assert "max_inactive_seeding_time" not in fakes.preference_sets[-1]
