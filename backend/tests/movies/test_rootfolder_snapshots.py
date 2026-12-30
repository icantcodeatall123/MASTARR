"""Root folder snapshots (Mastarr): requests read memory, the disk is read again in the background."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from mastarr.core import disk
from mastarr.movies import rootfolders


class InlineThread:
    """threading.Thread that runs its target when started, so the background refresh is over when start() returns."""

    def __init__(self, target, name=None, daemon=None):  # noqa: ANN001
        self.target = target

    def start(self) -> None:
        self.target()


@pytest.fixture
def snapshots(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setattr(rootfolders, "background", True)
    monkeypatch.setattr(rootfolders, "_snapshots", {})
    monkeypatch.setattr(rootfolders, "_busy", set())
    monkeypatch.setattr(rootfolders.threading, "Thread", InlineThread)
    monkeypatch.setattr(rootfolders, "movie_paths", lambda _db: [str(tmp_path / "Taken (2020)")])
    published: list[tuple[str, dict]] = []
    from mastarr.realtime import broker

    monkeypatch.setattr(broker, "publish", lambda event, data=None, audience="admin": published.append((event, data)))
    listings: list[str] = []
    real = disk.get_directories
    monkeypatch.setattr(disk, "get_directories", lambda path: (listings.append(path), real(path))[1])
    for name in ("Taken (2020)", "Loose (2021)", "Other (2022)"):
        (tmp_path / name).mkdir()
    row = SimpleNamespace(id=1, path=str(tmp_path), media_type="movie")
    return SimpleNamespace(row=row, root=tmp_path, published=published, listings=listings)


def names(folder: rootfolders.RootFolder) -> list[str]:
    return [u.name for u in folder.unmapped_folders]


def test_first_look_lists_in_the_background_and_tells_pages(snapshots) -> None:
    folder = rootfolders.details(None, snapshots.row)
    # the background listing (run inline here) finished before details() returned, but this answer was made first
    assert folder.accessible and folder.free_space and folder.scanning and folder.unmapped_folders == []
    assert snapshots.published == [("rootfolder.scanned", {"media_type": "movie"})]
    again = rootfolders.details(None, snapshots.row)
    assert not again.scanning and names(again) == ["Loose (2021)", "Other (2022)"]
    assert again.to_dict()["scanning"] is False


def test_later_looks_read_memory(snapshots) -> None:
    rootfolders.details(None, snapshots.row)
    count = len(snapshots.listings)
    (snapshots.root / "New (2023)").mkdir()
    folder = rootfolders.details(None, snapshots.row)
    assert len(snapshots.listings) == count  # not listed again
    assert names(folder) == ["Loose (2021)", "Other (2022)"]


def test_an_import_marks_it_for_a_new_listing(snapshots) -> None:
    rootfolders.details(None, snapshots.row)
    (snapshots.root / "New (2023)").mkdir()
    rootfolders.mark_stale(str(snapshots.root / "New (2023)"))
    rootfolders.details(None, snapshots.row)  # sees it's stale and lists again (inline here)
    assert names(rootfolders.details(None, snapshots.row)) == ["Loose (2021)", "New (2023)", "Other (2022)"]


def test_an_old_listing_is_read_again(snapshots, monkeypatch: pytest.MonkeyPatch) -> None:
    rootfolders.details(None, snapshots.row)
    (snapshots.root / "New (2023)").mkdir()
    monkeypatch.setattr(rootfolders, "LISTING_TTL", -1)
    rootfolders.details(None, snapshots.row)
    monkeypatch.setattr(rootfolders, "LISTING_TTL", 600.0)
    assert "New (2023)" in names(rootfolders.details(None, snapshots.row))


def test_an_unchanged_listing_tells_nobody(snapshots, monkeypatch: pytest.MonkeyPatch) -> None:
    rootfolders.details(None, snapshots.row)
    snapshots.published.clear()
    monkeypatch.setattr(rootfolders, "LISTING_TTL", -1)
    rootfolders.details(None, snapshots.row)
    assert snapshots.published == []


def test_deleted_folders_leave_the_snapshot_at_once(snapshots) -> None:
    rootfolders.details(None, snapshots.row)
    rootfolders._drop(snapshots.row.path, [str(snapshots.root / "Loose (2021)")])
    snap = rootfolders._snapshots[rootfolders.path_key(snapshots.row.path)]
    assert snap.stale and all("Loose" not in f for f in snap.folders[0])


def test_without_unmapped_folders_nothing_is_listed(snapshots) -> None:
    folder = rootfolders.details(None, snapshots.row, with_unmapped=False)
    assert folder.accessible and not folder.scanning and snapshots.listings == []


def test_a_missing_folder_is_inaccessible(snapshots) -> None:
    row = SimpleNamespace(id=2, path=str(snapshots.root / "gone"), media_type="movie")
    folder = rootfolders.details(None, row)
    assert not folder.accessible and not folder.scanning and folder.free_space is None


def test_fresh_reads_now(snapshots) -> None:
    rootfolders.details(None, snapshots.row)
    (snapshots.root / "New (2023)").mkdir()
    assert "New (2023)" in names(rootfolders.details(None, snapshots.row, fresh=True))
