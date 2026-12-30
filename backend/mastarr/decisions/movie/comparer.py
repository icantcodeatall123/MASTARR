"""Release ranking.

Ported from Radarr src/NzbDrone.Core/DecisionEngine/{DownloadDecisionComparer,DownloadDecisionPriorizationService}.cs:
quality (index in the profile, then revision unless propers aren't preferred), custom format score, preferred protocol,
indexer priority, indexer flags (when preferred), seeders and peers (log10 buckets), Usenet age, size (closest to the
preferred size for the runtime, else largest, in 200 MB steps).
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable
from typing import Any

from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import DownloadDecision, ProperDownloadTypes, megabytes
from mastarr.decisions.movie.models import RemoteMovie
from mastarr.indexers.release import DownloadProtocol, MovieIndexerFlags

Compare = Callable[[DownloadDecision[RemoteMovie], DownloadDecision[RemoteMovie]], int]


def _cmp(left: Any, right: Any) -> int:
    return (left > right) - (left < right)


def _round_to(value: int, step: int) -> int:
    """NumberExtensions.Round(long, long): to the nearest multiple of `step` (midpoints away from zero)."""
    return int(math.floor(value / step + 0.5)) * step if value >= 0 else -int(math.floor(-value / step + 0.5)) * step


def _net_round(value: float) -> float:
    """Math.Round: banker's rounding."""
    return float(round(value))


class DownloadDecisionComparer:
    def __init__(self, context: MovieDecisionContext) -> None:
        self.context = context
        self.config = context.config

    def compare(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        comparers: list[Compare] = [
            self.compare_quality,
            self.compare_custom_format_score,
            self.compare_protocol,
            self.compare_indexer_priority,
            self.compare_indexer_flags,
            self.compare_peers_if_torrent,
            self.compare_age_if_usenet,
            self.compare_size,
        ]
        return next((result for c in comparers if (result := c(x, y)) != 0), 0)

    def compare_indexer_priority(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        return -_cmp(x.subject.release.indexer_priority, y.subject.release.indexer_priority)

    def compare_quality(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        def index(remote: RemoteMovie) -> Any:
            return remote.movie.quality_profile.get_index(remote.parsed.quality.quality)  # type: ignore[union-attr]

        by_index = index(x.subject).compare_to(index(y.subject))
        if self.config.download_propers_and_repacks == ProperDownloadTypes.DoNotPrefer:
            return by_index
        return by_index or x.subject.parsed.quality.revision.compare_to(y.subject.parsed.quality.revision)

    def compare_custom_format_score(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        return _cmp(x.subject.custom_format_score, y.subject.custom_format_score)

    def compare_indexer_flags(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        if not self.config.prefer_indexer_flags:
            return 0
        return _cmp(score_flags(x.subject.release.movie_flags()), score_flags(y.subject.release.movie_flags()))

    def compare_protocol(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        def preferred(remote: RemoteMovie) -> bool:
            profile = self.context.delay_profile_for_tags(remote.movie.tags)  # type: ignore[union-attr]
            return remote.release.download_protocol == profile.preferred_protocol

        return _cmp(preferred(x.subject), preferred(y.subject))

    def compare_peers_if_torrent(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        # Different protocols should get caught when checking the preferred protocol,
        # since we're dealing with the same movie in our comparisons
        if x.subject.release.download_protocol != DownloadProtocol.TORRENT or y.subject.release.download_protocol != DownloadProtocol.TORRENT:
            return 0

        def bucket(value: int | None) -> float:
            return _net_round(math.log10(value)) if value is not None and value > 0 else 0

        return _cmp(bucket(x.subject.release.seeders), bucket(y.subject.release.seeders)) or _cmp(bucket(x.subject.release.peers), bucket(y.subject.release.peers))

    def compare_age_if_usenet(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        if x.subject.release.download_protocol != "usenet" or y.subject.release.download_protocol != "usenet":
            return 0

        def score(remote: RemoteMovie) -> float:
            age_hours, age = remote.release.age_hours, remote.release.age
            if age_hours < 1:
                return 1000
            if age_hours <= 24:
                return 100
            if age <= 7:
                return 10
            return _net_round(math.log10(age)) * -1

        return _cmp(score(x.subject), score(y.subject))

    def compare_size(self, x: DownloadDecision[RemoteMovie], y: DownloadDecision[RemoteMovie]) -> int:
        def size(remote: RemoteMovie) -> int:
            preferred = self.context.quality_size(remote.parsed.quality.quality).preferred_size
            runtime = remote.movie.metadata.runtime  # type: ignore[union-attr]
            # If no value for preferred it means unlimited so fallback to sort largest is best
            if preferred is not None and runtime > 0:
                preferred_movie_size = runtime * megabytes(preferred)
                # Calculate closest to the preferred size
                return abs(_round_to(remote.release.size - preferred_movie_size, megabytes(200))) * -1
            return _round_to(remote.release.size, megabytes(200))

        return _cmp(size(x.subject), size(y.subject))


def score_flags(flags: MovieIndexerFlags) -> int:
    score = 0
    for value in MovieIndexerFlags:
        if flags & value == value:
            if value in (MovieIndexerFlags.G_DoubleUpload, MovieIndexerFlags.G_Freeleech, MovieIndexerFlags.PTP_Approved, MovieIndexerFlags.PTP_Golden, MovieIndexerFlags.G_Internal):
                score += 2
            elif value == MovieIndexerFlags.G_Halfleech:
                score += 1
    return score


def prioritize(decisions: list[DownloadDecision[RemoteMovie]], context: MovieDecisionContext) -> list[DownloadDecision[RemoteMovie]]:
    """DownloadDecisionPriorizationService.PrioritizeDecisionsForMovies: best first within each movie, unknown last."""
    comparer = DownloadDecisionComparer(context)
    known = [d for d in decisions if d.subject.movie is not None]
    groups: dict[int, list[DownloadDecision[RemoteMovie]]] = {}
    for decision in known:
        groups.setdefault(decision.subject.movie.id, []).append(decision)  # type: ignore[union-attr]
    ordered: list[DownloadDecision[RemoteMovie]] = []
    for group in groups.values():
        # OrderByDescending is stable; so is sorted(..., reverse=True).
        ordered.extend(sorted(group, key=functools.cmp_to_key(comparer.compare), reverse=True))
    return ordered + [d for d in decisions if d.subject.movie is None]
