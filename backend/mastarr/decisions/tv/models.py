"""What Sonarr's decision engine reasons about: RemoteEpisode, Series, Episode, EpisodeFile, history and queue items.

Plain data (Sonarr Parser/Model/RemoteEpisode.cs, Tv/{Series,Season,Episode}.cs, MediaFiles/EpisodeFile.cs,
History/EpisodeHistory.cs, Queue/Queue.cs). RemoteEpisode.movie is the series, so the release-level specifications
Sonarr shares with Radarr (same rules and messages) run unchanged on it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from mastarr.decisions.movie.models import MovieHistoryEventType
from mastarr.parser.tv.languages import Language


@dataclass
class EpisodeFile:
    id: int = 0
    series_id: int = 0
    season_number: int = 0
    quality: Any = None  # tv QualityModel
    languages: list[Language] = field(default_factory=list)
    release_group: str | None = None
    size: int = 0
    indexer_flags: int = 0
    scene_name: str | None = None
    relative_path: str | None = None
    original_file_path: str | None = None
    date_added: datetime = field(default_factory=lambda: datetime.now(UTC))
    path: str | None = None
    media_info: dict[str, Any] | None = None

    def get_scene_or_file_name(self) -> str:
        if self.scene_name and self.scene_name.strip():
            return self.scene_name
        for value in (self.relative_path, self.path):
            if value and value.strip():
                return os.path.splitext(os.path.basename(value.replace("\\", "/")))[0]
        return ""


@dataclass
class Episode:
    id: int = 0
    series_id: int = 0
    season_number: int = 0
    episode_number: int = 0
    absolute_episode_number: int | None = None
    title: str | None = None
    air_date: date | None = None
    runtime: int = 0
    monitored: bool = True
    episode_file_id: int = 0
    episode_file: EpisodeFile | None = None
    last_search_time: datetime | None = None
    aired_at: datetime | None = None  # the air time from TVmaze, when known

    @property
    def air_date_utc(self) -> datetime | None:
        """Sonarr's AirDateUtc: the TVmaze air time, else the start of TMDB's air date (UTC)."""
        if self.aired_at is not None:
            return self.aired_at
        return datetime(self.air_date.year, self.air_date.month, self.air_date.day, tzinfo=UTC) if self.air_date else None

    @property
    def has_file(self) -> bool:
        return self.episode_file_id > 0

    def __str__(self) -> str:
        return f"{self.season_number}x{self.episode_number:02d}"


@dataclass
class Season:
    season_number: int
    monitored: bool = True


@dataclass
class Series:
    id: int = 0
    tvdb_id: int = 0
    tmdb_id: int = 0
    imdb_id: str | None = None
    title: str = ""
    clean_title: str | None = None
    original_title: str | None = None
    year: int = 0
    runtime: int = 0
    status: str | None = None
    network: str | None = None
    certification: str | None = None
    monitored: bool = True
    quality_profile: Any = None  # decisions.profile.QualityProfile
    quality_profile_id: int = 0
    has_profile: bool = True  # Mastarr: False without a quality profile (managed by hand)
    series_type: str = "standard"  # standard | daily | anime
    season_folder: bool = True
    path: str = ""
    root_folder_path: str = ""
    tags: set[int] = field(default_factory=set)
    seasons: list[Season] = field(default_factory=list)
    alternative_titles: list[str] = field(default_factory=list)  # clean titles
    original_language: Any = None
    spoken_languages: list[str] | None = None  # Mastarr: TMDB's two-letter codes, None until read
    added: datetime | None = None
    series_metadata_id: int = 0

    @property
    def clean_original_title(self) -> str | None:
        from mastarr.parser.tv.parser import clean_series_title

        return clean_series_title(self.original_title) if self.original_title else None

    def season(self, number: int) -> Season | None:
        return next((s for s in self.seasons if s.season_number == number), None)

    def __str__(self) -> str:
        return f"[{self.tvdb_id or self.tmdb_id}][{self.title}]"


@dataclass
class RemoteEpisode:
    release: Any = None  # indexers.release.ReleaseInfo
    parsed: Any = None  # ParsedEpisodeInfo
    series: Series | None = None
    episodes: list[Episode] = field(default_factory=list)
    custom_formats: list[Any] = field(default_factory=list)
    custom_format_score: int = 0
    languages: list[Language] = field(default_factory=list)
    release_source: str = "unknown"
    download_allowed: bool = False
    mapped_season_number: int = 0

    @property
    def movie(self) -> Series | None:
        """The shared (Radarr-named) specifications read the title as `movie`."""
        return self.series

    def __str__(self) -> str:
        return self.release.title if self.release is not None else "[Unknown]"


# Sonarr's EpisodeHistoryEventType; the members the specifications compare (Grabbed, DownloadFolderImported) mean the same.
EpisodeHistoryEventType = MovieHistoryEventType


@dataclass
class EpisodeHistory:
    event_type: MovieHistoryEventType
    quality: Any
    date: datetime = field(default_factory=lambda: datetime.now(UTC))
    download_id: str | None = None
    source_title: str = ""
    languages: list[Language] = field(default_factory=list)
    data: dict[str, str] = field(default_factory=dict)
    episode_id: int = 0


@dataclass
class TvQueueItem:
    remote_episode: RemoteEpisode | None
    size: int = 0
    tracked_download_state: str = "downloading"
