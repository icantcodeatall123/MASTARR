"""Download monitoring and processing (completed download handling).

Ported from Radarr src/NzbDrone.Core/Download/{TrackedDownloads/DownloadMonitoringService,DownloadProcessingService,
DownloadEventHub}.cs: every queue poll tracks the client's items and checks them for completion or failure; when one is
ready to import (or failed) the `process_monitored_downloads` command imports it (or blocklists it and searches
again), then removes imported downloads whose seeding goals are met.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from mastarr import live, settings
from mastarr.commands import commands
from mastarr.downloadclients import tracking
from mastarr.downloadclients.models import DownloadClientItem, DownloadItemStatus
from mastarr.downloadclients.tracking import TrackedDownloadState, tracked_downloads
from mastarr.indexers.base import db_call
from mastarr.models import DownloadClientRow
from mastarr.settings.sections import DownloadClientsConfig, MediaManagementSettings

log = logging.getLogger(__name__)

PROCESS_COMMAND = "process_monitored_downloads"


def track_items(db: Session, client_id: int, items: list[DownloadClientItem]) -> dict[str, dict[str, Any]]:
    """DownloadMonitoringService.ProcessClientDownloads: track each item and check it for completion or failure."""
    out: dict[str, dict[str, Any]] = {}
    trackable = []
    for item in items:
        try:
            tracked = tracked_downloads.track(db, client_id, item)
            if tracked.state in (TrackedDownloadState.Downloading, TrackedDownloadState.ImportBlocked):
                tracking.failed_check(db, tracked)
                tracking.completed_check(db, tracked)
            if tracking.is_trackable(db, tracked):
                trackable.append(tracked)
            out[item.download_id] = tracked.to_dict()
        except Exception:  # noqa: BLE001
            log.exception("Couldn't process tracked download %s", item.title)
    tracked_downloads.update_trackable(trackable)
    tracked_downloads.prune(client_id, {item.download_id.upper() for item in items})
    handling = settings.get(db, MediaManagementSettings).copied_download_handling
    if any(t.state == TrackedDownloadState.FailedPending or (t.state == TrackedDownloadState.ImportPending and tracking.import_due(t)) for t in trackable) or any(
        t.state == TrackedDownloadState.Imported and not t.download_item.removed and (t.download_item.can_be_removed or _copied_removable(t, handling))
        for t in tracked_downloads.all()
    ):
        try:
            commands.push(PROCESS_COMMAND, {}, trigger="system")
        except (RuntimeError, KeyError):
            pass  # the command queue isn't running (tests that drive the monitor directly)
    return out


async def process_monitored_downloads(_body: dict[str, Any] | None = None) -> str:
    """DownloadProcessingService.Execute(ProcessMonitoredDownloadsCommand)."""

    cdh = await db_call(lambda db: settings.get(db, DownloadClientsConfig).enable_completed_download_handling)
    imported = failed = 0
    searches: list[tracking.Redownload] = []
    for tracked in [t for t in tracked_downloads.all() if t.is_trackable]:
        try:
            # Process completed items followed by failed, this allows failed imports to have
            # their state changed and be processed immediately instead of the next execution.
            if cdh and tracked.state == TrackedDownloadState.ImportPending and tracking.import_due(tracked):
                # the queue checks every few seconds: only an import that happens stays on the live line
                with live.doing(f"Importing {tracked.download_item.title}") as activity:
                    done = await db_call(lambda db, t=tracked: tracking.completed_import(db, t))
                    activity.forget = not done
                    if done:
                        live.step("Imported")
                if done:
                    imported += 1
                    await _mark_imported(tracked)
            if tracked.state == TrackedDownloadState.FailedPending:
                with live.doing(f"Blocklisting {tracked.download_item.title}"):
                    live.step("The download failed: searching again")
                    redownload = await db_call(lambda db, t=tracked: tracking.process_failed(db, t))
                failed += 1
                await _remove_failed(tracked)
                if redownload is not None and redownload not in searches:
                    searches.append(redownload)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't process tracked download %s", tracked.download_item.title)
    await _remove_completed()
    await _remove_copied()
    for redownload in searches:
        tracking.push_redownload(redownload)
    downloads_monitor_wake()
    return f"{imported} imported, {failed} failed"


async def _client_for(client_id: int) -> tuple[Any, DownloadClientRow | None]:
    from mastarr.downloadclients import service as downloads

    def load(db: Session) -> tuple[Any, DownloadClientRow | None]:
        row = db.get(DownloadClientRow, client_id)
        if row is None:
            return None, None
        return downloads.build(downloads.to_definition(row), db), row

    return await db_call(load)


async def _mark_imported(tracked: tracking.TrackedDownload) -> None:
    """DownloadEventHub.Handle(DownloadCompletedEvent): MarkItemAsImported."""
    client, _ = await _client_for(tracked.download_client)
    if client is not None:
        await client.mark_item_as_imported(tracked.download_item, "tv" if tracked.remote_episode is not None else "movie")


async def _remove_failed(tracked: tracking.TrackedDownload) -> None:
    """DownloadEventHub.Handle(DownloadFailedEvent)."""
    item = tracked.download_item
    if item.removed or not item.can_be_removed:
        return
    client, row = await _client_for(tracked.download_client)
    if client is None or row is None or not row.remove_failed_downloads:
        return
    await _remove(client, tracked)


async def _remove_completed() -> None:
    """RemoveCompletedDownloads + DownloadEventHub.Handle(DownloadCanBeRemovedEvent/DownloadCompletedEvent)."""
    for tracked in tracked_downloads.all():
        item = tracked.download_item
        if tracked.state != TrackedDownloadState.Imported or item.removed or not item.can_be_removed or item.status == DownloadItemStatus.DOWNLOADING:
            continue
        client, row = await _client_for(tracked.download_client)
        if client is None or row is None or not row.remove_completed_downloads:
            continue
        await _remove(client, tracked)


def _copied_removable(tracked: tracking.TrackedDownload, handling: str) -> bool:
    """Media Management > "Downloads that had to be copied" (Mastarr's addition for a library on a NAS, where hardlinks
    don't work): an imported download whose files were copied goes once imported, or once it reached its seeding goals."""
    item = tracked.download_item
    if tracked.import_item is None or not tracked.import_item.imported_by_copy or item.status == DownloadItemStatus.DOWNLOADING:
        return False
    return handling == "remove" or (handling == "seeding_goals" and item.seeding_done)


async def _remove_copied() -> None:
    handling = await db_call(lambda db: settings.get(db, MediaManagementSettings).copied_download_handling)
    if handling == "keep":
        return
    for tracked in tracked_downloads.all():
        item = tracked.download_item
        if tracked.state != TrackedDownloadState.Imported or item.removed or not _copied_removable(tracked, handling):
            continue
        client, _ = await _client_for(tracked.download_client)
        if client is None or client.is_protected(item.tags):
            continue
        log.info("Removing %s: imported by copying it (%s)", item.title, "after import" if handling == "remove" else "seeding goals reached")
        await _remove(client, tracked)


async def _remove(client: Any, tracked: tracking.TrackedDownload) -> None:
    try:
        # The library copy is a hardlink or a copy, so the download's data can go.
        await client.remove_item(tracked.download_item.download_id, True)
        tracked.download_item.removed = True
        log.info("Removed %s from %s", tracked.download_item.title, client.definition.name)
    except Exception:  # noqa: BLE001
        log.exception("Couldn't remove item %s from client", tracked.download_item.title)


def downloads_monitor_wake() -> None:
    from mastarr.downloadclients.monitor import monitor

    monitor.wake()


def register() -> None:
    from mastarr.mediafiles import unpack

    commands.register(PROCESS_COMMAND, "Process monitored downloads", process_monitored_downloads, live=False)
    unpack.on_done = downloads_monitor_wake  # an unpacked download is imported straight away
