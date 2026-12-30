"""Transmission download client.

Ported from Radarr src/NzbDrone.Core/Download/Clients/Transmission/{TransmissionBase,Transmission}.cs. Mastarr keeps
Radarr's movie category and Sonarr's TV category on one client: a torrent is Mastarr's when it has one of the labels
(Transmission 4+), or is under one of the directories, or else under a category subfolder of the download folder.
With no category or directory set, every torrent is shown.
TODO(ref): Radarr's recent/older priority (queue-move-top) needs release dates at grab time.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

import regex

from mastarr.core.ospath import OsPath
from mastarr.downloadclients.base import (
    DownloadClientDefinition,
    TorrentClient,
)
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
from mastarr.downloadclients.settings import TransmissionSettings
from mastarr.downloadclients.transmission.proxy import (
    TransmissionConfig,
    TransmissionProxy,
    TransmissionTorrent,
)
from mastarr.downloadclients.transmission.proxy import (
    TransmissionTorrentStatus as Status,
)
from mastarr.downloadclients.transmission.proxy import proxy as default_proxy
from mastarr.indexers.base import ValidationFailure

log = logging.getLogger(__name__)

# HasClientVersion / ValidateVersion: the version number outside any parentheses ("4.0.5 (a6fe2a64aa)")
_VERSION = regex.compile(r"(?<!\(|(\d|\.)+)(\d|\.)+(?!\)|(\d|\.)+)")
MIN_VERSION = (2, 40)


def parse_version(raw: str) -> tuple[int, ...]:
    match = _VERSION.search(raw or "")
    if not match:
        raise DownloadClientException(f"Unknown Transmission version: {raw!r}")
    return tuple(int(p) for p in match.group(0).strip(".").split(".") if p)


def state_of(torrent: TransmissionTorrent) -> str:
    """The torrent's state in qBittorrent's words (the queue page and the stall tracker read those)."""
    done = torrent.left_until_done == 0 and torrent.total_size > 0
    if torrent.error_string.strip():
        return "error"
    if torrent.status in (Status.CHECK, Status.CHECK_WAIT):
        return "checkingUP" if done else "checkingDL"
    if torrent.status == Status.QUEUED:
        return "queuedDL"
    if torrent.status == Status.SEEDING_WAIT:
        return "queuedUP"
    if torrent.status == Status.SEEDING:
        return "uploading" if torrent.rate_upload > 0 else "stalledUP"
    if torrent.status == Status.DOWNLOADING:
        if torrent.metadata_percent_complete < 1:
            return "metaDL"
        return "downloading" if torrent.rate_download > 0 else "stalledDL"
    return "stoppedUP" if done else "stoppedDL"


class Transmission(TorrentClient):
    name = "Transmission"
    settings: TransmissionSettings

    def __init__(self, definition: DownloadClientDefinition, mapper: RemotePathMapper, protected_tags: frozenset[str] = frozenset(), proxy: TransmissionProxy | None = None) -> None:
        super().__init__(definition, mapper, protected_tags)
        self.proxy = proxy or default_proxy
        self._config: TransmissionConfig | None = None

    async def _get_config(self) -> TransmissionConfig:
        """Lazy<TransmissionConfig>: fetched once per client."""
        if self._config is None:
            self._config = await self.proxy.get_config(self.settings)
        return self._config

    async def supports_labels(self) -> bool:
        """Transmission 4.0 added labels."""
        return parse_version(await self.proxy.get_client_version(self.settings)) >= (4, 0)

    # -- grabbing --

    async def _download_directory(self, media_type: str) -> str | None:
        """GetDownloadDirectory."""
        directory = self.settings.directory_for(media_type)
        if directory:
            return directory
        category = self.settings.category_for(media_type)
        if not category:
            return None
        return f"{(await self._get_config()).download_dir.rstrip('/')}/{category}"

    async def _added(self, hash_: str, seed: TorrentSeedConfiguration | None) -> str:
        await self.proxy.set_torrent_seeding_configuration(hash_.lower(), seed, self.settings)
        return hash_

    async def add_from_magnet_link(
        self, hash_: str, magnet_link: str, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        media = self.media_type_for(category, media_type)
        await self.proxy.add_torrent_from_url(magnet_link, await self._download_directory(media), self.settings.category_for(media), self.settings)
        return await self._added(hash_, seed)

    async def add_from_torrent_file(
        self, hash_: str, filename: str, content: bytes, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        media = self.media_type_for(category, media_type)
        await self.proxy.add_torrent_from_data(content, await self._download_directory(media), self.settings.category_for(media), self.settings)
        return await self._added(hash_, seed)

    # -- the queue (GetItems) --

    def _category(self, torrent: TransmissionTorrent, output_path: OsPath, labels: bool) -> tuple[bool, str | None]:
        """Whether the torrent is Mastarr's, and its category: TransmissionBase.GetItems' filter for each media type
        with a category or directory set."""
        s = self.settings
        configured = [m for m in ("movie", "tv") if s.category_for(m) or s.directory_for(m)]
        if not configured:
            return True, None
        for media in configured:
            category, directory = s.category_for(media), s.directory_for(media)
            if category and labels and torrent.labels:
                if category.lower() in {label.lower() for label in torrent.labels}:
                    return True, category
            elif directory:
                if OsPath(directory).contains(output_path):
                    return True, category or None
            elif category and category in regex.split(r"[\\/]", output_path.full_path):
                return True, category
        return False, None

    async def get_items(self) -> list[DownloadClientItem]:
        s = self.settings
        torrents = await self.proxy.get_torrents(None, s)
        labels = bool(s.categories()) and await self.supports_labels()
        info = self.client_info(bool(s.movie_imported_category or s.tv_imported_category) and labels)
        items = []
        for torrent in torrents:
            output_path = OsPath(torrent.download_dir)
            mine, category = self._category(torrent, output_path, labels)
            if not mine:
                continue
            output_path = self.mapper.remap_remote_to_local(s.host, output_path)
            item = DownloadClientItem(
                download_id=torrent.hash_string.upper(),
                category=category,
                title=torrent.name,
                download_client_info=info,
                output_path=output_path + torrent.name.replace(":", "_"),
                total_size=torrent.total_size,
                remaining_size=torrent.left_until_done,
                seed_ratio=0 if torrent.downloaded_ever <= 0 else torrent.uploaded_ever / torrent.downloaded_ever,
                state=state_of(torrent),
                progress=torrent.percent_done,
                download_speed=torrent.rate_download,
                upload_speed=torrent.rate_upload,
                seeds=torrent.peers_sending_to_us,
                leechers=torrent.peers_getting_from_us,
                added_on=torrent.added_date or None,
                tags=list(torrent.labels),
                downloaded=torrent.downloaded_ever,
                time_active=torrent.seconds_downloading,
                queue_position=torrent.queue_position if torrent.status in (Status.QUEUED, Status.DOWNLOADING) else None,
            )
            if 0 <= torrent.eta <= 365 * 24 * 3600:
                item.remaining_time = timedelta(seconds=torrent.eta)

            if torrent.error_string.strip():
                item.status = DownloadItemStatus.WARNING
                item.message = f"Transmission is reporting an error: {torrent.error_string}"
            elif torrent.total_size == 0:
                item.status = DownloadItemStatus.QUEUED
            elif torrent.left_until_done == 0 and torrent.status in (Status.STOPPED, Status.SEEDING, Status.SEEDING_WAIT):
                item.status = DownloadItemStatus.COMPLETED
            elif torrent.is_finished and torrent.status not in (Status.CHECK, Status.CHECK_WAIT):
                item.status = DownloadItemStatus.COMPLETED
            elif torrent.status == Status.QUEUED:
                item.status = DownloadItemStatus.QUEUED
            elif torrent.status == Status.STOPPED:
                item.status = DownloadItemStatus.PAUSED  # Mastarr: stopped and not finished
            else:
                item.status = DownloadItemStatus.DOWNLOADING
            if item.status == DownloadItemStatus.COMPLETED:
                item.remaining_time = timedelta(0)

            item.seeding_done = not self.is_protected(item.tags) and await self.has_reached_seed_limit(torrent, item.seed_ratio)
            item.can_be_removed = info.remove_completed_downloads and item.seeding_done
            item.can_move_files = item.can_be_removed and torrent.status == Status.STOPPED
            items.append(item)
        return items

    async def has_reached_seed_limit(self, torrent: TransmissionTorrent, ratio: float | None) -> bool:
        is_stopped = torrent.status == Status.STOPPED
        is_seeding = torrent.status == Status.SEEDING
        if torrent.seed_ratio_mode == 1:
            if is_stopped and ratio is not None and ratio >= torrent.seed_ratio_limit:
                return True
        elif torrent.seed_ratio_mode == 0:
            if is_stopped:
                config = await self._get_config()
                if config.seed_ratio_limited and ratio is not None and ratio >= config.seed_ratio_limit:
                    return True
        # Transmission doesn't support SeedTimeLimit, use/abuse seed idle limit, but only if it was set per-torrent.
        if torrent.seed_idle_mode == 1:
            if (is_stopped or is_seeding) and torrent.seconds_seeding > torrent.seed_idle_limit * 60:
                return True
        elif torrent.seed_idle_mode == 0:
            # The global idle limit is a real idle limit, if it's configured then 'Stopped' is enough.
            if is_stopped and (await self._get_config()).idle_seeding_limit_enabled:
                return True
        return False

    async def remove_item(self, download_id: str, delete_data: bool) -> None:
        await self.proxy.remove_torrent(download_id.lower(), delete_data, self.settings)

    async def pause_item(self, download_id: str) -> None:
        await self.proxy.stop([download_id.lower()], self.settings)

    async def resume_item(self, download_id: str) -> None:
        await self.proxy.start([download_id.lower()], self.settings)

    async def move_to_top(self, download_ids: list[str]) -> None:
        for download_id in reversed(download_ids):
            await self.proxy.move_to_top([download_id.lower()], self.settings)

    async def pause_all(self) -> None:
        await self.proxy.stop_all(self.settings)

    async def resume_all(self) -> None:
        await self.proxy.start_all(self.settings)

    async def transfer(self) -> TransferInfo:
        session = await self.proxy.session(self.settings)
        stats = await self.proxy.session_stats(self.settings)

        def kb(enabled: str, value: object) -> int:  # Transmission counts kB/s
            return int(value or 0) * 1000 if session.get(enabled) else 0  # type: ignore[call-overload]

        return TransferInfo(
            download_speed=int(stats.get("downloadSpeed") or 0),
            upload_speed=int(stats.get("uploadSpeed") or 0),
            download_limit=kb("speed-limit-down-enabled", session.get("speed-limit-down")),
            upload_limit=kb("speed-limit-up-enabled", session.get("speed-limit-up")),
            slow_mode=bool(session.get("alt-speed-enabled")),
            slow_download_limit=int(session.get("alt-speed-down") or 0) * 1000,
            slow_upload_limit=int(session.get("alt-speed-up") or 0) * 1000,
        )

    async def set_slow_mode(self, on: bool, download_limit: int | None = None, upload_limit: int | None = None) -> None:
        values: dict[str, Any] = {"alt-speed-enabled": on}
        if download_limit is not None:
            values["alt-speed-down"] = max(1, download_limit // 1000)
        if upload_limit is not None:
            values["alt-speed-up"] = max(1, upload_limit // 1000)
        await self.proxy.set_session(values, self.settings)

    async def mark_item_as_imported(self, item: DownloadClientItem, media_type: str) -> None:
        """Transmission.MarkItemAsImported: swap the category label for the post-import one."""
        s = self.settings
        imported = s.tv_imported_category if media_type == "tv" else s.movie_imported_category
        category = s.category_for(media_type)
        if not imported or imported == category:
            return
        if not await self.supports_labels():
            log.debug("Transmission before 4.0 has no labels to mark %s as imported with", item.title)
            return
        hash_ = item.download_id.lower()
        try:
            torrents = await self.proxy.get_torrents([hash_], s)
            if not torrents:
                log.warning('Could not find torrent with hash "%s" in Transmission.', hash_)
                return
            labels = {label.lower(): label for label in torrents[0].labels}
            labels[imported.lower()] = imported
            if category:
                labels.pop(category.lower(), None)
            await self.proxy.set_torrent_labels(hash_, sorted(labels.values()), s)
        except DownloadClientException:
            log.warning('Failed to set post-import torrent label "%s" for %s in Transmission.', imported, item.title, exc_info=True)

    async def get_status(self) -> DownloadClientInfo:
        roots: list[OsPath] = []
        for media in ("movie", "tv"):
            directory = self.settings.directory_for(media)
            if not directory:
                directory = (await self._get_config()).download_dir
                category = self.settings.category_for(media)
                if category:
                    directory = f"{directory}/{category}"
            remapped = self.mapper.remap_remote_to_local(self.settings.host, OsPath(directory))
            if remapped not in roots:
                roots.append(remapped)
        return DownloadClientInfo(is_localhost=self.settings.host in ("127.0.0.1", "localhost"), output_root_folders=roots)

    async def get_version(self) -> str:
        return await self.proxy.get_client_version(self.settings)

    # -- test --

    async def test(self) -> list[ValidationFailure]:
        failure = await self._test_connection()
        if failure is not None:
            return [failure]
        try:
            await self.proxy.get_torrents(None, self.settings)
        except Exception as e:  # noqa: BLE001
            log.error("Failed to get torrents", exc_info=True)
            return [ValidationFailure("", f"Failed to get the list of torrents: {e}")]
        return []

    async def _test_connection(self) -> ValidationFailure | None:
        try:
            raw = await self.proxy.get_client_version(self.settings, force=True)
            log.debug("Transmission version information: %s", raw)
            version = parse_version(raw)
            if version < MIN_VERSION:
                return ValidationFailure("", f"Transmission version should be at least 2.40. Version reported is {'.'.join(map(str, version))}")
        except DownloadClientAuthenticationException as e:
            log.error("%s", e)
            return ValidationFailure("username", "Authentication Failure", detailed_description="Please verify your username and password for Transmission.")
        except DownloadClientUnavailableException as e:
            log.error("%s", e)
            return ValidationFailure("host", "Unable to connect to Transmission", detailed_description=str(e))
        except Exception as e:  # noqa: BLE001
            log.error("Failed to test", exc_info=True)
            return ValidationFailure("", f"Unknown exception: {e}")
        return None
