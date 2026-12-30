"""What the movie specifications look up, in one place.

Radarr injects services into each specification (IQualityDefinitionService, IIndexerFactory, IIndexerStatusService,
IQueueService, IBlocklistService, IHistoryService, IDelayProfileService, ICustomFormatCalculationService, IConfigService).
Here they are fields and methods of one context object, so tests can set exactly what they need and phase 8 can fill
them from the library. The defaults describe an empty library: no queue, blocklist or history.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mastarr.customformats import calculation
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.core import DEFAULT_DELAY_PROFILE, DecisionConfig, DelayProfile
from mastarr.decisions.movie.models import Movie, MovieFile, MovieHistory, QueueItem, RemoteMovie
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.movie import parser as movie_parser


@dataclass(frozen=True)
class QualitySize:
    """QualityDefinition sizes (MB per minute)."""

    min_size: float | None = None
    max_size: float | None = None
    preferred_size: float | None = None


@dataclass(frozen=True)
class IndexerInfo:
    """The parts of an IndexerDefinition the specifications read."""

    id: int
    name: str = ""
    minimum_seeders: int = 1
    required_flags: tuple[int, ...] = ()
    tags: frozenset[int] = frozenset()


@dataclass
class MovieDecisionContext:
    config: DecisionConfig = field(default_factory=DecisionConfig)
    formats: list[CustomFormat] = field(default_factory=list)
    quality_sizes: dict[int, QualitySize] = field(default_factory=dict)
    indexers: dict[int, IndexerInfo] = field(default_factory=dict)
    blocked_indexers: dict[int, datetime] = field(default_factory=dict)
    queue: Callable[[], list[QueueItem]] = lambda: []
    blocklisted: Callable[[int, ReleaseInfo], bool] = lambda movie_id, release: False
    history_for_movie: Callable[[int], list[MovieHistory]] = lambda movie_id: []
    delay_profile_for_tags: Callable[[set[int]], DelayProfile] = lambda tags: DEFAULT_DELAY_PROFILE

    def quality_size(self, quality: Any) -> QualitySize:
        return self.quality_sizes.get(quality.id, QualitySize())

    def most_recent_for_movie(self, movie_id: int) -> MovieHistory | None:
        history = self.history_for_movie(movie_id)
        return max(history, key=lambda h: h.date) if history else None

    # -- ICustomFormatCalculationService ----------------------------------------------------------------

    def formats_for_remote(self, remote: RemoteMovie, size: int) -> list[CustomFormat]:
        title_year = remote.movie.year if remote.movie is not None else None
        original = remote.movie.metadata.original_language if remote.movie is not None else None
        flags = int(remote.release.movie_flags()) if remote.release is not None else 0
        source = calculation.movie_input(remote.parsed, size, flags, remote.languages, title_year=title_year, original_language=original)
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_file(self, movie_file: MovieFile, movie: Movie) -> list[CustomFormat]:
        """ParseCustomFormat(MovieFile, Movie): the scene name, else the original or relative file name."""
        release_title = ""
        if movie_file.scene_name and movie_file.scene_name.strip():
            release_title = movie_file.scene_name
        elif movie_file.original_file_path and movie_file.original_file_path.strip():
            release_title = os.path.basename(movie_file.original_file_path)
        elif movie_file.relative_path and movie_file.relative_path.strip():
            release_title = os.path.basename(movie_file.relative_path)
        info = movie_parser.ParsedMovieInfo(
            movie_titles=[movie.title],
            simple_release_title=movie_parser.simplify_release_title(release_title),
            year=movie.year,
            quality=movie_file.quality,
            languages=list(movie_file.languages),
            release_group=movie_file.release_group,
            edition=movie_file.edition,
        )
        filename = os.path.basename(movie_file.relative_path) if movie_file.relative_path else None
        source = calculation.movie_input(
            info, movie_file.size, movie_file.indexer_flags, movie_file.languages, filename, movie.year, movie.metadata.original_language
        )
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_local(self, local: Any) -> list[CustomFormat]:
        """ParseCustomFormat(LocalMovie): a file being imported."""
        movie = local.movie
        name = os.path.basename(local.path)
        info = movie_parser.ParsedMovieInfo(
            movie_titles=[movie.title],
            simple_release_title=movie_parser.simplify_release_title(local.scene_name if local.scene_name and local.scene_name.strip() else name),
            release_title=local.scene_name,
            year=movie.year,
            quality=local.quality,
            edition=local.edition,
            languages=list(local.languages),
            release_group=local.release_group,
        )
        source = calculation.movie_input(info, local.size, local.indexer_flags, local.languages, name, movie.year, movie.metadata.original_language)
        return calculation.parse_custom_formats(source, self.formats)

    def formats_for_history(self, history: MovieHistory, movie: Movie) -> list[CustomFormat]:
        """ParseCustomFormat(MovieHistory, Movie)."""
        parsed = movie_parser.parse_movie_title(history.source_title)
        info = movie_parser.ParsedMovieInfo(
            movie_titles=[movie.title],
            simple_release_title=parsed.simple_release_title if parsed and parsed.simple_release_title else movie_parser.simplify_release_title(history.source_title),
            release_title=parsed.release_title if parsed and parsed.release_title else history.source_title,
            year=movie.year,
            edition=parsed.edition if parsed else None,
            quality=history.quality,
            languages=list(history.languages),
            release_group=parsed.release_group if parsed else None,
        )
        size = int(history.data.get("size") or 0) if str(history.data.get("size") or "0").isdigit() else 0
        flags = int(history.data.get("indexer_flags") or 0) if str(history.data.get("indexer_flags") or "0").isdigit() else 0
        source = calculation.movie_input(info, size, flags, history.languages, title_year=movie.year, original_language=movie.metadata.original_language)
        return calculation.parse_custom_formats(source, self.formats)
