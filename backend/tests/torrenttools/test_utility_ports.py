"""Tests ported from QBitTools its tests: TorrentCleanupTests, RarReleaseTests,
TorrentQueueTests and DownloadJanitorTests.

Skipped (see docs/PORTING.md): WatchdogCoreTests (Mastarr runs in its own container and can't restart the torrent
client), excluded categories and the video-name RAR scope (Mastarr only looks at its own categories), ArrClient
(Mastarr is the *arr).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from mastarr.torrenttools import leftovers, queue_order, rar
from mastarr.torrenttools.stall import (
    StallRules,
    TorrentCleanupTracker,
    TorrentSample,
    is_excluded,
)

# -- TorrentCleanupTests --------------------------------------------------------------------------------

C0 = datetime(2026, 10, 15, 12, 0, 0)
RULES = StallRules(stalled_minutes=30, slow_minutes=60, min_speed_kib=50, skip_above_percent=90)


def t(state: str, downloaded: int = 0, progress: float = 0.2, time_active: int = 100_000, hash_: str = "a", tags: tuple[str, ...] = ()) -> TorrentSample:
    return TorrentSample(hash_, state, progress, downloaded, time_active, 0, tags)


def m(minutes: float) -> datetime:
    return C0 + timedelta(minutes=minutes)


def test_stalled_download_is_listed_after_the_limit() -> None:
    tracker = TorrentCleanupTracker()
    assert tracker.evaluate([t("stalledDL")], RULES, C0) == []
    assert tracker.evaluate([t("stalledDL")], RULES, m(29)) == []
    [c] = tracker.evaluate([t("stalledDL")], RULES, m(30))
    assert "stalled for 30 min" in c.reason and c.kind == "stalled"


def test_metadata_stuck_has_its_own_reason() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("metaDL")], RULES, C0)
    [c] = tracker.evaluate([t("metaDL")], RULES, m(31))
    assert "metadata" in c.reason


def test_resuming_download_resets_stalled_timer() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("stalledDL")], RULES, C0)
    tracker.evaluate([t("downloading", 10_000_000)], RULES, m(20))
    tracker.evaluate([t("stalledDL", 10_000_000)], RULES, m(25))
    assert tracker.evaluate([t("stalledDL", 10_000_000)], RULES, m(40)) == []
    assert len(tracker.evaluate([t("stalledDL", 10_000_000)], RULES, m(55))) == 1


@pytest.mark.parametrize("state", ["queuedDL", "stoppedDL", "pausedDL", "checkingDL", "stalledUP", "uploading"])
def test_inactive_states_are_never_listed(state: str) -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t(state)], RULES, C0)
    assert tracker.evaluate([t(state)], RULES, C0 + timedelta(hours=10)) == []
    assert tracker.watched == 0


def test_queue_time_does_not_count_towards_the_stall_timer() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("queuedDL")], RULES, C0)
    assert tracker.evaluate([t("stalledDL")], RULES, C0 + timedelta(hours=5)) == []
    assert len(tracker.evaluate([t("stalledDL")], RULES, C0 + timedelta(hours=5, minutes=30))) == 1


def test_torrent_active_time_must_also_exceed_the_limit() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("stalledDL", time_active=60)], RULES, C0)
    assert tracker.evaluate([t("stalledDL", time_active=600)], RULES, m(40)) == []


def test_slow_download_is_listed_after_the_window() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("downloading", 0)], RULES, C0)
    [c] = tracker.evaluate([t("downloading", 20 * 1024 * 3600)], RULES, m(60))
    assert "averaged 20 KiB/s" in c.reason and c.kind == "slow"


def test_fast_download_starts_a_new_window() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("downloading", 0)], RULES, C0)
    fast = 200 * 1024 * 3600
    assert tracker.evaluate([t("downloading", fast)], RULES, m(60)) == []
    assert tracker.evaluate([t("downloading", fast)], RULES, m(90)) == []
    assert len(tracker.evaluate([t("downloading", fast)], RULES, m(120))) == 1


def test_exclusions_are_respected() -> None:
    assert is_excluded(t("stalledDL", tags=("x", "KEEP")), RULES)
    assert is_excluded(t("stalledDL", progress=0.95), RULES)
    assert not is_excluded(t("stalledDL"), RULES)


def test_rules_set_to_zero_are_off() -> None:
    tracker = TorrentCleanupTracker()
    rules = replace(RULES, stalled_minutes=0, min_speed_kib=0, no_seeders_minutes=0, stuck_minutes=0)
    tracker.evaluate([t("stalledDL")], rules, C0)
    assert tracker.evaluate([t("stalledDL")], rules, C0 + timedelta(days=1)) == []


def test_vanished_torrents_are_forgotten() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([t("stalledDL", hash_="a"), t("stalledDL", hash_="b")], RULES, C0)
    assert tracker.watched == 2
    tracker.evaluate([t("stalledDL", hash_="b")], RULES, m(1))
    assert tracker.watched == 1


# -- RarReleaseTests ------------------------------------------------------------------------------------

MB = 1024 * 1024


def f(name: str, size: int, priority: int = 1) -> rar.FileEntry:
    return rar.FileEntry(name, size, priority)


def test_scene_rar_set_is_a_rar_release() -> None:
    files = [f("Movie.2001.1080p/movie.rar", 95 * MB), f("Movie.2001.1080p/movie.nfo", 2000), f("Movie.2001.1080p/movie.sfv", 500)]
    files += [f(f"Movie.2001.1080p/movie.r{i:02}", 95 * MB) for i in range(40)]
    finding = rar.inspect(files)
    assert finding is not None
    assert finding.parts == 41
    assert finding.archive_bytes == 41 * 95 * MB
    assert finding.reason.startswith("packed in 41 RAR parts")


def test_part_named_rar_set_is_a_rar_release() -> None:
    assert rar.inspect([f("show.part01.rar", 500 * MB), f("show.part02.rar", 300 * MB)]) is not None


def test_plain_movie_with_small_rar_beside_it_is_kept() -> None:
    assert rar.inspect([f("movie.mkv", 8000 * MB), f("subs.rar", 2 * MB)]) is None


def test_plain_video_files_are_kept() -> None:
    assert rar.inspect([f("Movie.2001.1080p.mkv", 8000 * MB), f("Sample/sample.mkv", 50 * MB)]) is None
    assert rar.inspect([]) is None  # metadata not known yet


def test_volumes_without_a_rar_file_or_skipped_files_do_not_count() -> None:
    # .r00 parts alone (no .rar) are not enough to call it RAR.
    assert rar.inspect([f("a.r00", 100 * MB), f("a.r01", 100 * MB)]) is None
    # Archives the user switched off (priority 0) are not downloaded, so the video decides.
    assert rar.inspect([f("movie.mkv", 4000 * MB), f("extras.rar", 3000 * MB, priority=0), f("extras.r00", 3000 * MB, priority=0)]) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [("movie.rar", True), ("MOVIE.R00", True), ("movie.r123", True), ("movie.s01", True), ("movie.mkv", False), ("movie.rar.mkv", False), ("library.rarx", False)],
)
def test_recognises_archive_parts(name: str, expected: bool) -> None:
    assert rar.is_archive_part(name) is expected


def test_formats_sizes() -> None:
    assert (rar.format_bytes(512), rar.format_bytes(95 * MB), rar.format_bytes(41 * 95 * MB)) == ("512 B", "95 MB", "3.8 GB")


# -- TorrentQueueTests ----------------------------------------------------------------------------------

GB = 1 << 30


@dataclass
class Q:
    hash: str
    priority: int
    size: int


def test_smallest_first_orders_downloads_by_size_with_unknown_sizes_last() -> None:
    torrents = [Q("seed", 0, 60 * GB), Q("big", 1, 113 * GB), Q("small", 2, 5 * GB), Q("meta", 3, 0), Q("mid", 4, 46 * GB), Q("small2", 5, 5 * GB)]
    assert [x.hash for x in queue_order.smallest_first(torrents)] == ["small", "small2", "mid", "big", "meta"]
    assert [x.hash for x in queue_order.downloads(torrents)] == ["big", "small", "meta", "mid", "small2"]
    assert not queue_order.is_smallest_first(torrents)
    assert queue_order.is_smallest_first([Q("a", 1, GB), Q("b", 2, 2 * GB), Q("c", 3, 0)])


# -- DownloadJanitorTests -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "size", "reason"),
    [
        ("x/Movie.nfo", 100, "leftover .nfo file"),
        ("x/RARBG.txt", 100, "leftover .txt file"),
        ("x/setup.exe", 100, "leftover .exe file"),
        ("x/Sample/movie-sample.mkv", 50_000_000, "sample video"),
        ("x/movie.mkv.!qB", 100, "unfinished download part (not in qBittorrent)"),
        ("x/Movie.2001.1080p.mkv", 8_000_000_000, None),
        ("x/movie.rar", 100, None),
        ("x/big-sample.mkv", 900_000_000, None),  # too big to be a sample
    ],
)
def test_classifies_leftovers(path: str, size: int, reason: str | None) -> None:
    assert leftovers.classify(os.path.join("/dl", path), size) == reason


def write(root: Path, relative: str, size: int = 10) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    return path


def test_lists_leftovers_of_removed_torrents_and_never_a_torrent_still_in_qbittorrent(tmp_path: Path) -> None:
    root = tmp_path / "downloads"
    # Removed torrent: only junk left -> the whole folder goes as one item.
    write(root, "Old.Movie.2001/Old.Movie.2001.nfo")
    write(root, "Old.Movie.2001/Sample/sample.mkv", 1000)
    # Removed torrent whose video is still there (imported by copy): the junk goes, the folder and video stay.
    write(root, "Kept.Movie.2010/Kept.Movie.2010.mkv", 1000)
    write(root, "Kept.Movie.2010/RARBG.txt")
    # Torrent still in qBittorrent: nothing in it is touched.
    write(root, "Seeding.Show.S01/info.nfo")
    write(root, "Seeding.Show.S01/ep1.mkv", 1000)
    # Empty folder.
    (root / "Empty.Leftover").mkdir()
    # Loose junk in the save folder itself.
    write(root, "Torrent downloaded from site.url")

    protected = leftovers.protected_paths([(str(root / "Seeding.Show.S01"), str(root), "Seeding.Show.S01")])
    items = leftovers.find([str(root)], protected)

    shown = sorted((i.display.replace(os.sep, "/"), i.is_folder) for i in items)
    assert shown == [
        ("Empty.Leftover", True),
        ("Kept.Movie.2010/RARBG.txt", False),
        ("Old.Movie.2001", True),
        ("Torrent downloaded from site.url", False),
    ]
    assert next(i for i in items if i.display == "Old.Movie.2001").reason.startswith("folder with only leftovers")
    assert next(i for i in items if i.display == "Empty.Leftover").reason == "empty folder"

    result = leftovers.delete(items, protected)
    assert result.deleted == 4 and result.errors == []
    assert sorted(p.name for p in root.iterdir()) == ["Kept.Movie.2010", "Seeding.Show.S01"]
    assert sorted(p.name for p in (root / "Kept.Movie.2010").iterdir()) == ["Kept.Movie.2010.mkv"]


def test_the_save_folder_itself_is_never_listed(tmp_path: Path) -> None:
    assert leftovers.find([str(tmp_path)], set()) == []
    write(tmp_path, "only.nfo")
    [item] = leftovers.find([str(tmp_path)], set())
    assert not item.is_folder


def test_delete_skips_what_became_a_torrent_since_the_scan(tmp_path: Path) -> None:
    write(tmp_path, "New.Torrent/readme.txt")
    items = leftovers.find([str(tmp_path)], set())
    now_protected = leftovers.protected_paths([(str(tmp_path / "New.Torrent"), str(tmp_path), "New.Torrent")])
    result = leftovers.delete(items, now_protected)
    assert result.deleted == 0 and "skipped" in result.errors[0]
    assert (tmp_path / "New.Torrent" / "readme.txt").exists()


def test_broad_save_folders_are_not_scanned() -> None:
    assert leftovers.too_broad("/") and leftovers.too_broad("/data")
    assert not leftovers.too_broad("/data/torrents")


def test_a_save_folder_inside_another_is_scanned_once_and_never_listed(tmp_path: Path) -> None:
    # Mastarr addition: the default save folder holds the category folders, which are save folders too.
    write(tmp_path, "mastarr-movies/Gone.2001/Gone.2001.nfo")
    (tmp_path / "mastarr-tv").mkdir()  # empty category folder: never offered for deletion
    roots = [str(tmp_path), str(tmp_path / "mastarr-movies"), str(tmp_path / "mastarr-tv")]
    items = leftovers.find(roots, set())
    assert [(i.display, i.is_folder) for i in items] == [("Gone.2001", True)]
