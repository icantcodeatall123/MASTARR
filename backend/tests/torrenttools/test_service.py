"""The torrent tools wired in: queue flags, automatic removal, the RAR guard, queue order, leftovers."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from mastarr import settings as app_settings
from mastarr.db import session_scope, utcnow
from mastarr.downloadclients import remote_path_mappings, service
from mastarr.models import (
    DownloadClientStatusRow,
    GrabRow,
    HistoryRow,
    Notification,
    RemotePathMappingRow,
)
from mastarr.settings.sections import TorrentToolsSettings
from mastarr.torrenttools.service import tools
from tests.torrenttools.conftest import Fakes

MB = 1024 * 1024
RAR = "1" * 40
MOVIE = "2" * 40
KEEP = "3" * 40


def update_tools(**changes: object) -> None:
    with session_scope() as db:
        app_settings.save(db, app_settings.get(db, TorrentToolsSettings).model_copy(update=changes))


def file_requests(fakes: Fakes) -> int:
    return len([r for r in fakes.qbit.requests if r.url.path == "/api/v2/torrents/files"])


async def test_rar_release_is_deleted_and_recorded(fakes: Fakes) -> None:
    update_tools(rar_guard=True)  # off by default: archived downloads are unpacked instead
    with session_scope() as db:
        db.add(GrabRow(id=7, status="grabbed", media_type="movie", title="Packed.2020.1080p.BluRay-GRP", guid="g", indexer="TorrentLeech", quality={"name": "Bluray-1080p"}, download_id=RAR.upper()))
    fakes.qbit.add_torrent(RAR, name="Packed.2020.1080p.BluRay-GRP", tags="mastarr-7")
    fakes.qbit.files[RAR] = [{"name": "p/p.rar", "size": 900 * MB, "priority": 1}, {"name": "p/p.r00", "size": 900 * MB, "priority": 1}]
    fakes.qbit.add_torrent(MOVIE, name="Plain.2021.1080p.WEB-DL")
    fakes.qbit.files[MOVIE] = [{"name": "Plain.2021.1080p.WEB-DL.mkv", "size": 4000 * MB, "priority": 1}]
    fakes.qbit.add_torrent(KEEP, name="Kept.Packed.2019", tags="keep")
    fakes.qbit.files[KEEP] = [{"name": "k.rar", "size": 900 * MB, "priority": 1}]

    snapshot = await service.refresh_queue()
    assert sorted(i["download_id"] for i in snapshot.items) == [MOVIE.upper(), KEEP.upper()]
    assert RAR not in fakes.qbit.torrents and KEEP in fakes.qbit.torrents
    with session_scope() as db:
        row = db.query(HistoryRow).one()
        grab = db.get(GrabRow, 7)
        assert (row.event_type, row.media_type, row.download_id) == ("failed", "movie", RAR.upper())
        assert row.quality == {"name": "Bluray-1080p"}
        assert row.data["source"] == "rar" and row.data["deleted_files"] is True
        assert row.data["message"] == "Deleted: packed in 2 RAR parts (1.8 GB), which can't be imported"
        assert grab is not None and grab.status == "failed"
        assert [n.title for n in db.query(Notification).all()] == ["Deleted a RAR release"]

    # A clean torrent isn't fetched again, and a kept one never is.
    calls = file_requests(fakes)
    tools.last_rar_check = 0
    await service.refresh_queue()
    assert file_requests(fakes) == calls


async def test_rar_check_waits_for_the_file_list_and_runs_every_20_seconds(fakes: Fakes) -> None:
    update_tools(rar_guard=True)
    fakes.qbit.add_torrent(RAR, name="Magnet.Still.Fetching", state="metaDL")
    await service.refresh_queue()
    assert RAR in fakes.qbit.torrents  # no file list yet
    fakes.qbit.files[RAR] = [{"name": "x.rar", "size": 900 * MB, "priority": 1}]
    await service.refresh_queue()
    assert RAR in fakes.qbit.torrents  # not 20 seconds yet
    tools.last_rar_check = 0
    await service.refresh_queue()
    assert RAR not in fakes.qbit.torrents


async def test_rar_guard_off(fakes: Fakes) -> None:
    update_tools(rar_guard=False)
    fakes.qbit.add_torrent(RAR)
    fakes.qbit.files[RAR] = [{"name": "x.rar", "size": 900 * MB, "priority": 1}]
    await service.refresh_queue()
    assert RAR in fakes.qbit.torrents and file_requests(fakes) == 0


async def test_stalled_downloads_are_flagged_in_the_queue(fakes: Fakes) -> None:
    update_tools(rar_guard=False, auto_remove_stalled=False)
    fakes.qbit.add_torrent(MOVIE, state="stalledDL", progress=0.3, time_active=100_000, num_seeds=0)
    await service.refresh_queue()
    # Pretend the first sample was 31 minutes ago.
    tools.tracker._tracks[MOVIE.upper()].stalled_since = utcnow() - timedelta(minutes=31)
    snapshot = await service.refresh_queue()
    assert snapshot.items[0]["flag"] == {"kind": "stalled", "reason": "stalled for 31 min (0 seeds connected)"}
    assert MOVIE in fakes.qbit.torrents  # flagged only: automatic removal is off


async def test_flagged_downloads_are_removed_when_asked(fakes: Fakes) -> None:
    update_tools(rar_guard=False, auto_remove_stalled=True, remove_delete_files=False)
    fakes.qbit.add_torrent(MOVIE, name="Slow.2024.1080p", state="downloading", progress=0.3, downloaded=0, time_active=100_000)
    await service.refresh_queue()
    track = tools.tracker._tracks[MOVIE.upper()]
    track.baseline_time = utcnow() - timedelta(minutes=61)
    fakes.qbit.torrents[MOVIE]["downloaded"] = 10 * 1024 * 61 * 60  # 10 KiB/s
    snapshot = await service.refresh_queue()
    assert snapshot.items == [] and MOVIE not in fakes.qbit.torrents
    delete = next(r for r in fakes.qbit.requests if r.url.path == "/api/v2/torrents/delete")
    assert b"deleteFiles" not in delete.content
    with session_scope() as db:
        row = db.query(HistoryRow).one()
        assert row.data["source"] == "stalled" and row.data["message"].startswith("averaged 10 KiB/s over 61 min")
        assert [n.title for n in db.query(Notification).all()] == ["Removed a download that wasn't going anywhere"]


async def test_keep_tag_blocks_removal_after_seeding(fakes: Fakes) -> None:
    fakes.qbit.preferences.update({"max_ratio_enabled": True, "max_ratio": 1.0})
    fakes.qbit.add_torrent(MOVIE, state="stoppedUP", progress=1.0, ratio=2.0)
    fakes.qbit.add_torrent(KEEP, state="stoppedUP", progress=1.0, ratio=2.0, tags="Keep")
    snapshot = await service.refresh_queue()
    removable = {i["download_id"]: i["can_be_removed"] for i in snapshot.items}
    assert removable == {MOVIE.upper(): True, KEEP.upper(): False}


def test_sort_queue_smallest_first(admin_client: TestClient, fakes: Fakes) -> None:
    gb = 1 << 30
    fakes.qbit.add_torrent("a" * 40, size=113 * gb, priority=1)
    fakes.qbit.add_torrent("b" * 40, size=5 * gb, priority=2)
    fakes.qbit.add_torrent("c" * 40, size=0, priority=3, state="metaDL")
    fakes.qbit.add_torrent("d" * 40, size=46 * gb, priority=4)
    fakes.qbit.add_torrent("e" * 40, size=60 * gb, progress=1.0, state="uploading", priority=0)
    r = admin_client.post("/api/v1/queue/sort")
    assert r.status_code == 200, r.text
    assert r.json() == {"downloads": 4, "changed": True, "in_order": True}
    assert fakes.qbit.bottom_moves == ["b" * 40, "d" * 40, "a" * 40, "c" * 40]
    assert fakes.qbit.torrents["e" * 40]["priority"] == 0
    # Already ordered: nothing moves.
    assert admin_client.post("/api/v1/queue/sort").json()["changed"] is False
    assert len(fakes.qbit.bottom_moves) == 4

    fakes.qbit.preferences["queueing_enabled"] = False
    r = admin_client.post("/api/v1/queue/sort")
    assert r.status_code == 409 and "queueing is off" in r.json()["detail"]


def test_move_to_top_stays_above_the_size_order(admin_client: TestClient, fakes: Fakes) -> None:
    """The queue page's "Move to top" (after Mediarium): qBittorrent's topPrio, and the smallest-first order keeps
    the downloads sent up there on top, the latest first, until they leave the queue."""
    gb = 1 << 30
    fakes.qbit.add_torrent("a" * 40, size=1 * gb, priority=1)
    fakes.qbit.add_torrent("b" * 40, size=2 * gb, priority=2)
    fakes.qbit.add_torrent("c" * 40, size=30 * gb, priority=3)
    fakes.qbit.add_torrent("d" * 40, size=40 * gb, priority=4)
    admin_client.post("/api/v1/queue/refresh")
    r = admin_client.post("/api/v1/queue/bulk", json={"download_ids": ["D" * 40, "C" * 40], "action": "top"})
    assert r.status_code == 200, r.text
    assert fakes.qbit.top_moves == ["c" * 40, "d" * 40]  # the last selected first, so the first ends on top
    order = lambda: [h[0] for h, t in sorted(fakes.qbit.torrents.items(), key=lambda kv: kv[1]["priority"])]  # noqa: E731
    assert order() == ["d", "c", "a", "b"]
    assert admin_client.post("/api/v1/queue/sort").json()["changed"] is False  # kept as it is
    admin_client.post("/api/v1/queue/" + "B" * 40 + "/top")
    admin_client.post("/api/v1/queue/sort")
    assert order() == ["b", "d", "c", "a"]

    # pause and resume many at once
    admin_client.post("/api/v1/queue/bulk", json={"download_ids": ["A" * 40, "B" * 40], "action": "pause"})
    assert {fakes.qbit.torrents[h]["state"] for h in ("a" * 40, "b" * 40)} == {"stoppedDL"}
    admin_client.post("/api/v1/queue/bulk", json={"download_ids": ["A" * 40, "B" * 40], "action": "resume"})
    assert {fakes.qbit.torrents[h]["state"] for h in ("a" * 40, "b" * 40)} == {"downloading"}


def test_client_panel_speeds_pause_all_and_slow_mode(admin_client: TestClient, fakes: Fakes) -> None:
    fakes.qbit.add_torrent("a" * 40, dlspeed=3000, upspeed=100)
    fakes.qbit.add_torrent("b" * 40, dlspeed=2000, upspeed=50)
    fakes.qbit.preferences.update({"dl_limit": 0, "up_limit": 500_000, "alt_dl_limit": 100_000, "alt_up_limit": 10_000})
    info = admin_client.get("/api/v1/downloadclient/transfer").json()
    assert (info["download_speed"], info["upload_speed"], info["upload_limit"], info["slow_mode"]) == (5000, 150, 500_000, False)

    assert admin_client.put("/api/v1/downloadclient/slow-mode", json={"on": True}).json()["slow_mode"] is True
    assert fakes.qbit.alt_speed is True
    admin_client.put("/api/v1/downloadclient/slow-mode", json={"on": True})  # already on: not toggled off
    assert fakes.qbit.alt_speed is True

    admin_client.post("/api/v1/downloadclient/pause-all")
    assert {t["state"] for t in fakes.qbit.torrents.values()} == {"stoppedDL"}
    admin_client.post("/api/v1/downloadclient/resume-all")
    assert {t["state"] for t in fakes.qbit.torrents.values()} == {"downloading"}


async def test_queue_is_kept_smallest_first(fakes: Fakes) -> None:
    """"Keep downloads smallest first": the queue refresh orders every download in qBittorrent, other apps' too, then
    leaves it alone for a minute unless a grab asks for it sooner."""
    gb = 1 << 30
    fakes.qbit.add_torrent("a" * 40, size=40 * gb, priority=1)
    fakes.qbit.add_torrent("b" * 40, size=2 * gb, priority=2, category="radarr")
    await service.refresh_queue()
    assert fakes.qbit.bottom_moves == ["b" * 40, "a" * 40]
    assert [h for h, t in sorted(fakes.qbit.torrents.items(), key=lambda kv: kv[1]["priority"])] == ["b" * 40, "a" * 40]

    fakes.qbit.add_torrent("c" * 40, size=1 * gb, priority=3)
    await service.refresh_queue()
    assert len(fakes.qbit.bottom_moves) == 2  # checked less than a minute ago
    tools.order_soon()  # what a grab does
    await service.refresh_queue()
    assert fakes.qbit.bottom_moves[2:] == ["c" * 40, "b" * 40, "a" * 40]

    update_tools(queue_smallest_first=False)
    fakes.qbit.add_torrent("d" * 40, size=1, priority=4)
    tools.order_soon()
    await service.refresh_queue()
    assert len(fakes.qbit.bottom_moves) == 5


async def test_queue_order_skips_quietly_when_queueing_is_off(fakes: Fakes) -> None:
    fakes.qbit.preferences["queueing_enabled"] = False
    fakes.qbit.add_torrent("a" * 40, size=40, priority=1)
    fakes.qbit.add_torrent("b" * 40, size=2, priority=2)
    snapshot = await service.refresh_queue()
    assert len(snapshot.items) == 2 and fakes.qbit.bottom_moves == []
    assert tools.queueing_off_logged


def test_leftovers_scan_and_delete(admin_client: TestClient, fakes: Fakes, tmp_path: Path) -> None:
    local = tmp_path / "downloads"
    (local / "mastarr-movies" / "Gone.2001").mkdir(parents=True)
    (local / "mastarr-movies" / "Gone.2001" / "Gone.2001.nfo").write_text("x")
    (local / "mastarr-movies" / "Seeding.2002").mkdir()
    (local / "mastarr-movies" / "Seeding.2002" / "Seeding.2002.nfo").write_text("x")
    (local / "elsewhere.txt").write_text("not from the scan")
    fakes.qbit.preferences["save_path"] = "/data/downloads/mastarr-movies"
    fakes.qbit.add_torrent(MOVIE, name="Seeding.2002", save_path="/data/downloads/mastarr-movies", content_path="/data/downloads/mastarr-movies/Seeding.2002")
    with session_scope() as db:
        db.add(RemotePathMappingRow(host="qbit.local", remote_path="/data/downloads/", local_path=str(local) + "/"))
    remote_path_mappings.clear_cache()

    r = admin_client.get("/api/v1/queue/leftovers")
    assert r.status_code == 200, r.text
    scan = r.json()
    assert scan["roots"] == [str(local / "mastarr-movies")]
    assert [(i["display"], i["is_folder"]) for i in scan["items"]] == [("Gone.2001", True)]
    assert scan["protected_torrents"] == 1

    # Only paths from the scan can be deleted.
    r = admin_client.post("/api/v1/queue/leftovers/delete", json={"paths": [scan["items"][0]["path"], str(local / "elsewhere.txt")]})
    assert r.json() == {"deleted": 1, "bytes": 1, "errors": []}
    assert not (local / "mastarr-movies" / "Gone.2001").exists()
    assert (local / "elsewhere.txt").exists() and (local / "mastarr-movies" / "Seeding.2002" / "Seeding.2002.nfo").exists()


async def test_an_unanswering_client_is_reported_once_and_its_return_too(fakes: Fakes) -> None:
    """What's left of QBitTools's watchdog: Mastarr can't restart qBittorrent from its container, so it says so."""
    from tests.torrenttools.conftest import alerts

    fakes.qbit.down = True
    await service.refresh_queue()
    assert not alerts()
    service._unanswered_since -= service.UNANSWERED_ALERT + timedelta(seconds=1)  # type: ignore[operator]
    await service.refresh_queue()
    await service.refresh_queue()
    assert [a[1] for a in alerts()] == ["qBittorrent isn't answering"]
    fakes.qbit.down = False
    with session_scope() as db:  # skip the client's backoff
        db.query(DownloadClientStatusRow).delete()
    await service.refresh_queue()
    assert alerts()[-1][1] == "qBittorrent is answering again"
