"""Download client item and status models.

Ported from Radarr src/NzbDrone.Core/Download/{DownloadClientItem,DownloadItemStatus,DownloadClientInfo}.cs
and Download/Clients/TorrentSeedConfiguration.cs. Speed, peers and tags are Mastarr additions for the
live queue page.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import timedelta
from enum import Enum

from mastarr.core.ospath import OsPath


class DownloadItemStatus(Enum):
    QUEUED = "queued"
    PAUSED = "paused"
    DOWNLOADING = "downloading"
    COMPLETED = "completed"
    FAILED = "failed"
    WARNING = "warning"


@dataclass
class DownloadClientItemClientInfo:
    protocol: str
    type: str
    id: int
    name: str
    remove_completed_downloads: bool
    has_post_import_category: bool


@dataclass
class DownloadClientItem:
    download_client_info: DownloadClientItemClientInfo | None = None
    download_id: str = ""
    category: str | None = None
    title: str = ""
    total_size: int = 0
    remaining_size: int = 0
    remaining_time: timedelta | None = None
    seed_ratio: float | None = None
    output_path: OsPath = field(default_factory=OsPath.null)
    message: str | None = None
    status: DownloadItemStatus = DownloadItemStatus.QUEUED
    is_encrypted: bool = False
    can_move_files: bool = False
    can_be_removed: bool = False
    removed: bool = False
    # Mastarr: the client stopped it at its seeding goals (can_be_removed also needs "Remove completed" on the client),
    # and an import had to copy it rather than hardlink it (Media Management > Downloads that had to be copied)
    seeding_done: bool = False
    imported_by_copy: bool = False
    # Mastarr: shown live in the queue
    state: str | None = None
    progress: float = 0.0
    download_speed: int = 0
    upload_speed: int = 0
    seeds: int | None = None
    leechers: int | None = None
    # Mastarr: the swarm (no seeders anywhere, or not one whole copy out there: it can't finish); None when the client
    # doesn't say (Transmission)
    swarm_seeds: int | None = None
    availability: float | None = None
    added_on: int | None = None
    tags: list[str] = field(default_factory=list)
    # Mastarr: qBittorrent tools (stalled/slow detection, queue order)
    downloaded: int = 0
    time_active: int = 0
    queue_position: int | None = None

    def clone(self) -> DownloadClientItem:
        return copy.copy(self)


@dataclass
class DownloadClientInfo:
    is_localhost: bool = False
    sorting_mode: str | None = None
    removes_completed_downloads: bool = False
    output_root_folders: list[OsPath] = field(default_factory=list)


@dataclass
class TransferInfo:
    """The client as a whole (Mastarr's download clients panel): speeds and limits in bytes a second, 0 = no limit.
    `slow_mode` is the client's alternative speed limits (None: it has none)."""

    download_speed: int = 0
    upload_speed: int = 0
    download_limit: int = 0
    upload_limit: int = 0
    slow_mode: bool | None = None
    slow_download_limit: int = 0
    slow_upload_limit: int = 0


@dataclass
class TorrentSeedConfiguration:
    ratio: float | None = None
    seed_time: timedelta | None = None
