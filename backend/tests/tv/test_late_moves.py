"""Folder moves put off to the late-night slot (Settings > Media Management), and moves that fail (a file in use) trying
again then; Mastarr's addition."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr.core import disk
from mastarr.db import session_scope
from mastarr.mediafiles import move

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import settle, tv_root, write_video
from .test_api import add_series

LATER = datetime.now(UTC) + timedelta(days=2)


def test_the_slot_is_the_next_late_night() -> None:
    from mastarr.settings.sections import GeneralSettings, MediaManagementSettings

    class Db:  # what late_slot reads, without a database
        pass

    import mastarr.settings as app_settings

    values = {GeneralSettings: GeneralSettings(timezone="America/Chicago"), MediaManagementSettings: MediaManagementSettings(late_moves_at="03:00")}
    original = app_settings.get
    app_settings.get = lambda _db, model: values[model]  # type: ignore[assignment]
    try:
        # 10 p.m. in Chicago: 3 a.m. there the next morning (09:00 UTC in November)
        assert move.late_slot(Db(), datetime(2026, 11, 3, 4, 0, tzinfo=UTC)) == datetime(2026, 11, 3, 9, 0, tzinfo=UTC)  # type: ignore[arg-type]
        # 4 a.m. there: tomorrow's
        assert move.late_slot(Db(), datetime(2026, 11, 3, 10, 0, tzinfo=UTC)) == datetime(2026, 11, 4, 9, 0, tzinfo=UTC)  # type: ignore[arg-type]
    finally:
        app_settings.get = original  # type: ignore[assignment]


def test_a_move_waits_for_late_night(api: TestClient, qbit: FakeQBittorrent, tmp_path: Path) -> None:
    series = add_series(api)
    old = Path(series["path"])
    write_video(old / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")
    second = tmp_path / "media" / "tv2"
    second.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(second), "media_type": "tv"}).status_code == 201

    body = {"series_ids": [series["id"]], "root_folder_path": str(second), "move_files": True, "move_at": "late"}
    r = api.put("/api/v1/series/editor", json=body).json()
    assert (r["moving"], r["scheduled"]) == (0, 1) and r["scheduled_at"]
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(old)  # still in its folder
    [waiting] = api.get("/api/v1/moves/scheduled").json()["moves"]
    assert (waiting["title"], waiting["source"], waiting["destination"]) == ("Breaking Bad", str(old), str(second / "Breaking Bad"))
    settle(api)
    assert old.exists()

    # its slot comes
    assert move.run_due(LATER) == 1
    settle(api)
    assert not old.exists() and (second / "Breaking Bad" / "Season 1").is_dir()
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(second / "Breaking Bad")
    assert api.get("/api/v1/moves/scheduled").json()["moves"] == []


def test_a_folder_in_use_tries_again_late_at_night(api: TestClient, qbit: FakeQBittorrent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    series = add_series(api)
    old = Path(series["path"])
    write_video(old / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")
    second = tmp_path / "media" / "tv2"
    second.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(second), "media_type": "tv"}).status_code == 201

    def busy(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(32, "The process cannot access the file because it is being used by another process")

    monkeypatch.setattr(disk, "transfer_folder", busy)
    assert api.put("/api/v1/series/editor", json={"series_ids": [series["id"]], "root_folder_path": str(second), "move_files": True}).json()["moving"] == 1
    settle(api)
    # it kept its folder and waits for the late-night slot
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(old)
    [waiting] = api.get("/api/v1/moves/scheduled").json()["moves"]
    assert waiting["attempts"] == 1

    # still in use the next night: one more try, then it gives up
    for attempts in range(2, move.MAX_ATTEMPTS + 1):
        move.run_due(LATER)
        commands = settle(api)
        left = api.get("/api/v1/moves/scheduled").json()["moves"]
        assert [m["attempts"] for m in left] == ([attempts] if attempts < move.MAX_ATTEMPTS else [])
    assert any(c["name"] == "move_titles" and c["status"] == "failed" for c in commands)
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(old) and old.exists()

    # a waiting move can be called off
    with session_scope() as db:
        move.schedule(db, "tv", [(series["id"], str(old), str(second / "Breaking Bad"))])
    [waiting] = api.get("/api/v1/moves/scheduled").json()["moves"]
    assert api.delete(f"/api/v1/moves/scheduled/{waiting['id']}").status_code == 204
    assert api.get("/api/v1/moves/scheduled").json()["moves"] == []
    assert tv_root(api).exists()


def _folder_format(api: TestClient, fmt: str) -> None:
    naming = api.get("/api/v1/settings/tv_naming").json()["values"]
    assert api.put("/api/v1/settings/tv_naming", json={**naming, "series_folder_format": fmt}).status_code == 200


def test_rename_folders_where_they_are(api: TestClient, qbit: FakeQBittorrent) -> None:
    series = add_series(api)
    old = Path(series["path"])
    write_video(old / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv")
    _folder_format(api, "{Series TitleYear} {tmdb-{TmdbId}}")
    new = tv_root(api) / "Breaking Bad (2008) {tmdb-1396}"

    [preview] = api.post("/api/v1/folders/rename/preview", json={"media_type": "tv", "ids": [series["id"]]}).json()["renames"]
    assert (preview["source"], preview["destination"], preview["clash"]) == (str(old), str(new), False)

    # at the late-night slot: it keeps its folder till then
    r = api.post("/api/v1/folders/rename", json={"media_type": "tv", "ids": [series["id"]], "at": "late"}).json()
    assert r["renaming"] == 1 and r["scheduled_at"]
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(old)
    assert [m["destination"] for m in api.get("/api/v1/moves/scheduled").json()["moves"]] == [str(new)]
    api.delete(f"/api/v1/moves/scheduled/{api.get('/api/v1/moves/scheduled').json()['moves'][0]['id']}")

    # now: renamed where it is
    assert api.post("/api/v1/folders/rename", json={"media_type": "tv", "ids": [series["id"]]}).json() == {"renaming": 1, "scheduled_at": None}
    settle(api)
    assert not old.exists() and (new / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-GRP.mkv").is_file()
    assert api.get(f"/api/v1/series/{series['id']}").json()["path"] == str(new)
    assert api.post("/api/v1/folders/rename/preview", json={"media_type": "tv", "ids": [series["id"]]}).json()["renames"] == []

    # a name another folder has already is left alone
    _folder_format(api, "{Series Title}")
    old.mkdir()
    [clash] = api.post("/api/v1/folders/rename/preview", json={"media_type": "tv", "ids": [series["id"]]}).json()["renames"]
    assert clash["clash"] is True
    assert api.post("/api/v1/folders/rename", json={"media_type": "tv", "ids": [series["id"]]}).json()["renaming"] == 0
