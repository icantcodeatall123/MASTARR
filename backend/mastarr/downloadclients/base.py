"""What every download client does, and how a release reaches one.

Ported from Radarr src/NzbDrone.Core/Download/{DownloadClientBase,TorrentClientBase}.cs. Per the spec the .torrent
file is always fetched from the indexer and uploaded; a magnet link is used only when the release has nothing else.
Each client (qBittorrent, Transmission, Deluge) adds torrents its own way and maps its torrents onto
DownloadClientItem, with `state` in qBittorrent's words (the queue page and the stall tracker read those).
Pause/resume, moving to the top of the queue, pausing everything and the transfer panel (speeds, slow mode) are
Mastarr additions for the queue page.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from mastarr.downloadclients import magnet
from mastarr.downloadclients.exceptions import DownloadClientException
from mastarr.downloadclients.models import (
    DownloadClientInfo,
    DownloadClientItem,
    DownloadClientItemClientInfo,
    TorrentSeedConfiguration,
    TransferInfo,
)
from mastarr.downloadclients.remote_path_mappings import RemotePathMapper
from mastarr.downloadclients.settings import ClientSettings
from mastarr.indexers import bencode
from mastarr.indexers.base import ValidationFailure
from mastarr.indexers.exceptions import ReleaseDownloadException
from mastarr.indexers.release import DownloadProtocol, ReleaseInfo

if TYPE_CHECKING:
    from mastarr.indexers.base import Indexer

log = logging.getLogger(__name__)

# FileNameBuilder.CleanFileName with the default naming config (replace illegal characters, Smart colons)
_BAD_CHARACTERS = ("\\", "/", "<", ">", "?", "*", "|", '"')
_GOOD_CHARACTERS = ("+", "+", "", "", "!", "-", "", "")


def clean_file_name(name: str) -> str:
    result = name.replace(": ", " - ").replace(":", "-")
    for bad, good in zip(_BAD_CHARACTERS, _GOOD_CHARACTERS, strict=True):
        result = result.replace(bad, good)
    return result.lstrip(" .").rstrip(" ")


class MagnetNotSupportedError(Exception):
    """NotSupportedException from AddFromMagnetLink."""


@dataclass
class DownloadClientDefinition:
    id: int
    name: str
    implementation: str
    settings: ClientSettings
    enable: bool = True
    priority: int = 1
    remove_completed_downloads: bool = True
    remove_failed_downloads: bool = True
    tags: tuple[int, ...] = ()


class TorrentClient(ABC):
    """TorrentClientBase."""

    name: ClassVar[str] = ""
    protocol = DownloadProtocol.TORRENT

    def __init__(self, definition: DownloadClientDefinition, mapper: RemotePathMapper, protected_tags: frozenset[str] = frozenset()) -> None:
        self.definition = definition
        self.settings = definition.settings
        self.mapper = mapper
        # QBitTools "Never remove" tags (default "keep"): such torrents are never removed after seeding.
        self.protected_tags = protected_tags

    def is_protected(self, tags: list[str]) -> bool:
        return any(t.lower() in self.protected_tags for t in tags)

    def media_type_for(self, category: str, media_type: str | None) -> str:
        """The media type a grab is for: given, else read from the category it goes in."""
        if media_type in ("movie", "tv"):
            return media_type
        return "tv" if category and category == self.settings.tv_category else "movie"

    def client_info(self, has_post_import_category: bool) -> DownloadClientItemClientInfo:
        return DownloadClientItemClientInfo(
            protocol=self.protocol,
            type=self.name,
            id=self.definition.id,
            name=self.definition.name,
            remove_completed_downloads=self.definition.remove_completed_downloads,
            has_post_import_category=has_post_import_category,
        )

    # -- grabbing (TorrentClientBase.Download) --

    async def download(
        self,
        release: ReleaseInfo,
        indexer: Indexer | None,
        category: str,
        tags: list[str],
        seed: TorrentSeedConfiguration | None = None,
        media_type: str | None = None,
    ) -> str | None:
        magnet_url = None
        torrent_url = None
        if release.download_url and release.download_url.startswith("magnet:"):
            magnet_url = release.download_url
        else:
            torrent_url = release.download_url
        if release.magnet_url and release.magnet_url.strip():
            magnet_url = release.magnet_url

        # PreferTorrentFile: the spec wants the .torrent uploaded whenever the indexer provides one.
        if torrent_url and torrent_url.strip():
            return await self._download_from_web_url(release, indexer, torrent_url, category, tags, seed, media_type)
        if magnet_url and magnet_url.strip():
            try:
                return await self._download_from_magnet_url(release, magnet_url, category, tags, seed, media_type)
            except MagnetNotSupportedError as e:
                raise ReleaseDownloadException(f"Magnet not supported by download client. ({e})") from e
        return None

    async def _download_from_web_url(
        self,
        release: ReleaseInfo,
        indexer: Indexer | None,
        torrent_url: str,
        category: str,
        tags: list[str],
        seed: TorrentSeedConfiguration | None,
        media_type: str | None,
    ) -> str | None:
        if indexer is None:
            raise ReleaseDownloadException("The indexer for this release no longer exists")
        # Indexer.Download fetches with the indexer's session, follows redirects (a redirect to a magnet
        # comes back as the magnet link) and validates the torrent.
        data = await indexer.download(torrent_url)
        if data.startswith(b"magnet:"):
            try:
                return await self._download_from_magnet_url(release, data.decode("utf-8"), category, tags, seed, media_type)
            except MagnetNotSupportedError as e:
                raise ReleaseDownloadException(f"Magnet not supported by download client. ({e})") from e
        log.debug("Downloading torrent for '%s' finished (%d bytes from %s)", release.title, len(data), indexer)
        filename = f"{clean_file_name(release.title)}.torrent"
        hash_ = bencode.info_hash(data).upper()
        actual = await self.add_from_torrent_file(hash_, filename, data, category, tags, seed, media_type)
        if actual and actual != hash_:
            log.debug("%s did not return the expected InfoHash for '%s', Mastarr could potentially lose track of the download in progress.", self.name, release.title)
        return actual

    async def _download_from_magnet_url(
        self, release: ReleaseInfo, magnet_url: str, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None
    ) -> str | None:
        try:
            hash_ = magnet.info_hash(magnet_url)
        except ValueError as e:
            raise ReleaseDownloadException(f"Failed to parse magnetlink for '{release.title}': '{magnet_url}'") from e
        return await self.add_from_magnet_link(hash_, magnet_url, category, tags, seed, media_type)

    @abstractmethod
    async def add_from_magnet_link(
        self, hash_: str, magnet_link: str, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str: ...

    @abstractmethod
    async def add_from_torrent_file(
        self, hash_: str, filename: str, content: bytes, category: str, tags: list[str], seed: TorrentSeedConfiguration | None, media_type: str | None = None
    ) -> str: ...

    # -- the queue --

    @abstractmethod
    async def get_items(self) -> list[DownloadClientItem]: ...

    @abstractmethod
    async def remove_item(self, download_id: str, delete_data: bool) -> None: ...

    @abstractmethod
    async def pause_item(self, download_id: str) -> None: ...

    @abstractmethod
    async def resume_item(self, download_id: str) -> None: ...

    async def move_to_top(self, download_ids: list[str]) -> None:
        """Put these downloads at the top of the client's queue, the first one first (Mediarium's "send to the front
        of the line")."""
        raise DownloadClientException(f"{self.name} has no download queue to reorder")

    async def pause_all(self) -> None:
        for item in await self.get_items():
            await self.pause_item(item.download_id)

    async def resume_all(self) -> None:
        for item in await self.get_items():
            await self.resume_item(item.download_id)

    async def transfer(self) -> TransferInfo:
        """Speeds and limits; clients that can't say more add up their torrents' speeds."""
        items = await self.get_items()
        return TransferInfo(download_speed=sum(i.download_speed for i in items), upload_speed=sum(i.upload_speed for i in items))

    async def set_slow_mode(self, on: bool, download_limit: int | None = None, upload_limit: int | None = None) -> None:
        """Turn the alternative speed limits on or off; the limits (bytes a second, 0 = none) are set first when given."""
        raise DownloadClientException(f"{self.name} has no alternative speed limits")

    async def mark_item_as_imported(self, item: DownloadClientItem, media_type: str) -> None:
        """MarkItemAsImported: clients without a post-import category leave the item as it is."""

    async def get_import_item(self, item: DownloadClientItem) -> DownloadClientItem:
        return item

    @abstractmethod
    async def get_status(self) -> DownloadClientInfo: ...

    @abstractmethod
    async def get_version(self) -> str: ...

    @abstractmethod
    async def test(self) -> list[ValidationFailure]: ...
