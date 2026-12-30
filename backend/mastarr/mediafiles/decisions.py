"""Import decisions: which video files to import for a movie.

Ported from Radarr src/NzbDrone.Core/MediaFiles/MovieImport/{ImportDecisionMaker,SceneNameCalculator}.cs,
Aggregation/{AggregationService,Aggregators/*}.cs (quality, language, release group, edition and release info from
the file name, folder name and download, with the same confidence rules) and Specifications/*.cs.
TODO(ref): HasAudioTrackSpecification and the MediaInfo augmenters need ffprobe, which isn't shipped.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from typing import Any

from mastarr.core import disk
from mastarr.core.paths import get_parent_path, is_parent_path
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import ProperDownloadTypes, concat
from mastarr.decisions.movie.models import Movie, MovieHistory, MovieHistoryEventType
from mastarr.decisions.profile import QualityModelComparer
from mastarr.mediafiles import inspection
from mastarr.mediafiles.models import (
    DetectSampleResult,
    GrabbedReleaseInfo,
    ImportDecision,
    ImportRejection,
    ImportRejectionReason,
    ImportSpecDecision,
    LocalMovie,
    is_sample,
    is_video_file,
)
from mastarr.parser.common import IGNORE_CASE, net_regex
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.languages import Language
from mastarr.parser.movie.qualities import Modifier, QualityDetectionSource, QualityModel, QualitySource, Revision, find_by_source_and_resolution, remove_file_extension
from mastarr.parser.movie.parser import is_scene_title

log = logging.getLogger(__name__)

DOWNLOAD_CLIENT_WORKING_FOLDERS = "_UNPACK_|_FAILED_"
MOVIE_MULTI_PART_REGEX = [
    net_regex(r"(?<!^)(?<identifier>[ _.-]*(?:cd|dvd|p(?:(?:ar)?t)?|dis[ck])[ _.-]*[0-9]+)", IGNORE_CASE),
    net_regex(r"(?<!^)(?<identifier>[ _.-]*(?:cd|dvd|p(?:(?:ar)?t)?|dis[ck])[ _.-]*[a-d]+)", IGNORE_CASE),
]


@dataclass
class ImportContext:
    """What the import specifications look up (IConfigService, IHistoryService, ICustomFormatCalculationService)."""

    decision_context: MovieDecisionContext
    history_for_movie: Callable[[int], list[MovieHistory]] = lambda movie_id: []
    grabs_for_download: Callable[[str], list[GrabbedReleaseInfo]] = lambda download_id: []
    skip_free_space_check: bool = False
    minimum_free_space_mb: int = 100
    download_propers_and_repacks: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade
    is_sample: Callable[[Any, str], DetectSampleResult] = field(default=is_sample)
    # VideoFileInfoReader.GetMediaInfo when Settings > Media Management > Analyse video files is on
    read_media_info: Callable[[str], dict[str, Any] | None] = lambda path: None
    # Mastarr's bad release detection (Settings > Media Management)
    reject_runtime_mismatch: bool = False
    reject_missing_audio_language: bool = False
    foreign_audio: str = "original"
    audio_languages: list[str] = field(default_factory=lambda: ["en"])


# -- aggregation ----------------------------------------------------------------------------------------------


class Confidence(IntEnum):
    Fallback = 0
    Default = 1
    Tag = 2
    MediaInfo = 3


def _augment(quality: QualityModel | None) -> tuple[Any, ...] | None:
    """AugmentQualityFrom{FileName,Folder,DownloadClientItem}: confidence Tag when parsed from the name."""
    if quality is None:
        return None

    def conf(source: QualityDetectionSource) -> Confidence:
        return Confidence.Tag if source == QualityDetectionSource.Name else Confidence.Fallback

    return (
        quality.quality.source, conf(quality.source_detection_source),
        quality.quality.resolution, conf(quality.resolution_detection_source),
        quality.quality.modifier, conf(quality.modifier_detection_source),
        quality.revision, conf(quality.revision_detection_source),
    )  # fmt: skip


def aggregate_quality(local: LocalMovie) -> QualityModel:
    """AggregateQuality: the most confident source, resolution, modifier and revision across file, folder and download."""
    source, source_conf = QualitySource.UNKNOWN, Confidence.Default
    resolution, resolution_conf = 0, Confidence.Default
    modifier, modifier_conf = Modifier.NONE, Confidence.Default
    revision, revision_conf = Revision(1), Confidence.Default
    candidates = [
        _augment(local.file_movie_info.quality if local.file_movie_info else None),
        _augment(local.folder_movie_info.quality if local.folder_movie_info else None),
        _augment(local.download_client_movie_info.quality if local.download_client_movie_info else None),
    ]
    for item in candidates:
        if item is None:
            continue
        a_source, a_source_conf, a_res, a_res_conf, a_mod, a_mod_conf, a_rev, a_rev_conf = item
        if source == QualitySource.UNKNOWN or (a_source_conf > source_conf and a_source != QualitySource.UNKNOWN):
            source, source_conf = a_source, a_source_conf
        if resolution == 0 or (a_res_conf > resolution_conf and a_res > 0):
            resolution, resolution_conf = a_res, a_res_conf
        if a_mod > modifier or (a_mod_conf > modifier_conf and a_mod != Modifier.NONE):
            modifier, modifier_conf = a_mod, a_mod_conf
        if a_rev is not None:
            if a_rev_conf > revision_conf:
                revision, revision_conf = a_rev, a_rev_conf
            elif a_rev_conf == revision_conf and a_rev.compare_to(revision) > 0:
                revision, revision_conf = a_rev, a_rev_conf
    quality = QualityModel(find_by_source_and_resolution(source, resolution, modifier), revision)
    quality.resolution_detection_source = QualityDetectionSource.Extension if resolution_conf == Confidence.Fallback else QualityDetectionSource.Name
    quality.source_detection_source = QualityDetectionSource.Extension if source_conf == Confidence.Fallback else QualityDetectionSource.Name
    quality.revision_detection_source = QualityDetectionSource.Name if revision_conf == Confidence.Tag else QualityDetectionSource.Unknown
    return quality


def aggregate(local: LocalMovie, context: ImportContext) -> LocalMovie:
    """AggregationService.Augment and its aggregators."""
    if local.download_client_movie_info is None and local.folder_movie_info is None and local.file_movie_info is None and is_video_file(local.path):
        raise AugmentingFailedError(f"Unable to parse movie info from path: {local.path}")
    local.size = disk.get_file_size(local.path)
    local.scene_name = scene_name(local) if local.scene_source else None
    if is_video_file(local.path):
        local.media_info = context.read_media_info(local.path)
    local.quality = aggregate_quality(local)
    # AggregateLanguage: the movie's original language unless a name says otherwise
    languages = [local.movie.metadata.original_language if local.movie else Language.Unknown]
    for info in (local.file_movie_info, local.folder_movie_info, local.download_client_movie_info):
        found = info.languages if info is not None else None
        if found and not (len(found) == 1 and Language.Unknown in found):
            languages = list(found)
    local.languages = languages
    # AggregateReleaseGroup / AggregateEdition: download, then folder, then file
    for attr in ("release_group", "edition"):
        value = None
        for info in (local.download_client_movie_info, local.folder_movie_info, local.file_movie_info):
            candidate = getattr(info, attr, None) if info is not None else None
            if candidate and candidate.strip():
                value = candidate
                break
        setattr(local, attr, value)
    # AggregateReleaseInfo
    if local.download_item is not None:
        grabs = context.grabs_for_download(local.download_item.download_id)
        if grabs:
            local.release = GrabbedReleaseInfo(grabs[0].title, grabs[0].indexer, grabs[0].size, sorted({i for g in grabs for i in g.movie_ids}))
    return local


class AugmentingFailedError(Exception):
    pass


def scene_name(local: LocalMovie) -> str | None:
    """SceneNameCalculator.GetSceneName."""
    info = local.download_client_movie_info
    if not local.other_video_files and info is not None and info.release_title:
        return remove_file_extension(info.release_title)
    file_name = os.path.splitext(os.path.basename(local.path.rstrip(" ")))[0]
    if is_scene_title(file_name):
        return file_name
    folder_title = local.folder_movie_info.release_title if local.folder_movie_info else None
    if not local.other_video_files and folder_title and folder_title.strip() and is_scene_title(folder_title):
        return folder_title
    return None


# -- specifications ---------------------------------------------------------------------------------------------


Spec = Callable[[LocalMovie, Any, ImportContext], ImportSpecDecision]


def already_imported(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """AlreadyImportedSpecification."""
    if item is None:
        return ImportSpecDecision.accept()
    movie = local.movie
    assert movie is not None
    if not movie.has_file:
        return ImportSpecDecision.accept()
    history = sorted(context.history_for_movie(movie.id), key=lambda h: h.date, reverse=True)
    last_imported = next((h for h in history if h.download_id == item.download_id and h.event_type == MovieHistoryEventType.DownloadFolderImported), None)
    last_grabbed = next((h for h in history if h.download_id == item.download_id and h.event_type == MovieHistoryEventType.Grabbed), None)
    if last_imported is None:
        return ImportSpecDecision.accept()
    if last_grabbed is not None:
        # If the release was grabbed again after importing don't reject it
        if last_grabbed.date > last_imported.date:
            return ImportSpecDecision.accept()
        if last_imported.date > last_grabbed.date:
            return ImportSpecDecision.reject(ImportRejectionReason.MovieAlreadyImported, f"Movie file already imported at {last_imported.date.isoformat()}")
    else:
        return ImportSpecDecision.reject(ImportRejectionReason.MovieAlreadyImported, f"Movie file already imported at {last_imported.date.isoformat()}")
    return ImportSpecDecision.accept()


def free_space(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """FreeSpaceSpecification."""
    if context.skip_free_space_check or local.existing_file:
        return ImportSpecDecision.accept()
    try:
        assert local.movie is not None
        available = disk.get_available_space(os.path.dirname(local.movie.path.rstrip("\\/")))
        if available is None:
            return ImportSpecDecision.accept()
        if available < local.size + context.minimum_free_space_mb * 1024 * 1024:
            log.warning("Not enough free space (%s) to import: %s (%s)", available, local, local.size)
            return ImportSpecDecision.reject(ImportRejectionReason.MinimumFreeSpace, "Not enough free space")
    except OSError:
        log.exception("Unable to check free disk space while importing: %s", local.path)
    return ImportSpecDecision.accept()


def matches_grab(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """MatchesGrabSpecification."""
    if local.existing_file:
        return ImportSpecDecision.accept()
    release = local.release
    if release is None or not release.movie_ids:
        return ImportSpecDecision.accept()
    assert local.movie is not None
    if all(i != local.movie.id for i in release.movie_ids):
        return ImportSpecDecision.reject(ImportRejectionReason.MovieNotFoundInRelease, f"Movie {local.movie} was not found in the grabbed release: {release.title}")
    return ImportSpecDecision.accept()


def not_multi_part(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """NotMultiPartSpecification."""
    if any(r.search(local.path) for r in MOVIE_MULTI_PART_REGEX):
        files = disk.get_files(get_parent_path(local.path) or os.path.dirname(local.path), False)
        for r in MOVIE_MULTI_PART_REGEX:
            if sum(1 for f in files if r.sub("", f) == r.sub("", local.path)) > 1:
                return ImportSpecDecision.reject(ImportRejectionReason.MultiPartMovie, "File is suspected multi-part file, Mastarr doesn't support this")
    return ImportSpecDecision.accept()


def not_sample(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """NotSampleSpecification."""
    if local.existing_file:
        return ImportSpecDecision.accept()
    assert local.movie is not None
    sample = context.is_sample(local.movie.metadata, local.path)
    if sample == DetectSampleResult.Sample:
        return ImportSpecDecision.reject(ImportRejectionReason.Sample, "Sample")
    if sample == DetectSampleResult.Indeterminate:
        return ImportSpecDecision.reject(ImportRejectionReason.SampleIndeterminate, "Unable to determine if file is a sample")
    return ImportSpecDecision.accept()


def not_unpacking(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """NotUnpackingSpecification (on Linux a working folder always means unpacking; elsewhere a recent write)."""
    if local.existing_file:
        return ImportSpecDecision.accept()
    for working in DOWNLOAD_CLIENT_WORKING_FOLDERS.split("|"):
        parent = os.path.dirname(local.path)
        while parent and os.path.dirname(parent) != parent:
            if os.path.basename(parent).startswith(working):
                if os.name != "nt":
                    return ImportSpecDecision.reject(ImportRejectionReason.Unpacking, "File is still being unpacked")
                modified = datetime.fromtimestamp(os.path.getmtime(local.path), UTC)
                if modified > datetime.now(UTC) - timedelta(minutes=5):
                    return ImportSpecDecision.reject(ImportRejectionReason.Unpacking, "File is still being unpacked")
            parent = os.path.dirname(parent)
    return ImportSpecDecision.accept()


def upgrade(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """UpgradeSpecification."""
    movie = local.movie
    assert movie is not None
    profile = movie.quality_profile
    comparer = QualityModelComparer(profile)
    if movie.movie_file_id > 0:
        movie_file = movie.movie_file
        if movie_file is None:
            return ImportSpecDecision.accept()
        quality_compare = comparer.compare_qualities(local.quality.quality, movie_file.quality.quality)
        if quality_compare < 0:
            return ImportSpecDecision.reject(
                ImportRejectionReason.NotQualityUpgrade,
                f"Not an upgrade for existing movie file. Existing quality: {movie_file.quality.quality}. New Quality {local.quality.quality}.",
            )
        # Same quality, propers/repacks are preferred and it is not a revision update. Reject revision downgrade.
        if (
            quality_compare == 0
            and context.download_propers_and_repacks != ProperDownloadTypes.DoNotPrefer
            and local.quality.revision.compare_to(movie_file.quality.revision) < 0
        ):
            return ImportSpecDecision.reject(ImportRejectionReason.NotRevisionUpgrade, "Not a quality revision upgrade for existing movie file(s)")
        current_formats: list[CustomFormat] = context.decision_context.formats_for_file(movie_file, movie)
        current_score = profile.calculate_custom_format_score(current_formats)
        if quality_compare == 0 and local.custom_format_score < current_score:
            return ImportSpecDecision.reject(
                ImportRejectionReason.NotCustomFormatUpgrade,
                f"Not a Custom Format upgrade for existing movie file(s). New: [{concat(local.custom_formats)}] ({local.custom_format_score}) "
                f"do not improve on Existing: [{concat(current_formats)}] ({current_score})",
            )
    return ImportSpecDecision.accept()


def matches_runtime(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """Mastarr: a download far shorter than the movie isn't the movie (inspection.py)."""
    if not context.reject_runtime_mismatch or item is None or local.existing_file or local.movie is None:
        return ImportSpecDecision.accept()
    return inspection.runtime_decision(local.media_info, local.movie.metadata.runtime)


def has_expected_audio(local: LocalMovie, item: Any, context: ImportContext) -> ImportSpecDecision:
    """Mastarr: a download with its audio in none of the languages allowed (inspection.py)."""
    if not context.reject_missing_audio_language or item is None or local.existing_file or local.movie is None:
        return ImportSpecDecision.accept()
    meta = local.movie.metadata
    languages = inspection.accepted_audio(
        getattr(local.movie.quality_profile, "language", None), context.audio_languages, meta.original_language, meta.spoken_languages, context.foreign_audio
    )
    return inspection.audio_decision(local.media_info, languages)


# GrabbedReleaseQualitySpecification and MatchesFolderSpecification always accept in Radarr (log only / not implemented).
SPECIFICATIONS: list[Spec] = [already_imported, free_space, matches_grab, not_multi_part, not_sample, not_unpacking, upgrade, matches_runtime, has_expected_audio]


# -- ImportDecisionMaker ----------------------------------------------------------------------------------------


class ImportDecisionMaker:
    def __init__(self, context: ImportContext, specifications: list[Spec] | None = None) -> None:
        self.context = context
        self.specifications = specifications if specifications is not None else SPECIFICATIONS

    def get_import_decisions(
        self, video_files: list[str], movie: Movie, item: Any = None, folder_info: Any = None, scene_source: bool = False, existing_files: list[str] | None = None
    ) -> list[ImportDecision]:
        """GetImportDecisions. `existing_files` are the relative paths already in the library (FilterExistingFiles)."""
        files = [f for f in video_files if not existing_files or not _is_existing(f, movie, existing_files)]
        download_info = movie_parser.parse_movie_title(item.title) if item is not None else None
        non_sample_count = sum(1 for f in files if self.context.is_sample(movie.metadata, f) != DetectSampleResult.Sample)
        decisions = []
        for file in files:
            local = LocalMovie(
                path=file,
                movie=movie,
                download_client_movie_info=download_info,
                download_item=item,
                folder_movie_info=folder_info,
                scene_source=scene_source,
                existing_file=is_parent_path(movie.path, file),
                other_video_files=non_sample_count > 1,
            )
            decisions.append(self._decision(local, item))
        return decisions

    def _decision(self, local: LocalMovie, item: Any) -> ImportDecision:
        try:
            local.file_movie_info = movie_parser.parse_movie_path(local.path)
            aggregate(local, self.context)
            if local.movie is None:
                return ImportDecision(local, [ImportRejection(ImportRejectionReason.InvalidMovie, "Invalid movie")])
            context = self.context.decision_context
            local.custom_formats = context.formats_for_local(local)
            local.custom_format_score = local.movie.quality_profile.calculate_custom_format_score(local.custom_formats) if local.movie.quality_profile else 0
            decision = self.get_decision(local, item)
        except AugmentingFailedError:
            decision = ImportDecision(local, [ImportRejection(ImportRejectionReason.UnableToParse, "Unable to parse file")])
        except Exception:  # noqa: BLE001
            log.exception("Couldn't import file. %s", local.path)
            decision = ImportDecision(local, [ImportRejection(ImportRejectionReason.Error, "Unexpected error processing file")])
        if decision.rejections:
            log.debug("File rejected for the following reasons: %s", ", ".join(r.message for r in decision.rejections))
        return decision

    def get_decision(self, local: LocalMovie, item: Any) -> ImportDecision:
        rejections = []
        for spec in self.specifications:
            try:
                result = spec(local, item, self.context)
                if not result.accepted:
                    assert result.reason is not None
                    rejections.append(ImportRejection(result.reason, result.message or ""))
            except NotImplementedError:
                continue
            except Exception as e:  # noqa: BLE001
                log.exception("Couldn't evaluate decision on %s", local.path)
                rejections.append(ImportRejection(ImportRejectionReason.DecisionError, f"{spec.__name__}: {e}"))
        return ImportDecision(local, rejections)


def _is_existing(path: str, movie: Movie, existing_relative_paths: list[str]) -> bool:
    """MediaFileService.FilterExistingFiles: files already in the database for this movie."""
    if not is_parent_path(movie.path, path):
        return False
    relative = path[len(movie.path) :].strip("\\/").replace("\\", "/")
    return any(relative == p.replace("\\", "/") for p in existing_relative_paths)
