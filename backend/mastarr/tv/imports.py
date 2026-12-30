"""Import decisions for episode files.

Ported from Sonarr src/NzbDrone.Core/MediaFiles/EpisodeImport/{ImportDecisionMaker,SceneNameCalculator}.cs,
Aggregation/Aggregators/{AggregateEpisodes,AggregateQuality,AggregateLanguage,AggregateReleaseGroup,AggregateReleaseInfo}.cs
and Specifications/{AlreadyImported,EpisodeTitle,FreeSpace,FullSeason,MatchesFolder,MatchesGrab,NotSample,NotUnpacking,
SameEpisodesImport,SplitEpisode,Upgrade}Specification.cs. The movie import's helpers (unpacking, free space) are shared.
TODO(ref): HasAudioTrack and the MediaInfo augmenters need ffprobe; anime (AbsoluteEpisodeNumber) and scene numbering
(UnverifiedSceneNumbering) are deferred.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import IntEnum
from typing import Any

from mastarr.mediafiles import inspection
from mastarr.core import disk
from mastarr.core.paths import is_parent_path
from mastarr.decisions.core import ProperDownloadTypes, concat
from mastarr.decisions.movie.models import MovieMetadata
from mastarr.decisions.profile import QualityModelComparer
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import Episode, EpisodeHistory, EpisodeHistoryEventType, Series
from mastarr.mediafiles.models import DetectSampleResult, ImportDecision, ImportRejection, ImportRejectionReason, ImportSpecDecision, is_sample
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.languages import Language
from mastarr.parser.tv.qualities import QualityDetectionSource, QualityModel, QualitySource, Revision, find_by_source_and_resolution, remove_file_extension
from mastarr.tv.parsing import ParsingService

log = logging.getLogger(__name__)

R = ImportRejectionReason


@dataclass
class GrabbedEpisodes:
    title: str
    indexer: str = ""
    size: int = 0
    episode_ids: list[int] = field(default_factory=list)


@dataclass
class LocalEpisode:
    path: str
    series: Series | None = None
    episodes: list[Episode] = field(default_factory=list)
    size: int = 0
    file_episode_info: Any = None  # ParsedEpisodeInfo
    download_client_episode_info: Any = None
    folder_episode_info: Any = None
    download_item: Any = None
    quality: Any = None
    languages: list[Any] = field(default_factory=list)
    release_group: str | None = None
    scene_name: str | None = None
    scene_source: bool = False
    existing_file: bool = False
    other_video_files: bool = False
    indexer_flags: int = 0
    custom_formats: list[Any] = field(default_factory=list)
    custom_format_score: int = 0
    release: GrabbedEpisodes | None = None
    media_info: dict[str, Any] | None = None

    @property
    def season_number(self) -> int:
        return self.episodes[0].season_number if self.episodes else 0

    def __str__(self) -> str:
        return self.path


@dataclass
class TvImportContext:
    decision_context: SeriesDecisionContext
    parsing: ParsingService
    history_for_episode: Callable[[int], list[EpisodeHistory]] = lambda episode_id: []
    grabs_for_download: Callable[[str], list[GrabbedEpisodes]] = lambda download_id: []
    episodes_in_file: Callable[[int], list[Episode]] = lambda episode_file_id: []
    skip_free_space_check: bool = False
    minimum_free_space_mb: int = 100
    download_propers_and_repacks: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade
    episode_title_required: bool = True  # EpisodeTitleRequiredType.Always, when the naming format uses the title
    is_sample: Callable[[Any, str], DetectSampleResult] = field(default=is_sample)
    # VideoFileInfoReader.GetMediaInfo when Settings > Media Management > Analyse video files is on
    read_media_info: Callable[[str], dict[str, Any] | None] = lambda path: None
    # Mastarr's bad release detection (Settings > Media Management)
    reject_runtime_mismatch: bool = False
    reject_missing_audio_language: bool = False
    foreign_audio: str = "original"
    audio_languages: list[str] = field(default_factory=lambda: ["en"])


def sample_check(context: TvImportContext, local: LocalEpisode, path: str) -> DetectSampleResult:
    runtime = local.episodes[0].runtime if local.episodes and local.episodes[0].runtime else (local.series.runtime if local.series else 0)
    return context.is_sample(MovieMetadata(runtime=runtime), path)


# -- aggregation ----------------------------------------------------------------------------------------------------


class Confidence(IntEnum):
    Fallback = 0
    Default = 1
    Tag = 2


def aggregate_quality(local: LocalEpisode) -> QualityModel:
    """AggregateQuality: the most confident source, resolution and revision across file, folder and download."""
    source, source_conf = QualitySource.Unknown, Confidence.Default
    resolution, resolution_conf = 0, Confidence.Default
    revision, revision_conf = Revision(1), Confidence.Default

    def conf(detected: QualityDetectionSource) -> Confidence:
        return Confidence.Tag if detected == QualityDetectionSource.Name else Confidence.Fallback

    for info in (local.file_episode_info, local.folder_episode_info, local.download_client_episode_info):
        quality = info.quality if info is not None else None
        if quality is None:
            continue
        if source == QualitySource.Unknown or (conf(quality.source_detection_source) > source_conf and quality.quality.source != QualitySource.Unknown):
            source, source_conf = quality.quality.source, conf(quality.source_detection_source)
        if resolution == 0 or (conf(quality.resolution_detection_source) > resolution_conf and quality.quality.resolution > 0):
            resolution, resolution_conf = quality.quality.resolution, conf(quality.resolution_detection_source)
        rev_conf = conf(quality.revision_detection_source)
        if rev_conf > revision_conf or (rev_conf == revision_conf and quality.revision.compare_to(revision) > 0):
            revision, revision_conf = quality.revision, rev_conf
    quality = QualityModel(find_by_source_and_resolution(source, resolution), revision)
    quality.source_detection_source = QualityDetectionSource.Extension if source_conf == Confidence.Fallback else QualityDetectionSource.Name
    quality.resolution_detection_source = QualityDetectionSource.Extension if resolution_conf == Confidence.Fallback else QualityDetectionSource.Name
    quality.revision_detection_source = QualityDetectionSource.Name if revision_conf == Confidence.Tag else QualityDetectionSource.Unknown
    return quality


def _best_episode_info(local: LocalEpisode, parsing: ParsingService) -> Any:
    """AggregateEpisodes.GetBestEpisodeInfo."""
    info = local.file_episode_info
    if not local.other_video_files and not tv_parser.is_scene_title(os.path.splitext(os.path.basename(local.path))[0]):
        for other in (local.download_client_episode_info, local.folder_episode_info):
            if other is not None and not other.full_season and (info is None or info.is_absolute_numbering or not other.is_absolute_numbering):
                info = other
                break
    if info is None and local.series is not None:
        info = parsing.parse_special_episode_title(info, os.path.splitext(os.path.basename(local.path))[0], local.series)
    return info


def aggregate(local: LocalEpisode, context: TvImportContext) -> LocalEpisode:
    """AggregationService.Augment: episodes, quality, languages, release group and grabbed release."""
    local.size = disk.get_file_size(local.path)
    local.media_info = context.read_media_info(local.path)
    assert local.series is not None
    best = _best_episode_info(local, context.parsing)
    if best is not None:
        local.episodes = context.parsing.get_episodes(best, local.series)
        if not local.episodes and best.is_possible_special_episode:
            special = context.parsing.parse_special_episode_title(best, os.path.splitext(os.path.basename(local.path))[0], local.series)
            if special is not None:
                local.episodes = context.parsing.get_episodes(special, local.series)
    local.scene_name = scene_name(local) if local.scene_source else None
    local.quality = aggregate_quality(local)
    # AggregateLanguage: file, then folder, then download client; else the series' original language
    languages: list[Any] = [local.series.original_language or Language.Unknown]
    for info in (local.download_client_episode_info, local.folder_episode_info, local.file_episode_info):
        found = info.languages if info is not None else None
        if found and not (len(found) == 1 and Language.Unknown in found):
            languages = list(found)
    local.languages = languages
    for info in (local.download_client_episode_info, local.folder_episode_info, local.file_episode_info):
        group = info.release_group if info is not None else None
        if group and group.strip():
            local.release_group = group
            break
    if local.download_item is not None:
        grabs = context.grabs_for_download(local.download_item.download_id)
        if grabs:
            local.release = GrabbedEpisodes(grabs[0].title, grabs[0].indexer, grabs[0].size, sorted({i for g in grabs for i in g.episode_ids}))
    return local


def scene_name(local: LocalEpisode) -> str | None:
    """SceneNameCalculator.GetSceneName."""
    info = local.download_client_episode_info
    if not local.other_video_files and info is not None and info.release_title and not info.full_season:
        return remove_file_extension(info.release_title)
    file_name = os.path.splitext(os.path.basename(local.path.rstrip(" ")))[0]
    if tv_parser.is_scene_title(file_name):
        return file_name
    folder = local.folder_episode_info
    if not local.other_video_files and folder is not None and folder.release_title and not folder.full_season and tv_parser.is_scene_title(folder.release_title):
        return folder.release_title
    return None


# -- specifications -----------------------------------------------------------------------------------------------------

Spec = Callable[[LocalEpisode, Any, TvImportContext], ImportSpecDecision]


def _fmt(episodes: list[Episode]) -> str:
    return ", ".join(f"{e.season_number}x{e.episode_number:02d}" for e in episodes)


def already_imported(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if item is None:
        return ImportSpecDecision.accept()
    for episode in local.episodes:
        if not episode.has_file:
            continue
        history = sorted(context.history_for_episode(episode.id), key=lambda h: h.date, reverse=True)
        imported = next((h for h in history if h.download_id == item.download_id and h.event_type == EpisodeHistoryEventType.DownloadFolderImported), None)
        grabbed = next((h for h in history if h.download_id == item.download_id and h.event_type == EpisodeHistoryEventType.Grabbed), None)
        if imported is None or (grabbed is not None and grabbed.date > imported.date):
            continue
        return ImportSpecDecision.reject(R.EpisodeAlreadyImported, f"Episode file already imported at {imported.date.isoformat()}")
    return ImportSpecDecision.accept()


def episode_title(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.existing_file or not context.episode_title_required or not local.episodes:
        return ImportSpecDecision.accept()
    recent = datetime.now(UTC) - timedelta(hours=48)
    for episode in local.episodes:
        if episode.air_date_utc is not None and episode.air_date_utc < recent:
            continue
        if not episode.title or not episode.title.strip():
            return ImportSpecDecision.reject(R.TitleMissing, "Episode does not have a title and recently aired")
        if episode.title == "TBA":
            return ImportSpecDecision.reject(R.TitleTba, "Episode has a TBA title and recently aired")
    return ImportSpecDecision.accept()


def free_space(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if context.skip_free_space_check or local.existing_file or local.series is None:
        return ImportSpecDecision.accept()
    available = disk.get_available_space(os.path.dirname(local.series.path.rstrip("\\/")))
    if available is not None and available < local.size + context.minimum_free_space_mb * 1024 * 1024:
        return ImportSpecDecision.reject(R.MinimumFreeSpace, "Not enough free space")
    return ImportSpecDecision.accept()


def full_season(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.file_episode_info is not None and local.file_episode_info.full_season:
        return ImportSpecDecision.reject(R.FullSeason, "Single episode file contains all episodes in seasons. Review file name or manually import")
    return ImportSpecDecision.accept()


def matches_folder(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.existing_file or local.folder_episode_info is None or local.file_episode_info is None or local.series is None:
        return ImportSpecDecision.accept()
    folder_info, file_info = local.folder_episode_info, local.file_episode_info
    if file_info.is_possible_scene_season_special:
        file_info = context.parsing.parse_special_episode_title(file_info, file_info.release_title or "", local.series) or file_info
    if folder_info.is_possible_scene_season_special:
        folder_info = context.parsing.parse_special_episode_title(folder_info, folder_info.release_title or "", local.series) or folder_info
    folder_episodes = context.parsing.get_episodes(folder_info, local.series)
    if not folder_episodes:
        return ImportSpecDecision.accept()
    ids = {e.id for e in folder_episodes}
    unexpected = [e for e in context.parsing.get_episodes(file_info, local.series) if e.id not in ids]
    if unexpected:
        noun = "Episode" if len(unexpected) == 1 else "Episodes"
        verb = "was" if len(unexpected) == 1 else "were"
        return ImportSpecDecision.reject(R.EpisodeUnexpected, f"{noun} {_fmt(unexpected)} {verb} unexpected considering the {folder_info.release_title} folder name")
    return ImportSpecDecision.accept()


def matches_grab(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.existing_file or local.release is None or not local.release.episode_ids:
        return ImportSpecDecision.accept()
    unexpected = [e for e in local.episodes if e.id not in local.release.episode_ids]
    if unexpected:
        if len(unexpected) == 1:
            return ImportSpecDecision.reject(R.EpisodeNotFoundInRelease, f"Episode {_fmt(unexpected)} was not found in the grabbed release: {local.release.title}")
        return ImportSpecDecision.reject(R.EpisodeNotFoundInRelease, f"Episodes {_fmt(unexpected)} were not found in the grabbed release: {local.release.title}")
    return ImportSpecDecision.accept()


def not_sample(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.existing_file:
        return ImportSpecDecision.accept()
    sample = sample_check(context, local, local.path)
    if sample == DetectSampleResult.Sample:
        return ImportSpecDecision.reject(R.Sample, "Sample")
    if sample == DetectSampleResult.Indeterminate:
        return ImportSpecDecision.reject(R.SampleIndeterminate, "Unable to determine if file is a sample")
    return ImportSpecDecision.accept()


def not_unpacking(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    from mastarr.mediafiles.decisions import not_unpacking as movie_not_unpacking

    return movie_not_unpacking(local, item, context)  # type: ignore[arg-type]  # same rule, reads path and existing_file


def same_episodes(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    ids = {e.id for e in local.episodes}
    for file_id in {e.episode_file_id for e in local.episodes if e.episode_file_id}:
        if {e.id for e in context.episodes_in_file(file_id)} - ids:
            return ImportSpecDecision.reject(R.ExistingFileHasMoreEpisodes, "Episode file on disk contains more episodes than this file contains")
    return ImportSpecDecision.accept()


def split_episode(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    if local.file_episode_info is not None and local.file_episode_info.is_split_episode:
        return ImportSpecDecision.reject(R.SplitEpisode, "Single episode split into multiple files")
    return ImportSpecDecision.accept()


def upgrade(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    assert local.series is not None
    profile = local.series.quality_profile
    comparer = QualityModelComparer(profile)
    for episode in local.episodes:
        file = episode.episode_file if episode.episode_file_id > 0 else None
        if file is None:
            continue
        quality_compare = comparer.compare_qualities(local.quality.quality, file.quality.quality)
        if quality_compare < 0:
            return ImportSpecDecision.reject(R.NotQualityUpgrade, f"Not an upgrade for existing episode file(s). Existing quality: {file.quality.quality}. New Quality {local.quality.quality}.")
        if quality_compare == 0 and context.download_propers_and_repacks != ProperDownloadTypes.DoNotPrefer and local.quality.revision.compare_to(file.quality.revision) < 0:
            return ImportSpecDecision.reject(R.NotRevisionUpgrade, "Not a quality revision upgrade for existing episode file(s)")
        current = context.decision_context.formats_for_file(file, local.series)
        current_score = profile.calculate_custom_format_score(current)
        if quality_compare == 0 and local.custom_format_score < current_score:
            return ImportSpecDecision.reject(
                R.NotCustomFormatUpgrade,
                f"Not a Custom Format upgrade for existing episode file(s). New: [{concat(local.custom_formats)}] ({local.custom_format_score}) do not improve on Existing: [{concat(current)}] ({current_score})",
            )
    return ImportSpecDecision.accept()


def matches_runtime(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    """Mastarr: a download far shorter than its episodes isn't them (mediafiles/inspection.py)."""
    if not context.reject_runtime_mismatch or item is None or local.existing_file or local.series is None:
        return ImportSpecDecision.accept()
    runtime = local.episodes[0].runtime if local.episodes and local.episodes[0].runtime else local.series.runtime
    return inspection.runtime_decision(local.media_info, (runtime or 0) * max(1, len(local.episodes)))


def has_expected_audio(local: LocalEpisode, item: Any, context: TvImportContext) -> ImportSpecDecision:
    """Mastarr: a download with its audio in none of the languages allowed (mediafiles/inspection.py)."""
    if not context.reject_missing_audio_language or item is None or local.existing_file or local.series is None:
        return ImportSpecDecision.accept()
    series = local.series
    languages = inspection.accepted_audio(None, context.audio_languages, series.original_language, series.spoken_languages, context.foreign_audio)
    return inspection.audio_decision(local.media_info, languages)


SPECIFICATIONS: list[Spec] = [
    already_imported,
    episode_title,
    free_space,
    full_season,
    matches_folder,
    matches_grab,
    not_sample,
    not_unpacking,
    same_episodes,
    split_episode,
    upgrade,
    matches_runtime,
    has_expected_audio,
]


# -- ImportDecisionMaker --------------------------------------------------------------------------------------------


class EpisodeImportDecisionMaker:
    def __init__(self, context: TvImportContext, specifications: list[Spec] | None = None) -> None:
        self.context = context
        self.specifications = specifications if specifications is not None else SPECIFICATIONS

    def get_import_decisions(
        self, video_files: list[str], series: Series, item: Any = None, folder_info: Any = None, scene_source: bool = False, existing_files: list[str] | None = None
    ) -> list[ImportDecision]:
        files = [f for f in video_files if not existing_files or not _is_existing(f, series, existing_files)]
        download_info = tv_parser.parse_title(item.title) if item is not None else None
        probe = LocalEpisode(path="", series=series)
        non_samples = sum(1 for f in files if sample_check(self.context, probe, f) != DetectSampleResult.Sample)
        return [
            self._decision(
                LocalEpisode(
                    path=f,
                    series=series,
                    download_client_episode_info=download_info,
                    download_item=item,
                    folder_episode_info=folder_info,
                    scene_source=scene_source,
                    existing_file=is_parent_path(series.path, f),
                    other_video_files=non_samples > 1,
                ),
                item,
            )
            for f in files
        ]

    def _decision(self, local: LocalEpisode, item: Any) -> ImportDecision:
        try:
            local.file_episode_info = tv_parser.parse_path(local.path)
            aggregate(local, self.context)
            if not local.episodes:
                info = local.file_episode_info
                if info is not None and info.is_partial_season:
                    return ImportDecision(local, [ImportRejection(R.PartialSeason, "Partial season packs are not supported")])  # type: ignore[arg-type]
                if info is not None and info.is_season_extra:
                    return ImportDecision(local, [ImportRejection(R.SeasonExtra, "Extras are not supported")])  # type: ignore[arg-type]
                return ImportDecision(local, [ImportRejection(R.InvalidSeasonOrEpisode, "Invalid season or episode")])  # type: ignore[arg-type]
            local.custom_formats = self.context.decision_context.formats_for_local(local)
            local.custom_format_score = local.series.quality_profile.calculate_custom_format_score(local.custom_formats)  # type: ignore[union-attr]
            return self.get_decision(local, item)
        except Exception:  # noqa: BLE001
            log.exception("Couldn't import file. %s", local.path)
            return ImportDecision(local, [ImportRejection(R.Error, "Unexpected error processing file")])  # type: ignore[arg-type]

    def get_decision(self, local: LocalEpisode, item: Any) -> ImportDecision:
        rejections = []
        for spec in self.specifications:
            try:
                result = spec(local, item, self.context)
                if not result.accepted:
                    rejections.append(ImportRejection(result.reason, result.message or ""))  # type: ignore[arg-type]
            except Exception as e:  # noqa: BLE001
                log.exception("Couldn't evaluate decision on %s", local.path)
                rejections.append(ImportRejection(R.DecisionError, f"{spec.__name__}: {e}"))
        return ImportDecision(local, rejections)  # type: ignore[arg-type]


def _is_existing(path: str, series: Series, existing_relative_paths: list[str]) -> bool:
    if not is_parent_path(series.path, path):
        return False
    relative = path[len(series.path) :].strip("\\/").replace("\\", "/")
    return any(relative == p.replace("\\", "/") for p in existing_relative_paths)
