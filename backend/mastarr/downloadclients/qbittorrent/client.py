"""qBittorrent download client.

Ported from Radarr src/NzbDrone.Core/Download/Clients/QBittorrent/QBittorrent.cs (grabbing is TorrentClientBase,
downloadclients/base.py). Mastarr keeps Radarr's movie category and Sonarr's TV category on one client and adds a grab
tag to each torrent.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from mastarr.core.ospath import OsPath
from mastarr.downloadclients import magnet
from mastarr.downloadclients.base import (
    DownloadClientDefinition,
    MagnetNotSupportedError,
    TorrentClient,
    clean_file_name,
)
from mastarr.downloadclients.exceptions import (
    DownloadClientAuthenticationException,
    DownloadClientException,
    DownloadClientUnavailableException,
)
from mastarr.downloadclients.models import (
    DownloadClientInfo,
    DownloadClientItem,
    DownloadClientItemClientInfo,
    DownloadItemStatus,
    TorrentSeedConfiguration,
    TransferInfo,
)
from mastarr.downloadclients.qbittorrent.proxy import (
    QBittorrentMaxRatioAction,
    QBittorrentPreferences,
    QBittorrentProxySelector,
    QBittorrentProxyV2,
    QBittorrentTorrent,
    Version,
    proxy_selector,
)
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import QBittorrentSettings
from mastarr.indexers.base import ValidationFailure

__all__ = ["DownloadClientDefinition", "MagnetNotSupportedError", "QBittorrent", "clean_file_name"]

log = logging.getLogger(__name__)


# Radarr Localization strings used by the client
MSG_STATE_ERROR = "qBittorrent is reporting an error"
MSG_STATE_STALLED = "The download is stalled with no connections"
MSG_STATE_MISSING_FILES = "qBittorrent is reporting missing files"
MSG_STATE_METADATA = "qBittorrent is downloading metadata"
MSG_STATE_DHT_DISABLED = "qBittorrent cannot resolve magnet link with DHT disabled"
MSG_STATE_PATH_ERROR = (
    "Unable to Import. Path matches client base download directory, it's possible 'Keep top-level folder' is disabled for this "
    "torrent or 'Torrent Content Layout' is NOT set to 'Original' or 'Create Subfolder'?"
)

@dataclass
class _SeedingTimeCacheEntry:
    last_fetched: float
    seeding_time: int
    expires: float = field(default=0.0)


_seeding_time_cache: dict[str, _SeedingTimeCacheEntry] = {}
SEEDING_TIME_CACHE_SECONDS = 300


class QBittorrent(TorrentClient):
    name = "qBittorrent"
    settings: QBittorrentSettings

    def __init__(
        self,
        definition: DownloadClientDefinition,
        mapper: RemotePathMapper,
        selector: QBittorrentProxySelector | None = None,
        protected_tags: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(definition, mapper, protected_tags)
        self.selector = selector or proxy_selector

    @property
    def proxy(self) -> QBittorrentProxyV2:
        return self.selector.proxy_v2

    async def _proxy(self) -> QBittorrentProxyV2:
        return await self.selector.get_proxy(self.settings)

    async def _proxy_api_version(self) -> Version:
        return await self.selector.get_api_version(self.settings)

    # -- grabbing --

    async def add_from_magnet_link(
        self, hash_: str, magnet_link: str, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        proxy = await self._proxy()
        if not (await proxy.get_config(self.settings)).dht and not magnet.has_trackers(magnet_link):
            raise MagnetNotSupportedError("Magnet Links without trackers not supported if DHT is disabled")
        set_share_limits = seed is not None and (seed.ratio is not None or seed.seed_time is not None)
        add_has_set_share_limits = set_share_limits and await self._proxy_api_version() >= (2, 8, 1)
        # TODO(ref): Recent/Older priority (MoveTorrentToTopInQueue) needs movie/episode air dates (phases 8-9).
        move_to_top = False
        force_start = self.settings.initial_state == "force_start"
        await proxy.add_torrent_from_url(magnet_link, seed if add_has_set_share_limits and set_share_limits else None, self.settings, category, tags)
        await self._post_add(proxy, hash_, seed, set_share_limits and not add_has_set_share_limits, move_to_top, force_start)
        return hash_

    async def add_from_torrent_file(
        self, hash_: str, filename: str, content: bytes, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str:
        proxy = await self._proxy()
        set_share_limits = seed is not None and (seed.ratio is not None or seed.seed_time is not None)
        add_has_set_share_limits = set_share_limits and await self._proxy_api_version() >= (2, 8, 1)
        move_to_top = False
        force_start = self.settings.initial_state == "force_start"
        await proxy.add_torrent_from_file(filename, content, seed if add_has_set_share_limits else None, self.settings, category, tags)
        await self._post_add(proxy, hash_, seed, set_share_limits and not add_has_set_share_limits, move_to_top, force_start)
        return hash_

    async def _post_add(self, proxy: QBittorrentProxyV2, hash_: str, seed: TorrentSeedConfiguration | None, set_limits: bool, move_to_top: bool, force_start: bool) -> None:
        if not (set_limits or move_to_top or force_start):
            return
        if not await self.wait_for_torrent(hash_):
            return
        if set_limits and seed is not None:
            try:
                await proxy.set_torrent_seeding_configuration(hash_.lower(), seed, self.settings)
            except Exception:  # noqa: BLE001
                log.warning("Failed to set the torrent seed criteria for %s.", hash_, exc_info=True)
        if move_to_top:
            try:
                await proxy.move_torrent_to_top_in_queue(hash_.lower(), self.settings)
            except Exception:  # noqa: BLE001
                log.warning("Failed to set the torrent priority for %s.", hash_, exc_info=True)
        if force_start:
            try:
                await proxy.set_force_start(hash_.lower(), True, self.settings)
            except Exception:  # noqa: BLE001
                log.warning("Failed to set ForceStart for %s.", hash_, exc_info=True)

    async def wait_for_torrent(self, hash_: str) -> bool:
        for _ in range(10):
            try:
                if await self.proxy.is_torrent_loaded(hash_.lower(), self.settings):
                    return True
            except Exception:  # noqa: BLE001, S110
                pass
            log.debug("Torrent '%s' not yet visible in qbit, waiting 100ms.", hash_)
            await asyncio.sleep(0.1)
        log.warning("Failed to load torrent '%s' within 500 ms, skipping additional parameters.", hash_)
        return False

    # -- queue (GetItems) --

    def _client_info(self) -> DownloadClientItemClientInfo:
        s = self.settings
        return self.client_info(bool(s.movie_imported_category.strip() or s.tv_imported_category.strip()))

    async def _get_torrents(self, proxy: QBittorrentProxyV2) -> list[QBittorrentTorrent]:
        categories = self.settings.categories()
        if not categories:
            return await proxy.get_torrents(self.settings)
        seen: dict[str, QBittorrentTorrent] = {}
        for category in categories:
            for torrent in await proxy.get_torrents(self.settings, category):
                seen.setdefault(torrent.hash.lower(), torrent)
        return list(seen.values())

    async def get_torrents(self) -> list[QBittorrentTorrent]:
        """The raw torrents in Mastarr's categories (all torrents when no category is set)."""
        return await self._get_torrents(await self._proxy())

    async def get_items(self) -> list[DownloadClientItem]:
        proxy = await self._proxy()
        version = await proxy.get_api_version(self.settings)
        config = await proxy.get_config(self.settings)
        torrents = await self._get_torrents(proxy)
        items = []
        for torrent in torrents:
            item = DownloadClientItem(
                download_id=torrent.hash.upper(),
                category=torrent.category if torrent.category and torrent.category.strip() else torrent.label,
                title=torrent.name,
                total_size=torrent.size,
                download_client_info=self._client_info(),
                remaining_size=int(torrent.size * (1.0 - torrent.progress)),
                remaining_time=get_remaining_time(torrent),
                seed_ratio=torrent.ratio,
                state=torrent.state,
                progress=torrent.progress,
                download_speed=torrent.dlspeed,
                upload_speed=torrent.upspeed,
                seeds=torrent.num_seeds,
                leechers=torrent.num_leechs,
                swarm_seeds=torrent.num_complete,
                availability=torrent.availability if torrent.availability is not None and torrent.availability >= 0 else None,
                added_on=torrent.added_on,
                tags=[t.strip() for t in (torrent.tags or "").split(",") if t.strip()],
                downloaded=torrent.downloaded,
                time_active=torrent.time_active,
                queue_position=torrent.priority if torrent.priority > 0 else None,
            )
            # Avoid removing torrents that haven't reached the global max ratio.
            # Removal also requires the torrent to be paused, in case a higher max ratio was set on the torrent itself (which is not exposed by the api).
            item.seeding_done = torrent.state in ("pausedUP", "stoppedUP") and not self.is_protected(item.tags) and await self.has_reached_seed_limit(torrent, config)
            item.can_move_files = item.can_be_removed = item.download_client_info.remove_completed_downloads and item.seeding_done  # type: ignore[union-attr]
            self._apply_state(item, torrent, config)
            if version >= (2, 6, 1) and item.status == DownloadItemStatus.COMPLETED:
                if torrent.content_path != torrent.save_path:
                    item.output_path = self.mapper.remap_remote_to_local(self.settings.host, OsPath(torrent.content_path))
                else:
                    item.status = DownloadItemStatus.WARNING
                    item.message = MSG_STATE_PATH_ERROR
            items.append(item)
        return items

    @staticmethod
    def _apply_state(item: DownloadClientItem, torrent: QBittorrentTorrent, config: QBittorrentPreferences) -> None:
        state = torrent.state
        if state == "error":  # some error occurred, applies to paused torrents, warning so failed download handling isn't triggered
            item.status = DownloadItemStatus.WARNING
            item.message = MSG_STATE_ERROR
        elif state in ("stoppedDL", "pausedDL"):  # stopped and has NOT finished downloading (pausedDL: qBittorrent < 5)
            item.status = DownloadItemStatus.PAUSED
        elif state in ("queuedDL", "checkingDL", "checkingUP", "checkingResumeData"):
            # checkingUP: finished and being checked (recheck on completion); if the check fails it isn't completed
            item.status = DownloadItemStatus.QUEUED
        elif state in ("pausedUP", "stoppedUP", "uploading", "stalledUP", "queuedUP", "forcedUP"):
            item.status = DownloadItemStatus.COMPLETED
            item.remaining_time = timedelta(0)  # qBittorrent sends eta=8640000 for completed torrents
        elif state == "stalledDL":  # being downloaded, but no connection were made
            item.status = DownloadItemStatus.WARNING
            item.message = MSG_STATE_STALLED
        elif state == "missingFiles":
            item.status = DownloadItemStatus.WARNING
            item.message = MSG_STATE_MISSING_FILES
        elif state in ("metaDL", "forcedMetaDL"):  # magnet metadata is being downloaded
            if config.dht:
                item.status = DownloadItemStatus.QUEUED
                item.message = MSG_STATE_METADATA
            else:
                item.status = DownloadItemStatus.WARNING
                item.message = MSG_STATE_DHT_DISABLED
        elif state in ("forcedDL", "moving", "downloading"):
            item.status = DownloadItemStatus.DOWNLOADING
        else:  # new status in API? default to downloading
            item.message = f"Unknown download state: {state}"
            log.info("Unknown download state: %s", state)
            item.status = DownloadItemStatus.DOWNLOADING

    async def remove_item(self, download_id: str, delete_data: bool) -> None:
        await (await self._proxy()).remove_torrent(download_id.lower(), delete_data, self.settings)

    async def get_version(self) -> str:
        return await (await self._proxy()).get_version(self.settings)

    async def pause_item(self, download_id: str) -> None:
        await (await self._proxy()).pause(download_id.lower(), self.settings)

    async def resume_item(self, download_id: str) -> None:
        await (await self._proxy()).resume(download_id.lower(), self.settings)

    async def move_to_top(self, download_ids: list[str]) -> None:
        proxy = await self._proxy()
        for download_id in reversed(download_ids):  # each goes above the others: the first one ends on top
            await proxy.move_torrent_to_top_in_queue(download_id.lower(), self.settings)

    async def pause_all(self) -> None:
        await (await self._proxy()).pause("all", self.settings)

    async def resume_all(self) -> None:
        await (await self._proxy()).resume("all", self.settings)

    async def tags(self) -> list[str]:
        return await (await self._proxy()).get_tags(self.settings)

    async def delete_tags(self, tags: list[str], chunk: int = 200) -> int:
        """Delete tags (they come off every torrent; the torrents stay), a chunk per request."""
        proxy = await self._proxy()
        for start in range(0, len(tags), chunk):
            await proxy.delete_tags(tags[start : start + chunk], self.settings)
        return len(tags)

    async def transfer(self) -> TransferInfo:
        proxy = await self._proxy()
        info = await proxy.transfer_info(self.settings)
        prefs = await proxy.get_preferences(self.settings)
        return TransferInfo(
            download_speed=int(info.get("dl_info_speed") or 0),
            upload_speed=int(info.get("up_info_speed") or 0),
            download_limit=max(0, int(prefs.get("dl_limit") or 0)),
            upload_limit=max(0, int(prefs.get("up_limit") or 0)),
            slow_mode=bool(info["alt_mode"]),
            slow_download_limit=max(0, int(prefs.get("alt_dl_limit") or 0)),
            slow_upload_limit=max(0, int(prefs.get("alt_up_limit") or 0)),
        )

    async def set_slow_mode(self, on: bool, download_limit: int | None = None, upload_limit: int | None = None) -> None:
        proxy = await self._proxy()
        limits = {k: v for k, v in (("alt_dl_limit", download_limit), ("alt_up_limit", upload_limit)) if v is not None}
        if limits:
            await proxy.set_preferences(limits, self.settings)
        if (await proxy.transfer_info(self.settings))["alt_mode"] != on:
            await proxy.toggle_speed_limits_mode(self.settings)

    async def mark_item_as_imported(self, item: DownloadClientItem, media_type: str) -> None:
        """MarkItemAsImported: move the torrent to the post-import category, if one is set."""
        imported = self.settings.tv_imported_category if media_type == "tv" else self.settings.movie_imported_category
        if not imported.strip() or imported == self.settings.category_for(media_type):
            return
        try:
            await (await self._proxy()).set_torrent_label(item.download_id.lower(), imported, self.settings)
        except DownloadClientException:
            log.warning('Failed to set post-import torrent label "%s" for %s in qBittorrent. Does the label exist?', imported, item.title)

    async def get_import_item(self, item: DownloadClientItem) -> DownloadClientItem:
        # On API version >= 2.6.1 this is already set correctly
        if not item.output_path.is_empty:
            return item
        proxy = await self._proxy()
        files = await proxy.get_torrent_files(item.download_id.lower(), self.settings)
        if not files:
            log.debug("No files found for torrent %s in qBittorrent", item.title)
            return item
        properties = await proxy.get_torrent_properties(item.download_id.lower(), self.settings)
        save_path = OsPath(properties.save_path)
        result = item.clone()
        # get the first subdirectory - QBittorrent returns `/` path separators even on windows...
        relative_path = OsPath(files[0].name)
        while not relative_path.directory.is_empty:
            relative_path = relative_path.directory
        output_path = save_path + (relative_path.file_name or "")
        result.output_path = self.mapper.remap_remote_to_local(self.settings.host, output_path)
        return result

    async def get_status(self) -> DownloadClientInfo:
        proxy = await self._proxy()
        version = await proxy.get_api_version(self.settings)
        config = await proxy.get_config(self.settings)
        roots: list[OsPath] = []
        labels = await proxy.get_labels(self.settings) if version >= (2, 0) and self.settings.categories() else {}
        for category in self.settings.categories() or [""]:
            dest_dir = OsPath(config.save_path)
            label = labels.get(category)
            if label is not None and label.save_path.strip():
                save_path = label.save_path
                if save_path.startswith("//"):
                    log.debug("Replacing double forward slashes in path '%s'. If this is not meant to be a Windows UNC path fix the 'Save Path' in qBittorrent's %s category", save_path, category)
                    save_path = save_path.replace("/", "\\")
                label_dir = OsPath(save_path)
                dest_dir = label_dir if label_dir.is_rooted else dest_dir + label_dir
            remapped = self.mapper.remap_remote_to_local(self.settings.host, dest_dir)
            if remapped not in roots:
                roots.append(remapped)
        return DownloadClientInfo(
            is_localhost=self.settings.host in ("127.0.0.1", "localhost"),
            output_root_folders=roots,
            removes_completed_downloads=removes_completed_downloads(config),
        )

    # -- seeding limits --

    async def has_reached_seed_limit(self, torrent: QBittorrentTorrent, config: QBittorrentPreferences) -> bool:
        if torrent.ratio_limit >= 0:
            if torrent.ratio_limit - torrent.ratio <= 0.001:
                return True
        elif torrent.ratio_limit == -2 and config.max_ratio_enabled:
            if config.max_ratio - torrent.ratio <= 0.001:
                return True
        return await self.has_reached_seeding_time_limit(torrent, config) or has_reached_inactive_seeding_time_limit(torrent, config)

    async def has_reached_seeding_time_limit(self, torrent: QBittorrentTorrent, config: QBittorrentPreferences) -> bool:
        if torrent.seeding_time_limit >= 0:
            limit = torrent.seeding_time_limit * 60
        elif torrent.seeding_time_limit == -2 and config.max_seeding_time_enabled:
            limit = config.max_seeding_time * 60
        else:
            return False
        if torrent.seeding_time is not None:
            # SeedingTime can't be available here, but use it if the api starts to provide it.
            return torrent.seeding_time >= limit

        key = f"{self.settings.host}{self.settings.port}{torrent.hash}"
        now = time.monotonic()
        cached = _seeding_time_cache.get(key)
        if cached is not None and cached.expires > now:
            togo = limit - cached.seeding_time
            elapsed = now - cached.last_fetched
            if togo <= 0:
                # Already reached the limit, keep the cache alive
                cached.expires = now + SEEDING_TIME_CACHE_SECONDS
                return True
            if togo > elapsed:
                # SeedingTime cannot have reached the required value since the last check, preserve the cache
                cached.expires = now + SEEDING_TIME_CACHE_SECONDS
                return False
        properties = await (await self._proxy()).get_torrent_properties(torrent.hash, self.settings)
        torrent.seeding_time = properties.seeding_time
        # Mastarr: entries of torrents long gone (expired, never asked about again) are dropped as new ones come in
        for stale in [k for k, v in _seeding_time_cache.items() if v.expires < now]:
            del _seeding_time_cache[stale]
        _seeding_time_cache[key] = _SeedingTimeCacheEntry(now, properties.seeding_time, now + SEEDING_TIME_CACHE_SECONDS)
        return properties.seeding_time >= limit

    # -- test --

    async def test(self) -> list[ValidationFailure]:
        failures: list[ValidationFailure] = []
        try:
            failure = await self._test_connection()
            if failure is not None:
                failures.append(failure)
            if any(not f.is_warning for f in failures):
                return failures
            for check in (await self._test_category(), await self._test_get_torrents()):
                if check is not None:
                    failures.append(check)
        except Exception as e:  # noqa: BLE001
            log.exception("Test aborted due to exception")
            failures.append(ValidationFailure("", f"Test was aborted due to an error: {e}"))
        return failures

    async def _test_connection(self) -> ValidationFailure | None:
        try:
            version = await self.selector.get_api_version(self.settings, force=True)
            if version < (1, 5):
                # API version 5 introduced the "save_path" property in /query/torrents
                return ValidationFailure("host", f"qBittorrent version should be at least 3.2.4. Version reported is {'.'.join(map(str, version))}")
            if version < (1, 6):
                # API version 6 introduced support for labels
                if self.settings.categories():
                    return ValidationFailure(
                        "movie_category",
                        "Category is not supported",
                        detailed_description="Categories are not supported until qBittorrent version 3.3.0. Please upgrade or try again with an empty Category.",
                    )
            elif not self.settings.movie_category.strip() or not self.settings.tv_category.strip():
                # warn if labels are supported, but category is not provided
                field_name = "movie_category" if not self.settings.movie_category.strip() else "tv_category"
                return ValidationFailure(
                    field_name, "Category is recommended", is_warning=True, detailed_description="Mastarr will not attempt to import completed downloads without a category."
                )
            # Complain if qBittorrent is configured to remove torrents on max ratio
            config = await self.proxy.get_config(self.settings)
            if removes_completed_downloads(config):
                return ValidationFailure(
                    "",
                    "qBittorrent is configured to remove torrents when they reach their Share Ratio Limit",
                    detailed_description=(
                        "Mastarr will be unable to perform Completed Download Handling as configured. You can fix this in qBittorrent "
                        "('Tools -> Options...' in the menu) by changing 'Options -> BitTorrent -> Share Ratio Limiting' from 'Remove them' to 'Pause them'"
                    ),
                )
        except DownloadClientAuthenticationException as e:
            log.error("%s", e)
            return ValidationFailure(
                "api_key" if self.settings.api_key.strip() else "username",
                "Authentication Failure",
                detailed_description="Please verify your credentials. Also verify if the host running Mastarr isn't blocked from accessing qBittorrent by WhiteList limitations in the qBittorrent configuration.",
            )
        except DownloadClientUnavailableException as e:
            log.error("Unable to connect to qBittorrent: %s", e)
            return ValidationFailure("host", "Unable to connect to qBittorrent", detailed_description="Please verify the hostname and port.")
        except DownloadClientException as e:
            log.error("Unable to connect to qBittorrent: %s", e)
            return ValidationFailure("", f"Unknown exception: {e}")
        except Exception as e:  # noqa: BLE001
            log.error("Unable to test qBittorrent", exc_info=True)
            return ValidationFailure("host", "Unable to connect to qBittorrent", detailed_description=str(e))
        return None

    async def _test_category(self) -> ValidationFailure | None:
        s = self.settings
        wanted = [(f, getattr(s, f)) for f in ("movie_category", "tv_category", "movie_imported_category", "tv_imported_category") if getattr(s, f).strip()]
        if not wanted:
            return None
        # api v1 doesn't need to check/add categories as it's done on set
        if await self.selector.get_api_version(s, force=True) < (2, 0):
            return None
        labels = await self.proxy.get_labels(s)
        for field_name, category in wanted:
            if category in labels:
                continue
            await self.proxy.add_label(category, s)
            labels = await self.proxy.get_labels(s)
            if category not in labels:
                return ValidationFailure(field_name, "Configuration of category failed", detailed_description="Mastarr was unable to add the label to qBittorrent.")
        return None

    async def _test_get_torrents(self) -> ValidationFailure | None:
        try:
            await self._get_torrents(self.proxy)
        except Exception as e:  # noqa: BLE001
            log.error("Failed to get torrents", exc_info=True)
            return ValidationFailure("", f"Failed to get the list of torrents: {e}")
        return None


def get_remaining_time(torrent: QBittorrentTorrent) -> timedelta | None:
    if torrent.eta < 0 or torrent.eta > 365 * 24 * 3600:
        return None
    # qBittorrent sends eta=8640000 if unknown such as queued
    if torrent.eta == 8640000:
        return None
    return timedelta(seconds=int(torrent.eta))


def has_reached_inactive_seeding_time_limit(torrent: QBittorrentTorrent, config: QBittorrentPreferences) -> bool:
    if torrent.inactive_seeding_time_limit >= 0:
        limit = torrent.inactive_seeding_time_limit * 60
    elif torrent.inactive_seeding_time_limit == -2 and config.max_inactive_seeding_time_enabled:
        limit = config.max_inactive_seeding_time * 60
    else:
        return False
    return int(datetime.now(UTC).timestamp()) - torrent.last_activity > limit


def removes_completed_downloads(config: QBittorrentPreferences) -> bool:
    minimum_retention = 60 * 24 * 14  # 14 days in minutes
    return (config.max_ratio_enabled or (config.max_seeding_time_enabled and config.max_seeding_time < minimum_retention)) and config.max_ratio_action in (
        QBittorrentMaxRatioAction.REMOVE,
        QBittorrentMaxRatioAction.DELETE_FILES,
    )


def clear_seeding_time_cache() -> None:
    _seeding_time_cache.clear()


def item_to_dict(item: DownloadClientItem) -> dict[str, Any]:
    return {
        "download_id": item.download_id,
        "title": item.title,
        "category": item.category,
        "status": item.status.value,
        "state": item.state,
        "message": item.message,
        "progress": item.progress,
        "size": item.total_size,
        "remaining_size": item.remaining_size,
        "remaining_time": item.remaining_time.total_seconds() if item.remaining_time is not None else None,
        "ratio": item.seed_ratio,
        "download_speed": item.download_speed,
        "upload_speed": item.upload_speed,
        "seeds": item.seeds,
        "leechers": item.leechers,
        "added_on": datetime.fromtimestamp(item.added_on, UTC).isoformat() if item.added_on else None,
        "output_path": None if item.output_path.is_empty else item.output_path.full_path,
        "can_be_removed": item.can_be_removed,
        "can_move_files": item.can_move_files,
        "tags": item.tags,
        "queue_position": item.queue_position,
    }
