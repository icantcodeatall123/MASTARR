"""The QBitTools torrent tools wired into Mastarr.

Mirrors QBitTools TorrentToolsService.cs: stalled/slow sampling on every queue refresh (QBitTools samples once a minute; every
client, since each reports its state in qBittorrent's words), removal with a history entry and a notification, and for
qBittorrent the RAR check every 20 seconds, queue ordering and the leftover scan. Where QBitTools marks a download failed in
Radarr/Sonarr, a download Mastarr grabbed fails the same way (blocklist, search again); anything else gets a "failed"
history event.
TODO(ref): QBitTools's watchdog and crash restarts aren't ported: Mastarr runs in its own container and can't restart
the torrent client.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history, notifications
from mastarr import settings as app_settings
from mastarr.core.ospath import OsPath
from mastarr.db import utcnow
from mastarr.downloadclients import service as downloads
from mastarr.downloadclients.base import TorrentClient
from mastarr.downloadclients.exceptions import DownloadClientException
from mastarr.downloadclients.models import DownloadClientItem
from mastarr.downloadclients.qbittorrent.client import QBittorrent
from mastarr.downloadclients.qbittorrent.proxy import QueueingDisabledException
from mastarr.indexers.base import db_call
from mastarr.models import GrabRow, HistoryEventType
from mastarr.settings.sections import TorrentToolsSettings
from mastarr.torrenttools import leftovers, queue_order, rar
from mastarr.torrenttools.stall import StallRules, TorrentCleanupTracker, TorrentSample

log = logging.getLogger(__name__)

RAR_INTERVAL = 20.0  # seconds (QBitTools PortInterval)
ORDER_INTERVAL = 60.0  # seconds between automatic queue order checks


@dataclass
class TorrentTools:
    tracker: TorrentCleanupTracker = field(default_factory=TorrentCleanupTracker)
    rar_clean: set[str] = field(default_factory=set)
    last_rar_check: float = 0.0
    last_scan: leftovers.LeftoverScan | None = None
    last_order_check: float = 0.0
    queueing_off_logged: bool = False
    pinned: list[str] = field(default_factory=list)  # hashes sent to the top from the queue page, top first

    # -- queue refresh hook ----------------------------------------------------------------------------

    async def on_queue(self, client: TorrentClient, items: list[DownloadClientItem]) -> tuple[dict[str, dict[str, str]], set[str]]:
        """Flags for stalled/slow downloads, and the ids removed (by automatic cleanup or the RAR guard)."""
        config: TorrentToolsSettings = await db_call(lambda db: app_settings.get(db, TorrentToolsSettings))
        protected = downloads.protected_tags(config)
        removed: set[str] = set()

        rules = StallRules(config.stalled_minutes, config.slow_minutes, config.slow_min_speed, config.skip_above_percent, protected, config.no_seeders_minutes, config.stuck_minutes)
        samples = [TorrentSample(i.download_id, i.state or "", i.progress, i.downloaded, i.time_active, i.seeds, tuple(i.tags), i.swarm_seeds, i.availability) for i in items]
        candidates = self.tracker.evaluate(samples, rules, utcnow())
        flags = {c.hash: {"kind": c.kind, "reason": c.reason} for c in candidates}
        if config.auto_remove_stalled and candidates:
            by_id = {i.download_id: i for i in items}
            for c in candidates:
                if await self._remove(client, by_id[c.hash], c.reason, config.remove_delete_files, "stalled"):
                    removed.add(c.hash)
                    flags.pop(c.hash, None)
            if removed:
                names = [by_id[h].title for h in removed]
                body = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
                title = "Removed a download that wasn't going anywhere" if len(names) == 1 else f"Removed {len(names)} downloads that weren't going anywhere"
                await notifications.alert("stalled", title, body, level="info", link="/activity/history")

        if not isinstance(client, QBittorrent):
            return flags, removed
        if config.rar_guard and time.monotonic() - self.last_rar_check >= RAR_INTERVAL:
            self.last_rar_check = time.monotonic()
            remaining = [i for i in items if i.download_id not in removed and not any(t.lower() in protected for t in i.tags)]
            removed |= await self._check_rar(client, remaining)
        if config.queue_smallest_first:
            await self._keep_in_size_order(client)
        return flags, removed

    async def _check_rar(self, client: QBittorrent, items: list[DownloadClientItem]) -> set[str]:
        """QBitTools CheckRarAsync: file lists of every torrent not yet known to be clean; a torrent still fetching
        metadata has no file list yet and is looked at again next time."""
        self.rar_clean &= {i.download_id for i in items}
        deleted: set[str] = set()
        try:
            proxy = await client.selector.get_proxy(client.settings)
            for item in items:
                if item.download_id in self.rar_clean:
                    continue
                files = await proxy.get_torrent_files(item.download_id.lower(), client.settings)
                if not files:
                    continue
                finding = rar.inspect([rar.FileEntry(f.name, f.size, f.priority) for f in files])
                if finding is None:
                    self.rar_clean.add(item.download_id)
                    continue
                reason = f"Deleted: {finding.reason}, which can't be imported"
                if await self._remove(client, item, reason, True, "rar"):
                    deleted.add(item.download_id)
                    await notifications.alert("rar_guard", "Deleted a RAR release", f"{item.title}\n{finding.reason}", level="warning", link="/activity/history")
        except DownloadClientException as e:
            log.warning("RAR check failed: %s", e)
        return deleted

    async def _remove(self, client: TorrentClient, item: DownloadClientItem, reason: str, delete_files: bool, source: str) -> bool:
        try:
            await client.remove_item(item.download_id, delete_files)
        except DownloadClientException as e:
            log.warning("Couldn't remove %s: %s", item.title, e)
            return False
        self.tracker.forget(item.download_id)
        log.info("Removed torrent %s: %s", item.title, reason)

        def record(db: Session) -> Any:
            # a grabbed download fails like Radarr's failed downloads (blocklist, search again); a RAR release is searched
            # again whatever Redownload failed says, even one Mastarr didn't grab (Search again after deleting a RAR release)
            from mastarr.downloadclients.tracking import _grab_history, handle_removed_by_tools, rar_search_again, search_again_for

            again = source == "rar" and rar_search_again(db)
            if _grab_history(db, item.download_id):
                return handle_removed_by_tools(db, item.download_id, reason, force_redownload=again)
            redownload = search_again_for(db, client.definition.id, item, reason) if again else None
            grab = _grab_for(db, item)
            if grab is not None:
                grab.status, grab.message = "failed", reason[:2000]
            history.record(
                db,
                HistoryEventType.FAILED,
                item.title,
                media_type=grab.media_type if grab is not None else None,
                quality=grab.quality if grab is not None else None,
                download_id=item.download_id,
                data={"message": reason, "source": source, "deleted_files": delete_files, "download_client": client.definition.name},
            )
            return redownload

        from mastarr.downloadclients.tracking import push_redownload

        push_redownload(await db_call(record))
        return True

    # -- queue order -----------------------------------------------------------------------------------

    async def sort_smallest_first(self, client: QBittorrent) -> queue_order.QueueSortResult:
        """QBitTools TorrentQueue.SortBySizeAsync: every download in qBittorrent's queue, smallest first."""
        self.last_order_check = time.monotonic()
        proxy = await client.selector.get_proxy(client.settings)
        if not (await proxy.get_config(client.settings)).queueing_enabled:
            raise QueueingDisabledException("Torrent queueing is off in qBittorrent (Options > BitTorrent > Torrent Queueing), so there's no queue to order")
        torrents = await proxy.get_torrents(client.settings)
        waiting = {t.hash.lower() for t in queue_order.downloads(torrents)}
        self.pinned = [h for h in self.pinned if h in waiting]  # finished or removed ones drop out
        wanted = queue_order.smallest_first(torrents, self.pinned)
        if queue_order.is_smallest_first(torrents, self.pinned):
            return queue_order.QueueSortResult(len(wanted), changed=False, in_order=True)
        # Each move puts a torrent below all the others, so moving them smallest first leaves the smallest on top.
        for torrent in wanted:
            await proxy.move_torrent_to_bottom_in_queue(torrent.hash, client.settings)
        after = await proxy.get_torrents(client.settings)
        return queue_order.QueueSortResult(len(wanted), changed=True, in_order=queue_order.is_smallest_first(after, self.pinned))

    def pin(self, download_ids: list[str]) -> None:
        """Downloads sent to the top: the size order keeps them there, above the ones sent before."""
        ids = [i.lower() for i in download_ids]
        self.pinned = ids + [h for h in self.pinned if h not in ids]

    def order_soon(self) -> None:
        """A download was just added: put the queue back in size order at the next queue refresh."""
        self.last_order_check = 0.0

    async def _keep_in_size_order(self, client: QBittorrent) -> None:
        """"Keep downloads smallest first" (Mastarr's addition to QBitTools's button): at most once a minute, or right after
        a grab, put the queue back in size order when something changed it."""
        if self.last_order_check and time.monotonic() - self.last_order_check < ORDER_INTERVAL:
            return
        try:
            result = await self.sort_smallest_first(client)
        except QueueingDisabledException as e:
            if not self.queueing_off_logged:
                log.info("Not ordering the download queue: %s", e)
                self.queueing_off_logged = True
            return
        except DownloadClientException as e:
            log.warning("Couldn't order the download queue: %s", e)
            return
        self.queueing_off_logged = False
        if result.changed:
            log.info("Ordered qBittorrent's download queue smallest first (%d downloads)", result.downloads)

    # -- leftovers ---------------------------------------------------------------------------------------

    async def _protected_now(self, client: QBittorrent) -> tuple[set[str], int]:
        proxy = await client.selector.get_proxy(client.settings)
        torrents = await proxy.get_torrents(client.settings)
        host = client.settings.host

        def local(path: str | None) -> str | None:
            return client.mapper.remap_remote_to_local(host, OsPath(path)).full_path if path else None

        return leftovers.protected_paths([(local(t.content_path), local(t.save_path), t.name) for t in torrents]), len(torrents)

    async def scan_leftovers(self, client: QBittorrent) -> leftovers.LeftoverScan:
        """QBitTools DownloadJanitor.ScanAsync: qBittorrent's save folders (default, incomplete, every category)."""
        proxy = await client.selector.get_proxy(client.settings)
        config = await proxy.get_config(client.settings)
        remote: list[str] = [config.save_path] if config.save_path else []
        if config.temp_path_enabled and config.temp_path:
            remote.append(config.temp_path)
        default = OsPath(config.save_path)
        for name, label in (await proxy.get_labels(client.settings)).items():
            if label.save_path.strip():
                path = OsPath(label.save_path)
                remote.append((path if path.is_rooted else default + path).full_path)
            elif config.save_path:
                # Mastarr: a category without its own folder saves to <default save path>/<category> under
                # automatic torrent management, so that folder is a save folder too.
                remote.append((default + OsPath(name)).full_path)
        roots: list[str] = []
        for path in remote:
            local = leftovers.normal(client.mapper.remap_remote_to_local(client.settings.host, OsPath(path)).full_path)
            if local not in roots:
                roots.append(local)
        roots = [r for r in roots if os.path.isdir(r)]
        skipped = [r for r in roots if leftovers.too_broad(r)]
        roots = [r for r in roots if r not in skipped]
        protected, count = await self._protected_now(client)
        items = await asyncio.to_thread(leftovers.find, roots, protected)
        self.last_scan = leftovers.LeftoverScan(roots, items, count, skipped)
        return self.last_scan

    async def delete_leftovers(self, client: QBittorrent, paths: list[str]) -> leftovers.DeleteResult:
        """Only paths from the last scan can be deleted; the torrent list is checked again first."""
        if self.last_scan is None:
            return leftovers.DeleteResult(errors=["Scan for leftovers first"])
        wanted = set(paths)
        items = [i for i in self.last_scan.items if i.path in wanted]
        protected, _ = await self._protected_now(client)
        result = await asyncio.to_thread(leftovers.delete, items, protected)
        log.info("Deleted %d download leftover(s), %d bytes", result.deleted, result.bytes)
        done = {i.path for i in items}
        self.last_scan.items = [i for i in self.last_scan.items if i.path not in done]
        return result


def _grab_for(db: Session, item: DownloadClientItem) -> GrabRow | None:
    for tag in item.tags:
        if (m := downloads.GRAB_TAG.match(tag)) is not None and (grab := db.get(GrabRow, int(m.group(1)))) is not None:
            return grab
    return db.query(GrabRow).filter(GrabRow.download_id == item.download_id).order_by(GrabRow.id.desc()).first()


tools = TorrentTools()


def reset() -> None:
    """Tests: forget all in-memory state (in place, so references to `tools` stay valid)."""
    tools.__init__()  # type: ignore[misc]
