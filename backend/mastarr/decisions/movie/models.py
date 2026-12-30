"""What Radarr's decision engine reasons about: RemoteMovie, Movie, MovieMetadata, MovieFile, history and queue items.

Plain data (Radarr Parser/Model/RemoteMovie.cs, Movies/{Movie,MovieMetadata,MovieStatusType}.cs, MediaFiles/MovieFile.cs,
History/History.cs, Queue/Queue.cs) so the specifications run the same in tests and, from phase 8, on the library.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, IntEnum
from typing import Any

from mastarr.parser.movie.languages import Language


class MovieStatusType(IntEnum):
    Deleted = -1
    TBA = 0
    Announced = 1
    InCinemas = 2
    Released = 3


class DownloadRejectionReason(Enum):
    """DecisionEngine/DownloadRejectionReason.cs."""

    Unknown = 0
    UnknownMovie = 1
    UnableToParse = 2
    Error = 3
    DecisionError = 4
    Availability = 5
    MinimumAgeDelay = 6
    MinimumAgeDelayPushed = 7
    MovieNotMonitored = 8
    HistoryRecentCutoffMet = 9
    HistoryCdhDisabledCutoffMet = 10
    HistoryHigherPreference = 11
    HistoryHigherRevision = 12
    HistoryCutoffMet = 13
    HistoryCustomFormatCutoffMet = 14
    HistoryCustomFormatScore = 15
    HistoryCustomFormatScoreIncrement = 16
    HistoryUpgradesNotAllowed = 17
    NoMatchingTag = 18
    PropersDisabled = 19
    ProperForOldFile = 20
    WrongMovie = 21
    UnknownRuntime = 22
    BelowMinimumSize = 23
    AboveMaximumSize = 24
    AlreadyImportedSameHash = 25
    AlreadyImportedSameName = 26
    IndexerDisabled = 27
    Blocklisted = 28
    CustomFormatMinimumScore = 29
    MinimumFreeSpace = 30
    HardcodeSubtitles = 31
    WantedLanguage = 32
    MaximumSizeExceeded = 33
    MinimumAge = 34
    MaximumAge = 35
    Sample = 36
    ProtocolDisabled = 37
    QualityNotWanted = 38
    QualityUpgradesDisabled = 39
    QueueHigherPreference = 40
    QueueHigherRevision = 41
    QueueCutoffMet = 42
    QueueCustomFormatCutoffMet = 43
    QueueCustomFormatScore = 44
    QueueCustomFormatScoreIncrement = 45
    QueueUpgradesNotAllowed = 46
    QueuePropersDisabled = 47
    Raw = 48
    MustContainMissing = 49
    MustNotContainPresent = 50
    RepackDisabled = 51
    RepackUnknownReleaseGroup = 52
    RepackReleaseGroupDoesNotMatch = 53
    RequiredFlags = 54
    MinimumSeeders = 55
    DiskHigherPreference = 56
    DiskHigherRevision = 57
    DiskCutoffMet = 58
    DiskCustomFormatCutoffMet = 59
    DiskCustomFormatScore = 60
    DiskCustomFormatScoreIncrement = 61
    DiskUpgradesNotAllowed = 62
    # Mastarr: grabs blocked while VPN leak protection is active (spec: Decision engine)
    # Mastarr: a title without a quality profile is managed by hand (nothing automatic grabs for it)
    NoQualityProfile = 101
    # Mastarr (after Mediarium): versions nobody wants, by their names
    Upscaled = 102
    ThreeD = 103
    NotBetterQuality = 104
    # Sonarr's DownloadRejectionReason members that Radarr doesn't have
    UnknownSeries = 200
    UnknownEpisode = 201
    SeriesNotMonitored = 202
    EpisodeNotMonitored = 203
    WrongEpisode = 204
    WrongSeason = 205
    WrongSeries = 206
    FullSeason = 207
    FullSeasonNotAired = 208
    MultiSeason = 209
    ExistingFileHasMoreEpisodes = 210
    NotSeasonPack = 211
    SplitEpisode = 212
    DiskNotUpgrade = 213
    EpisodeAiredRecently = 214  # Mastarr: Settings > Indexers > Options > Episode delay
    ProfileMaximumSizeExceeded = 215  # Mastarr: the quality profile's maximum file size


@dataclass
class MovieMetadata:
    tmdb_id: int = 0
    imdb_id: str | None = None
    title: str = ""
    year: int = 0
    runtime: int = 0
    original_title: str | None = None
    clean_title: str | None = None
    certification: str | None = None
    collection_title: str | None = None
    status: MovieStatusType = MovieStatusType.TBA
    secondary_year: int | None = None
    alternative_titles: list[str] = field(default_factory=list)  # clean titles (AlternativeTitle.CleanTitle)

    @property
    def clean_original_title(self) -> str | None:
        from mastarr.parser.movie.parser import clean_movie_title

        return clean_movie_title(self.original_title) if self.original_title else None
    in_cinemas: datetime | None = None
    physical_release: datetime | None = None
    digital_release: datetime | None = None
    original_language: Language = field(default_factory=lambda: Language.English)
    spoken_languages: list[str] | None = None  # Mastarr: TMDB's two-letter codes, None until read


@dataclass
class MovieFile:
    id: int = 0
    quality: Any = None  # QualityModel
    languages: list[Language] = field(default_factory=list)
    release_group: str | None = None
    edition: str | None = None
    size: int = 0
    indexer_flags: int = 0
    scene_name: str | None = None
    relative_path: str | None = None
    original_file_path: str | None = None
    date_added: datetime = field(default_factory=lambda: datetime.now(UTC))
    movie_id: int = 0
    path: str | None = None  # absolute path, filled from the movie's folder
    media_info: dict[str, Any] | None = None

    def get_scene_or_file_name(self) -> str:
        """MovieFile.GetSceneOrFileName."""
        if self.scene_name and self.scene_name.strip():
            return self.scene_name
        for value in (self.relative_path, self.path):
            if value and value.strip():
                return os.path.splitext(os.path.basename(value.replace("\\", "/")))[0]
        return ""


@dataclass
class Movie:
    id: int = 0
    monitored: bool = True
    quality_profile: Any = None  # decisions.profile.QualityProfile
    minimum_availability: MovieStatusType = MovieStatusType.Released
    tags: set[int] = field(default_factory=set)
    movie_file_id: int = 0
    movie_file: MovieFile | None = None
    metadata: MovieMetadata = field(default_factory=MovieMetadata)
    path: str = ""
    root_folder_path: str = ""
    quality_profile_id: int = 0
    has_profile: bool = True  # Mastarr: False without a quality profile (managed by hand)
    movie_metadata_id: int = 0
    added: datetime | None = None
    last_search_time: datetime | None = None

    @property
    def title(self) -> str:
        return self.metadata.title

    @property
    def year(self) -> int:
        return self.metadata.year

    @property
    def has_file(self) -> bool:
        return self.movie_file_id > 0

    def _minimum_availability_date(self) -> tuple[datetime | None, str | None]:
        """Movie.IsAvailable's date: (date, None), or (None, "min") for always available, (None, "max") for never."""
        meta = self.metadata
        if self.minimum_availability in (MovieStatusType.TBA, MovieStatusType.Announced):
            return None, "min"
        if self.minimum_availability == MovieStatusType.InCinemas and meta.in_cinemas is not None:
            return meta.in_cinemas, None
        if meta.physical_release is not None and meta.digital_release is not None:
            return min(meta.physical_release, meta.digital_release), None
        if meta.physical_release is not None:
            return meta.physical_release, None
        if meta.digital_release is not None:
            return meta.digital_release, None
        if meta.in_cinemas is not None:
            return meta.in_cinemas + timedelta(days=90), None
        return None, "max"

    def is_available(self, delay: int = 0, now: datetime | None = None) -> bool:
        """Movie.IsAvailable."""
        now = now or datetime.now(UTC)
        minimum, unbounded = self._minimum_availability_date()
        if unbounded == "min":
            return True
        if unbounded == "max" or minimum is None:
            return False
        return now >= _aware(minimum) + timedelta(days=delay)

    def released_at(self) -> datetime | None:
        """When it came out, for the scheduled search's window (Mastarr): its availability date, else its earliest
        known release."""
        minimum, _ = self._minimum_availability_date()
        meta = self.metadata
        dates = [d for d in (minimum, meta.in_cinemas, meta.digital_release, meta.physical_release) if d is not None]
        return _aware(minimum) if minimum is not None else (_aware(min(dates)) if dates else None)

    def __str__(self) -> str:
        return f"[{self.metadata.tmdb_id}][{self.metadata.title} ({self.metadata.year})]"


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


@dataclass
class RemoteMovie:
    release: Any = None  # indexers.release.ReleaseInfo
    parsed: Any = None  # ParsedMovieInfo
    movie: Movie | None = None
    custom_formats: list[Any] = field(default_factory=list)
    custom_format_score: int = 0
    languages: list[Language] = field(default_factory=list)
    release_source: str = "unknown"
    download_allowed: bool = False

    def __str__(self) -> str:
        return self.release.title if self.release is not None else "[Unknown]"


class MovieHistoryEventType(Enum):
    Unknown = 0
    Grabbed = 1
    DownloadFolderImported = 3
    DownloadFailed = 4
    MovieFileDeleted = 6
    MovieFolderImported = 7
    MovieFileRenamed = 8
    DownloadIgnored = 9


@dataclass
class MovieHistory:
    event_type: MovieHistoryEventType
    quality: Any
    date: datetime = field(default_factory=lambda: datetime.now(UTC))
    download_id: str | None = None
    source_title: str = ""
    languages: list[Language] = field(default_factory=list)
    data: dict[str, str] = field(default_factory=dict)


@dataclass
class QueueItem:
    remote_movie: RemoteMovie | None
    size: int = 0
    tracked_download_state: str = "downloading"  # TrackedDownloadState: downloading | importPending | failedPending ...
