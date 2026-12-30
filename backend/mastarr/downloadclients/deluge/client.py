"""Deluge download client.

Ported from Radarr src/NzbDrone.Core/Download/Clients/Deluge/Deluge.cs. Mastarr keeps Radarr's movie category and
Sonarr's TV category on one client as two labels (Deluge's Label plugin); with neither set, every torrent is shown.
TODO(ref): Radarr's recent/older priority (core.queue_top) needs release dates at grab time.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from mastarr.core.ospath import OsPath
from mastarr.downloadclients.base import (
    DownloadClientDefinition,
    TorrentClient,
)
from mastarr.downloadclients.deluge.proxy import (
    DelugeException,
    DelugeProxy,
    DelugeTorrent,
)
from mastarr.downloadclients.deluge.proxy import DelugeTorrentStatus as Status
from mastarr.downloadclients.deluge.proxy import proxy as default_proxy
from mastarr.downloadclients.exceptions import (
    DownloadClientAuthenticationException,
    DownloadClientException,
    DownloadClientUnavailableException,
)
from mastarr.downloadclients.models import (
    DownloadClientInfo,
    DownloadClientItem,
    DownloadItemStatus,
    TorrentSeedConfiguration,
    TransferInfo,
)
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import DelugeSettings
from mastarr.indexers.base import ValidationFailure

log = logging.getLogger(__name__)

# Deluge web UIs that lost their daemon return torrents without a hash or name: reconnect once, then warn
_reconnected: set[str] = set()


def state_of(torrent: DelugeTorrent) -> str:
    """The torrent's state in qBittorrent's words (the queue page and the stall tracker read those)."""
    done = torrent.is_finished
    match torrent.state:
        case Status.ERROR:
            return "error"
        case Status.PAUSED:
            return "pausedUP" if done else "pausedDL"
        case Status.QUEUED:
            return "queuedUP" if done else "queuedDL"
        case Status.CHECKING | "Allocating":
            return "checkingUP" if done else "checkingDL"
        case Status.SEEDING:
            return "uploading" if torrent.upload_payload_rate > 0 else "stalledUP"
        case Status.DOWNLOADING:
            if torrent.total_size == 0:
                return "metaDL"
            return "downloading" if torrent.download_payload_rate > 0 else "stalledDL"
        case "Moving":
            return "moving"
    return torrent.state.lower()


class Deluge(TorrentClient):
    name = "Deluge"
    settings: DelugeSettings

    def __init__(self, definition: DownloadClientDefinition, mapper: RemotePathMapper, protected_tags: frozenset[str] = frozenset(), proxy: DelugeProxy | None = None) -> None:
        super().__init__(definition, mapper, protected_tags)
        self.proxy = proxy or default_proxy

    # -- grabbing --

    async def _added(self, actual: str | None, what: str, media_type: str, seed: TorrentSeedConfiguration | None) -> str:
        if not actual or not actual.strip():
            raise DownloadClientException(f"Deluge failed to add {what}")
        await self.proxy.set_torrent_seeding_configuration(actual, seed, self.settings)
        label = self.settings.category_for(media_type)
        if label:
            await self.proxy.set_torrent_label(actual, label, self.settings)
        return actual.upper()

    async def add_from_magnet_link(
        self, hash_: str, magnet_link: str, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        actual = await self.proxy.add_torrent_from_magnet(magnet_link, self.settings)
        return await self._added(actual, f"magnet {magnet_link}", self.media_type_for(category, media_type), seed)

    async def add_from_torrent_file(
        self, hash_: str, filename: str, content: bytes, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        actual = await self.proxy.add_torrent_from_file(filename, content, self.settings)
        return await self._added(actual, f"torrent {filename}", self.media_type_for(category, media_type), seed)

    # -- the queue (GetItems) --

    async def _torrents(self) -> list[tuple[DelugeTorrent, str | None]]:
        labels = self.settings.categories()
        if not labels:
            return [(t, None) for t in await self.proxy.get_torrents(self.settings)]
        seen: dict[str, tuple[DelugeTorrent, str | None]] = {}
        for label in labels:
            for torrent in await self.proxy.get_torrents(self.settings, label):
                seen.setdefault(torrent.hash.lower(), (torrent, label))
        return list(seen.values())

    async def get_items(self) -> list[DownloadClientItem]:
        s = self.settings
        info = self.client_info(bool(s.movie_imported_category or s.tv_imported_category))
        items = []
        ignored = 0
        for torrent, label in await self._torrents():
            # Ignore torrents without a hash or name, but track to log a single warning for all invalid torrents as
            # well as reconnect to the Daemon.
            if not torrent.hash.strip() or not torrent.name.strip():
                ignored += 1
                continue
            item = DownloadClientItem(
                download_id=torrent.hash.upper(),
                title=torrent.name,
                category=label,
                download_client_info=info,
                output_path=self.mapper.remap_remote_to_local(s.host, OsPath(torrent.save_path)) + torrent.name,
                remaining_size=torrent.total_size - torrent.total_done,
                seed_ratio=torrent.ratio,
                total_size=torrent.total_size,
                state=state_of(torrent),
                progress=torrent.progress / 100,
                download_speed=torrent.download_payload_rate,
                upload_speed=torrent.upload_payload_rate,
                seeds=torrent.num_seeds,
                swarm_seeds=torrent.total_seeds,
                availability=torrent.distributed_copies,
                leechers=torrent.num_peers,
                added_on=int(torrent.time_added) or None,
                downloaded=torrent.total_done,
                time_active=torrent.active_time,
                queue_position=torrent.queue + 1 if torrent.queue >= 0 else None,
            )
            if 0 <= torrent.eta <= 365 * 24 * 3600:
                item.remaining_time = timedelta(seconds=torrent.eta)
            if torrent.state == Status.ERROR:
                item.status = DownloadItemStatus.WARNING
                item.message = f"Deluge is reporting an error{f': {torrent.message}' if torrent.message.strip() else ''}"
            elif torrent.is_finished and torrent.state != Status.CHECKING:
                item.status = DownloadItemStatus.COMPLETED
                item.remaining_time = timedelta(0)
            elif torrent.state == Status.QUEUED:
                item.status = DownloadItemStatus.QUEUED
            elif torrent.state == Status.PAUSED:
                item.status = DownloadItemStatus.PAUSED
            else:
                item.status = DownloadItemStatus.DOWNLOADING
            # Here we detect if Deluge is managing the torrent and whether the seed criteria has been met.
            item.seeding_done = (
                torrent.is_auto_managed and torrent.stop_at_ratio and torrent.ratio >= torrent.stop_ratio and torrent.state == Status.PAUSED and not self.is_protected(item.tags)
            )
            item.can_move_files = item.can_be_removed = info.remove_completed_downloads and item.seeding_done
            items.append(item)

        key = self.proxy.base_url(s)
        if ignored:
            if key in _reconnected:
                log.warning(
                    "%d torrent(s) were ignored because they did not have a hash or title. Deluge may have disconnected from it's daemon. "
                    "If you continue to see this error, check Deluge for invalid torrents.",
                    ignored,
                )
            else:
                _reconnected.add(key)
                await self.proxy.reconnect_to_daemon(s)
        else:
            _reconnected.discard(key)
        return items

    async def remove_item(self, download_id: str, delete_data: bool) -> None:
        await self.proxy.remove_torrent(download_id.lower(), delete_data, self.settings)

    async def pause_item(self, download_id: str) -> None:
        await self.proxy.pause([download_id.lower()], self.settings)

    async def resume_item(self, download_id: str) -> None:
        await self.proxy.resume([download_id.lower()], self.settings)

    async def move_to_top(self, download_ids: list[str]) -> None:
        for download_id in reversed(download_ids):
            await self.proxy.queue_top([download_id.lower()], self.settings)

    async def transfer(self) -> TransferInfo:
        status = await self.proxy.session_status(self.settings)
        config = await self.proxy.get_config(self.settings)

        def kib(value: object) -> int:  # Deluge counts KiB/s, -1 for none
            return int(float(value)) * 1024 if value is not None and float(value) > 0 else 0  # type: ignore[arg-type]

        return TransferInfo(
            download_speed=int(status.get("payload_download_rate") or 0),
            upload_speed=int(status.get("payload_upload_rate") or 0),
            download_limit=kib(config.get("max_download_speed")),
            upload_limit=kib(config.get("max_upload_speed")),
        )

    async def mark_item_as_imported(self, item: DownloadClientItem, media_type: str) -> None:
        """Deluge.MarkItemAsImported: move the torrent to the post-import label."""
        s = self.settings
        imported = s.tv_imported_category if media_type == "tv" else s.movie_imported_category
        if not imported or imported == s.category_for(media_type):
            return
        try:
            await self.proxy.set_torrent_label(item.download_id.lower(), imported, s)
        except DownloadClientException:
            log.warning('Failed to set torrent post-import label "%s" for %s in Deluge. Does the label exist?', imported, item.title)

    async def get_status(self) -> DownloadClientInfo:
        s = self.settings
        config = await self.proxy.get_config(s)
        roots: list[OsPath] = []
        for media in ("movie", "tv"):
            label = None
            if s.category_for(media):
                try:
                    label = await self.proxy.get_label_options(s.category_for(media), s)
                except DelugeException:
                    label = None
            if s.completed_directory.strip():
                dest = OsPath(s.completed_directory)
            elif s.download_directory.strip():
                dest = OsPath(s.download_directory)
            elif label is not None and label.apply_move_completed and label.move_completed:
                # if label exists and a label completed path exists and is enabled use it instead of global
                dest = OsPath(label.move_completed_path)
            elif str(config.get("move_completed", False)) == "True":
                dest = OsPath(config.get("move_completed_path"))
            else:
                dest = OsPath(config.get("download_location"))
            if not dest.is_empty:
                remapped = self.mapper.remap_remote_to_local(s.host, dest)
                if remapped not in roots:
                    roots.append(remapped)
        return DownloadClientInfo(is_localhost=s.host in ("127.0.0.1", "localhost"), output_root_folders=roots)

    async def get_version(self) -> str:
        return await self.proxy.get_version(self.settings)

    # -- test --

    async def test(self) -> list[ValidationFailure]:
        failure = await self._test_connection()
        if failure is not None:
            return [failure]
        failures = []
        for check in (self._test_category, self._test_get_torrents):
            result = await check()
            if result is not None:
                failures.append(result)
        return failures

    async def _test_connection(self) -> ValidationFailure | None:
        try:
            await self.proxy.get_version(self.settings)
        except DownloadClientAuthenticationException as e:
            log.error("%s", e)
            return ValidationFailure("password", "Authentication Failure", detailed_description="Please verify Deluge's web UI password.")
        except DownloadClientUnavailableException as e:
            log.error("Unable to test connection: %s", e)
            return ValidationFailure("host", "Unable to connect to Deluge", detailed_description="Please verify the hostname and port.")
        except Exception as e:  # noqa: BLE001
            log.error("Failed to test connection", exc_info=True)
            return ValidationFailure("host", "Unable to connect to Deluge", detailed_description=str(e))
        return None

    async def _test_category(self) -> ValidationFailure | None:
        s = self.settings
        wanted = [(f, getattr(s, f)) for f in ("movie_category", "tv_category", "movie_imported_category", "tv_imported_category") if getattr(s, f)]
        if not wanted:
            return None
        methods = await self.proxy.get_methods(s)
        if not any(m.startswith("label.") for m in methods):
            return ValidationFailure(
                "movie_category", "Label plugin not activated", detailed_description="You must have the Label plugin enabled in Deluge to use categories."
            )
        labels = await self.proxy.get_available_labels(s)
        for field_name, label in wanted:
            if label in labels:
                continue
            await self.proxy.add_label(label, s)
            labels = await self.proxy.get_available_labels(s)
            if label not in labels:
                return ValidationFailure(field_name, "Configuration of label failed", detailed_description="Mastarr was unable to add the label to Deluge.")
        return None

    async def _test_get_torrents(self) -> ValidationFailure | None:
        try:
            await self.proxy.get_torrents(self.settings)
        except Exception as e:  # noqa: BLE001
            log.error("Unable to get torrents", exc_info=True)
            return ValidationFailure("", f"Failed to get the list of torrents: {e}")
        return None
