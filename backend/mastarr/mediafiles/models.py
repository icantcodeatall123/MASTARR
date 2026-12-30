"""Import models.

Ported from Radarr src/NzbDrone.Core/MediaFiles/{FileExtensions,MovieImport/{ImportDecision,ImportRejection,
ImportRejectionReason,ImportResult,ImportResultType,ImportMode,ImportSpecDecision,DetectSample}}.cs and
Parser/Model/LocalMovie.cs.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import regex

from mastarr.decisions.movie.models import Movie, MovieMetadata
from mastarr.parser.movie.qualities import MEDIA_FILE_EXTENSIONS

log = logging.getLogger(__name__)

ARCHIVE_EXTENSIONS = {".7z", ".bz2", ".gz", ".r00", ".rar", ".tar.bz2", ".tar.gz", ".tar", ".tb2", ".tbz2", ".tgz", ".zip"}
DANGEROUS_EXTENSIONS = {".arj", ".lnk", ".lzh", ".ps1", ".scr", ".vbs", ".zipx"}
EXECUTABLE_EXTENSIONS = {".bat", ".cmd", ".exe", ".sh"}


def is_video_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in MEDIA_FILE_EXTENSIONS


class ImportMode(Enum):
    AUTO = "auto"
    MOVE = "move"
    COPY = "copy"


class ImportRejectionReason(Enum):
    Unknown = 0
    FileLocked = 1
    UnknownMovie = 2
    DangerousFile = 3
    ExecutableFile = 4
    ArchiveFile = 5
    MovieFolder = 6
    InvalidFilePath = 7
    UnsupportedExtension = 8
    InvalidMovie = 9
    UnableToParse = 10
    Error = 11
    DecisionError = 12
    MovieAlreadyImported = 13
    MinimumFreeSpace = 14
    NoAudio = 15
    MovieNotFoundInRelease = 16
    Sample = 17
    SampleIndeterminate = 18
    Unpacking = 19
    MultiPartMovie = 20
    NotQualityUpgrade = 21
    NotRevisionUpgrade = 22
    NotCustomFormatUpgrade = 23
    # Sonarr's ImportRejectionReason members that Radarr doesn't have
    UnknownSeries = 100
    PartialSeason = 101
    SeasonExtra = 102
    InvalidSeasonOrEpisode = 103
    NoEpisodes = 104
    EpisodeAlreadyImported = 105
    TitleMissing = 106
    TitleTba = 107
    FullSeason = 108
    EpisodeUnexpected = 109
    EpisodeNotFoundInRelease = 110
    ExistingFileHasMoreEpisodes = 111
    SplitEpisode = 112
    SeriesFolder = 113
    # Mastarr's bad release detection (mediafiles/inspection.py)
    PasswordProtected = 300
    RuntimeMismatch = 301
    WrongAudioLanguage = 302


@dataclass
class ImportRejection:
    reason: ImportRejectionReason
    message: str

    def to_dict(self) -> dict[str, str]:
        return {"reason": self.reason.name, "message": self.message}


@dataclass
class GrabbedReleaseInfo:
    """Parser/Model/GrabbedReleaseInfo.cs."""

    title: str
    indexer: str = ""
    size: int = 0
    movie_ids: list[int] = field(default_factory=list)


@dataclass
class LocalMovie:
    path: str
    movie: Movie | None = None
    size: int = 0
    file_movie_info: Any = None  # ParsedMovieInfo
    download_client_movie_info: Any = None
    folder_movie_info: Any = None
    download_item: Any = None  # DownloadClientItem
    quality: Any = None  # QualityModel
    languages: list[Any] = field(default_factory=list)
    release_group: str | None = None
    edition: str | None = None
    scene_name: str | None = None
    scene_source: bool = False
    existing_file: bool = False
    other_video_files: bool = False
    indexer_flags: int = 0
    custom_formats: list[Any] = field(default_factory=list)
    custom_format_score: int = 0
    release: GrabbedReleaseInfo | None = None
    media_info: dict[str, Any] | None = None

    def __str__(self) -> str:
        return self.path


@dataclass
class ImportDecision:
    local_movie: LocalMovie | None  # or a tv.imports.LocalEpisode
    rejections: list[ImportRejection] = field(default_factory=list)

    @property
    def local(self) -> Any:
        return self.local_movie

    @property
    def approved(self) -> bool:
        return not self.rejections


class ImportResultType(Enum):
    Imported = "imported"
    Rejected = "rejected"
    Skipped = "skipped"


@dataclass
class ImportResult:
    decision: ImportDecision
    errors: list[str] = field(default_factory=list)

    @property
    def result(self) -> ImportResultType:
        if self.errors:
            return ImportResultType.Rejected if not self.decision.approved else ImportResultType.Skipped
        return ImportResultType.Imported


@dataclass
class ImportSpecDecision:
    accepted: bool
    reason: ImportRejectionReason | None = None
    message: str | None = None

    @staticmethod
    def accept() -> ImportSpecDecision:
        return ImportSpecDecision(True)

    @staticmethod
    def reject(reason: ImportRejectionReason, message: str) -> ImportSpecDecision:
        return ImportSpecDecision(False, reason, message)


# -- DetectSample -----------------------------------------------------------------------------------------


class DetectSampleResult(Enum):
    Indeterminate = 0
    Sample = 1
    NotSample = 2


SAMPLE_SIZE_LIMIT = 70 * 1024 * 1024
_SAMPLE_NAME = regex.compile(r"\bsample\b", regex.IGNORECASE)


# shutil.which walks every PATH entry (~6 ms on a long PATH) and a disk scan asks once per file, so the answer is kept
# for a while (installing ffprobe is noticed within FFPROBE_RECHECK seconds).
FFPROBE_RECHECK = 600.0
_ffprobe: tuple[float, str | None] | None = None


def _ffprobe_path() -> str | None:
    global _ffprobe
    now = time.monotonic()
    if _ffprobe is None or now - _ffprobe[0] >= FFPROBE_RECHECK:
        _ffprobe = (now, shutil.which("ffprobe"))
    return _ffprobe[1]


def _runtime_seconds(path: str) -> float | None:
    """VideoFileInfoReader.GetRunTime through ffprobe, when it's installed."""
    ffprobe = _ffprobe_path()
    if ffprobe is None:
        return None
    try:
        out = subprocess.run(  # noqa: S603 - fixed arguments, path passed as one argument
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", path],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return float(out.stdout.strip()) if out.returncode == 0 and out.stdout.strip() else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _minimum_allowed_runtime(movie: MovieMetadata) -> int:
    if movie.runtime <= 3:
        return 15  # Anime short - 15 seconds
    if movie.runtime <= 10:
        return 90  # Webisodes - 90 seconds
    if movie.runtime <= 30:
        return 300  # 30 minute episodes - 5 minutes
    return 600  # 60 minute episodes - 10 minutes


def is_sample(movie: MovieMetadata, path: str) -> DetectSampleResult:
    """DetectSample.IsSample.

    TODO(ref): Radarr reads the runtime with ffprobe, which the image doesn't ship. When ffprobe isn't available a file
    is a sample when its name says "sample" or it's under 70 MB (Radarr's earlier size rule) instead of indeterminate.
    """
    extension = os.path.splitext(path)[1].lower()
    if extension in (".flv", ".strm", ".iso", ".img", ".m2ts"):
        return DetectSampleResult.NotSample
    runtime = _runtime_seconds(path)
    if runtime is None:
        try:
            size = os.path.getsize(path)
        except OSError:
            return DetectSampleResult.Indeterminate
        if size < SAMPLE_SIZE_LIMIT or (_SAMPLE_NAME.search(os.path.basename(path)) and size < 10 * SAMPLE_SIZE_LIMIT):
            return DetectSampleResult.Sample
        return DetectSampleResult.NotSample
    if runtime == 0:
        log.error("[%s] has a runtime of 0, is it a valid video file?", path)
        return DetectSampleResult.Sample
    if runtime < _minimum_allowed_runtime(movie):
        return DetectSampleResult.Sample
    return DetectSampleResult.NotSample
