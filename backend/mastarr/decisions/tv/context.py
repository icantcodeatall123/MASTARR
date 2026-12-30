"""What Sonarr's specifications look up (ICustomFormatCalculationService, IQueueService, IBlocklistService,
IHistoryService, IEpisodeService), as fields of one object like the movie context, which it extends so the shared
release-level specifications find the same names."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from mastarr.customformats import calculation
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.tv.models import Episode, EpisodeFile, EpisodeHistory, RemoteEpisode, Series, TvQueueItem
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.tv import parser as tv_parser


@dataclass
class SeriesDecisionContext(MovieDecisionContext):
    queue: Callable[[], list[TvQueueItem]] = lambda: []  # type: ignore[assignment]
    blocklisted: Callable[[int, ReleaseInfo], bool] = lambda series_id, release: False
    history_for_episode: Callable[[int], list[EpisodeHistory]] = lambda episode_id: []
    episodes_in_file: Callable[[int], list[Episode]] = lambda episode_file_id: []
    # IEpisodeService.GetEpisodesBySeason(seriesId, seasonNumber), ordered by episode number
    episodes_in_season: Callable[[int, int], list[Episode]] = lambda series_id, season_number: []
    file_exists: Callable[[str], bool] = field(default=os.path.isfile)

    def most_recent_for_episode(self, episode_id: int) -> EpisodeHistory | None:
        history = self.history_for_episode(episode_id)
        return max(history, key=lambda h: h.date) if history else None

    def formats_for_remote(self, remote: RemoteEpisode, size: int) -> list[CustomFormat]:  # type: ignore[override]
        flags = int(remote.release.tv_flags()) if remote.release is not None else 0
        original = remote.series.original_language if remote.series is not None else None
        source = calculation.tv_input(remote.parsed, size, flags, remote.languages, original_language=original)
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_file(self, episode_file: EpisodeFile, series: Series) -> list[CustomFormat]:  # type: ignore[override]
        """ParseCustomFormat(EpisodeFile, Series): the scene name, else the original or relative file name."""
        release_title = ""
        if episode_file.scene_name and episode_file.scene_name.strip():
            release_title = episode_file.scene_name
        elif episode_file.original_file_path and episode_file.original_file_path.strip():
            release_title = os.path.basename(episode_file.original_file_path)
        elif episode_file.relative_path and episode_file.relative_path.strip():
            release_title = os.path.basename(episode_file.relative_path)
        parsed = tv_parser.parse_title(release_title) if release_title else None
        info = tv_parser.ParsedEpisodeInfo(
            series_title=series.title,
            release_title=release_title,
            quality=episode_file.quality,
            languages=list(episode_file.languages),
            release_group=episode_file.release_group,
            season_numbers=parsed.season_numbers if parsed else [],
            episode_numbers=parsed.episode_numbers if parsed else [],
            full_season=parsed.full_season if parsed else False,
        )
        filename = os.path.basename(episode_file.relative_path) if episode_file.relative_path else None
        source = calculation.tv_input(info, episode_file.size, episode_file.indexer_flags, episode_file.languages, filename, series.original_language)
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_local(self, local: Any) -> list[CustomFormat]:
        """ParseCustomFormat(LocalEpisode)."""
        name = os.path.basename(local.path)
        title = local.scene_name if local.scene_name and local.scene_name.strip() else os.path.splitext(name)[0]
        parsed = tv_parser.parse_title(title)
        info = tv_parser.ParsedEpisodeInfo(
            series_title=local.series.title,
            release_title=title,
            quality=local.quality,
            languages=list(local.languages),
            release_group=local.release_group,
            season_numbers=parsed.season_numbers if parsed else [],
            episode_numbers=parsed.episode_numbers if parsed else [],
            full_season=parsed.full_season if parsed else False,
        )
        source = calculation.tv_input(info, local.size, local.indexer_flags, local.languages, name, local.series.original_language)
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_history(self, history: EpisodeHistory, series: Series) -> list[CustomFormat]:  # type: ignore[override]
        """ParseCustomFormat(EpisodeHistory, Series)."""
        parsed = tv_parser.parse_title(history.source_title)
        info = tv_parser.ParsedEpisodeInfo(
            series_title=series.title,
            release_title=history.source_title,
            quality=history.quality,
            languages=list(history.languages),
            release_group=parsed.release_group if parsed else None,
            season_numbers=parsed.season_numbers if parsed else [],
            episode_numbers=parsed.episode_numbers if parsed else [],
            full_season=parsed.full_season if parsed else False,
        )
        size = int(history.data.get("size") or 0) if str(history.data.get("size") or "0").isdigit() else 0
        flags = int(history.data.get("indexer_flags") or 0) if str(history.data.get("indexer_flags") or "0").isdigit() else 0
        source = calculation.tv_input(info, size, flags, history.languages, original_language=series.original_language)
        return calculation.parse_custom_formats(source, self.formats)
