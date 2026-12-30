"""Release ranking for episodes.

Ported from Sonarr src/NzbDrone.Core/DecisionEngine/{DownloadDecisionComparer,DownloadDecisionPriorizationService}.cs:
Radarr's order without indexer flags, plus season packs first, then fewer episodes, then the lowest episode number; size
is judged against the runtime of every episode in the release.
"""

from __future__ import annotations

import functools
from typing import Any

from mastarr.decisions.core import DownloadDecision, megabytes
from mastarr.decisions.movie.comparer import DownloadDecisionComparer, _cmp, _round_to
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import RemoteEpisode


def runtime(remote: RemoteEpisode) -> int:
    """GetRuntime."""
    series_runtime = remote.series.runtime if remote.series is not None else 0
    if not remote.episodes:
        return series_runtime
    return sum(e.runtime if e.runtime > 0 else series_runtime for e in remote.episodes)


class EpisodeDecisionComparer(DownloadDecisionComparer):
    def compare(self, x: DownloadDecision[Any], y: DownloadDecision[Any]) -> int:
        comparers = [
            self.compare_quality,
            self.compare_custom_format_score,
            self.compare_protocol,
            self.compare_episode_count,
            self.compare_episode_number,
            self.compare_indexer_priority,
            self.compare_peers_if_torrent,
            self.compare_age_if_usenet,
            self.compare_size,
        ]
        return next((result for c in comparers if (result := c(x, y)) != 0), 0)

    def compare_episode_count(self, x: DownloadDecision[Any], y: DownloadDecision[Any]) -> int:
        season_pack = _cmp(x.subject.parsed.full_season, y.subject.parsed.full_season)
        if season_pack != 0:
            return season_pack
        if x.subject.series.series_type == "anime" and y.subject.series.series_type == "anime":
            return _cmp(len(x.subject.episodes), len(y.subject.episodes))
        return -_cmp(len(x.subject.episodes), len(y.subject.episodes))

    def compare_episode_number(self, x: DownloadDecision[Any], y: DownloadDecision[Any]) -> int:
        def lowest(remote: RemoteEpisode) -> int:
            return min((e.episode_number for e in remote.episodes), default=0)

        return -_cmp(lowest(x.subject), lowest(y.subject))

    def compare_size(self, x: DownloadDecision[Any], y: DownloadDecision[Any]) -> int:
        def size(remote: RemoteEpisode) -> int:
            preferred = self.context.quality_size(remote.parsed.quality.quality).preferred_size
            minutes = runtime(remote)
            # If no value for preferred it means unlimited so fallback to sort largest is best
            if preferred is not None and minutes > 0:
                return abs(_round_to(remote.release.size - int(minutes * megabytes(preferred)), megabytes(200))) * -1
            return _round_to(remote.release.size, megabytes(200))

        return _cmp(size(x.subject), size(y.subject))


def prioritize(decisions: list[DownloadDecision[RemoteEpisode]], context: SeriesDecisionContext) -> list[DownloadDecision[RemoteEpisode]]:
    """PrioritizeDecisions: best first within each series, releases without a series last."""
    comparer = EpisodeDecisionComparer(context)
    groups: dict[int, list[DownloadDecision[RemoteEpisode]]] = {}
    for decision in decisions:
        if decision.subject.series is not None:
            groups.setdefault(decision.subject.series.id, []).append(decision)
    ordered = [d for group in groups.values() for d in sorted(group, key=functools.cmp_to_key(comparer.compare), reverse=True)]
    return ordered + [d for d in decisions if d.subject.series is None]
