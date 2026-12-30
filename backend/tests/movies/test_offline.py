"""Offline drive protection (mastarr.offline): a root folder whose drive is gone is left alone by disk scans, imports,
renames and the recycle bin's cleanup, and the admins hear when it goes and comes back."""

from __future__ import annotations

import asyncio
import errno
import os
from pathlib import Path
from typing import Any

import pytest

from mastarr import nas, notifications, offline, recyclebin
from mastarr.db import session_scope
from mastarr.downloadclients import tracking
from mastarr.mediafiles import service as media
from mastarr.mediafiles.models import ImportMode, ImportResultType
from mastarr.models import HistoryRow, MovieFileRow, MovieRow
from mastarr.movies.library import MovieLibrary

from .conftest import metadata, write_video
from .test_library_and_import import FakeItem, _download, add


def _unreadable(monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """The folder answers like a share that went away mid-session."""
    real = os.scandir

    def scandir(path: Any = ".") -> Any:
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(str(folder)):
            raise OSError(errno.EIO, "Input/output error")
        return real(path)

    monkeypatch.setattr(offline.os, "scandir", scandir)


def _movie_with_file(library_root: Path) -> tuple[int, Path]:
    metadata()
    movie_id = add(library_root)
    with session_scope() as s:
        path = Path(s.get(MovieRow, movie_id).path)
    video = write_video(path / "The.Matrix.1999.1080p.BluRay.x264-GROUP.mkv")
    with session_scope() as s:
        media.scan_movie(s, movie_id)
        assert s.query(MovieFileRow).count() == 1
    return movie_id, video


def test_drive_down_tells_why(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert offline.drive_down(str(library_root / "The Matrix (1999)")) is None
    # an empty root folder of a new library isn't a drive gone
    metadata()
    add(library_root)
    assert offline.drive_down(str(library_root)) is None
    _unreadable(monkeypatch, library_root)
    outage = offline.drive_down(str(library_root / "The Matrix (1999)" / "x.mkv"))
    assert outage is not None and outage.kind == "unreadable" and outage.folder == str(library_root)
    # a path outside every root folder and share: Mastarr can't tell
    assert offline.drive_down(str(library_root.parent / "elsewhere")) is None


def test_nas_share_not_mounted_is_disconnected(monkeypatch: pytest.MonkeyPatch, db: None) -> None:
    monkeypatch.setattr(nas, "available", lambda: True)
    monkeypatch.setattr(nas, "is_mounted", lambda path: False)
    outage = offline.drive_down("/nas/M/Movies/Alien (1979)")
    assert outage is not None and outage.kind == "disconnected" and outage.folder == "/nas/M"
    monkeypatch.setattr(nas, "is_mounted", lambda path: True)
    assert offline.drive_down("/nas/X/whatever") is not None  # mounted, but there's nothing at /nas/X here


def test_root_emptied_with_files_in_the_library_is_offline(library_root: Path) -> None:
    movie_id, video = _movie_with_file(library_root)
    video.unlink()
    video.parent.rmdir()
    outage = offline.drive_down(str(library_root))
    assert outage is not None and outage.kind == "empty"
    with session_scope() as s:
        media.scan_movie(s, movie_id)
    with session_scope() as s:
        assert s.query(MovieFileRow).count() == 1  # not marked missing
        assert s.query(HistoryRow).filter_by(event_type="deleted").count() == 0


def test_scan_leaves_an_unreadable_drive_alone(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    movie_id, video = _movie_with_file(library_root)
    _unreadable(monkeypatch, library_root)
    video.unlink()  # whatever the folder looks like, the drive isn't answering
    with session_scope() as s:
        media.scan_movie(s, movie_id)
        assert s.query(MovieFileRow).count() == 1
        assert s.get(MovieRow, movie_id).monitored


def test_scan_leaves_an_unreadable_movie_folder_alone(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    movie_id, _video = _movie_with_file(library_root)
    monkeypatch.setattr(offline, "missing", lambda path: False)  # the folder errors instead of not existing
    monkeypatch.setattr(media.disk, "folder_exists", lambda path: False if "Matrix" in path else os.path.isdir(path))
    with session_scope() as s:
        media.scan_movie(s, movie_id)
        assert s.query(MovieFileRow).count() == 1


def test_import_waits_for_the_drive(tmp_path: Path, library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    metadata()
    movie_id = add(library_root)
    folder = _download(tmp_path)
    real = os.scandir
    _unreadable(monkeypatch, library_root)
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert results[0].result != ImportResultType.Imported
    assert "can't be read" in results[0].errors[0]
    monkeypatch.setattr(offline.os, "scandir", real)
    with session_scope() as s:
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), FakeItem(folder.name, folder))
    assert results[0].result == ImportResultType.Imported


class _Tracked:
    def __init__(self) -> None:
        self.state = tracking.TrackedDownloadState.ImportPending
        self.messages: list[str] = []

    def warn(self, message: str | None = None, *_: Any) -> None:
        self.messages.append(message or "")


def test_tracked_download_waits_without_blocking(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tracked = _Tracked()
    assert not tracking._waiting_for_drive(tracked, str(library_root.parent / "downloads" / "x"), str(library_root / "The Matrix (1999)"))  # type: ignore[arg-type]
    _unreadable(monkeypatch, library_root)
    assert tracking._waiting_for_drive(tracked, str(library_root.parent / "downloads" / "x"), str(library_root / "The Matrix (1999)"))  # type: ignore[arg-type]
    assert tracked.state == tracking.TrackedDownloadState.ImportPending
    assert tracked.messages[-1].startswith("Waiting for the drive to come back")


def test_sweep_alerts_when_a_drive_goes_and_comes_back(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, str]] = []

    async def alert(kind: str, title: str, message: str, **_: Any) -> None:
        sent.append((kind, title))

    monkeypatch.setattr(notifications, "alert", alert)
    asyncio.run(offline.sweep())
    assert sent == []
    real = os.scandir
    _unreadable(monkeypatch, library_root)
    asyncio.run(offline.sweep())
    assert sent == [("drives", f"{library_root} is offline")]
    assert [o.folder for o in offline.down()] == [str(library_root)]
    asyncio.run(offline.sweep())
    assert len(sent) == 1  # once, not every check
    monkeypatch.setattr(offline.os, "scandir", real)
    asyncio.run(offline.sweep())
    assert sent[-1] == ("drives", f"{library_root} is back")
    assert offline.down() == []


def test_health_check_reports_an_offline_root(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _unreadable(monkeypatch, library_root)
    with session_scope() as s:
        results = offline.offline_check(s)
    assert len(results) == 1 and results[0].message.startswith(f"{library_root} is offline")


def test_recycle_bin_keeps_entries_on_a_drive_that_is_down(library_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    movie_id, video = _movie_with_file(library_root)
    with session_scope() as s:
        entry = recyclebin.discard(s, [str(video)], recyclebin.Origin("movie", movie_id, "The Matrix"))
        assert entry is not None
        folder = entry.folder
    monkeypatch.setattr(recyclebin, "days", lambda db: 1)
    from datetime import timedelta

    from mastarr.db import utcnow
    from mastarr.models import RecycledRow

    with session_scope() as s:
        s.get(RecycledRow, entry.id).deleted_at = utcnow() - timedelta(days=5)
    monkeypatch.setattr(offline, "drive_down", lambda path, fresh=False: offline.Outage(folder, "unreadable", "gone") if path == folder else None)
    with session_scope() as s:
        assert recyclebin.cleanup(s) == 0
        with pytest.raises(offline.DriveOffline):
            recyclebin.delete(s, entry.id)
        assert s.query(RecycledRow).count() == 1
