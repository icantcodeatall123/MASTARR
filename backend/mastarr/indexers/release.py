"""Release model returned by every indexer, plus Radarr/Sonarr indexer flags.

Ported from Radarr src/NzbDrone.Core/Parser/Model/{ReleaseInfo,TorrentInfo,IndexerFlags}.cs,
Sonarr src/NzbDrone.Core/Parser/Model/IndexerFlags.cs and Prowlarr's TorrentInfo extras (categories,
volume factors, minimum ratio/seed time) and IndexerFlag names.

Mastarr talks to TorrentLeech directly instead of through Prowlarr's Torznab feed, so the flags
Radarr/Sonarr would read from torznab attrs are computed here from the same inputs:
downloadvolumefactor, uploadvolumefactor and the Prowlarr flag tags.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import IntFlag
from typing import Any


class DownloadProtocol:
    TORRENT = "torrent"


class IndexerFlag:
    """Prowlarr src/NzbDrone.Core/Indexers/IndexerFlag.cs (names as emitted in torznab `tag` attrs)."""

    INTERNAL = "internal"
    EXCLUSIVE = "exclusive"
    FREELEECH = "freeleech"
    NEUTRALLEECH = "neutralleech"
    HALFLEECH = "halfleech"
    SCENE = "scene"
    DOUBLEUPLOAD = "doubleupload"


class MovieIndexerFlags(IntFlag):
    """Radarr IndexerFlags."""

    G_Freeleech = 1
    G_Halfleech = 2
    G_DoubleUpload = 4
    PTP_Golden = 8
    PTP_Approved = 16
    G_Internal = 32
    AHD_Internal = 64
    G_Scene = 128
    G_Freeleech75 = 256
    G_Freeleech25 = 512
    AHD_UserRelease = 1024
    Nuked = 2048


class TvIndexerFlags(IntFlag):
    """Sonarr IndexerFlags."""

    Freeleech = 1
    Halfleech = 2
    DoubleUpload = 4
    Internal = 8
    Scene = 16
    Freeleech75 = 32
    Freeleech25 = 64
    Nuked = 128
    Subtitles = 256


@dataclass
class ReleaseInfo:
    guid: str = ""
    title: str = ""
    size: int = 0
    download_url: str | None = None
    info_url: str | None = None
    comment_url: str | None = None
    indexer_id: int = 0
    indexer: str = ""
    indexer_priority: int = 25
    download_protocol: str = DownloadProtocol.TORRENT
    tmdb_id: int = 0
    imdb_id: int = 0
    tvdb_id: int = 0
    tv_rage_id: int = 0
    publish_date: datetime = field(default_factory=lambda: datetime(1, 1, 1, tzinfo=UTC))
    languages: list[str] = field(default_factory=list)
    description: str | None = None
    genres: list[str] = field(default_factory=list)
    categories: list[int] = field(default_factory=list)
    grabs: int | None = None
    files: int | None = None
    container: str | None = None
    # TorrentInfo
    magnet_url: str | None = None
    info_hash: str | None = None
    seeders: int | None = None
    peers: int | None = None
    download_volume_factor: float = 1.0
    upload_volume_factor: float = 1.0
    minimum_ratio: float | None = None
    minimum_seed_time: int | None = None
    scene: bool | None = None
    # Prowlarr IndexerFlag names; also read from torznab `tag` attrs.
    indexer_flags: list[str] = field(default_factory=list)

    @property
    def age(self) -> int:
        return (datetime.now(UTC) - self.publish_date).days

    @property
    def age_hours(self) -> float:
        return (datetime.now(UTC) - self.publish_date).total_seconds() / 3600

    @property
    def age_minutes(self) -> float:
        return (datetime.now(UTC) - self.publish_date).total_seconds() / 60

    @property
    def leechers(self) -> int | None:
        if self.peers is None or self.seeders is None:
            return None
        return self.peers - self.seeders

    def movie_flags(self) -> MovieIndexerFlags:
        return movie_flags(self.download_volume_factor, self.upload_volume_factor, self.indexer_flags)

    def tv_flags(self) -> TvIndexerFlags:
        return tv_flags(self.download_volume_factor, self.upload_volume_factor, self.indexer_flags)

    def add_flag(self, flag: str) -> None:
        if flag not in self.indexer_flags:
            self.indexer_flags.append(flag)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["publish_date"] = self.publish_date.isoformat()
        data["age"] = self.age
        data["age_hours"] = self.age_hours
        data["leechers"] = self.leechers
        return data

    def __str__(self) -> str:
        return f"[{self.publish_date}] {self.title} [{self.size}]"


def movie_flags(download_factor: float, upload_factor: float, tags: list[str]) -> MovieIndexerFlags:
    """Radarr TorznabRssParser.GetFlags."""
    flags = MovieIndexerFlags(0)
    if download_factor == 0.5:
        flags |= MovieIndexerFlags.G_Halfleech
    if download_factor == 0.75:
        flags |= MovieIndexerFlags.G_Freeleech25
    if download_factor == 0.25:
        flags |= MovieIndexerFlags.G_Freeleech75
    if download_factor == 0.0:
        flags |= MovieIndexerFlags.G_Freeleech
    if upload_factor == 2.0:
        flags |= MovieIndexerFlags.G_DoubleUpload
    if any(t.casefold() == "internal" for t in tags):
        flags |= MovieIndexerFlags.G_Internal
    if any(t.casefold() == "scene" for t in tags):
        flags |= MovieIndexerFlags.G_Scene
    return flags


def tv_flags(download_factor: float, upload_factor: float, tags: list[str]) -> TvIndexerFlags:
    """Sonarr TorznabRssParser.GetFlags."""
    flags = TvIndexerFlags(0)
    if download_factor == 0.5:
        flags |= TvIndexerFlags.Halfleech
    if download_factor == 0.75:
        flags |= TvIndexerFlags.Freeleech25
    if download_factor == 0.25:
        flags |= TvIndexerFlags.Freeleech75
    if download_factor == 0.0:
        flags |= TvIndexerFlags.Freeleech
    if upload_factor == 2.0:
        flags |= TvIndexerFlags.DoubleUpload
    if any(t.casefold() == "internal" for t in tags):
        flags |= TvIndexerFlags.Internal
    if any(t.casefold() == "scene" for t in tags):
        flags |= TvIndexerFlags.Scene
    return flags


def flag_names(flags: IntFlag) -> list[str]:
    return [f.name for f in type(flags) if f in flags and f.name]  # type: ignore[misc]
