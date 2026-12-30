"""DownloadDecisionMaker for episodes.

Ported from Sonarr src/NzbDrone.Core/DecisionEngine/DownloadDecisionMaker.cs: parse each release (special episodes
by title, then season titles), map it to a series and episodes, work out custom formats and score, then run the
specifications in priority groups. The mapping (ParsingService.Map) is passed in.
TODO(ref): scene mappings (MatchesAnotherSeries) aren't available; TMDB alternative titles stand in.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator

from mastarr.decisions.core import DownloadDecision, Rejection, ReleaseDecisionInformation, SearchCriteria
from mastarr.decisions.movie.maker import DownloadDecisionMaker, release_source
from mastarr.decisions.movie.models import DownloadRejectionReason
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import RemoteEpisode
from mastarr.decisions.tv.specifications import default_specifications
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.tv import language_parser, quality_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.languages import IsoLanguages, Language

log = logging.getLogger(__name__)

# ParsingService.Map(parsed, release, criteria) -> RemoteEpisode with series and episodes (series None when unknown);
# special(parsed, release, criteria) -> ParsingService.ParseSpecialEpisodeTitle, or None.
EpisodeMapper = Callable[[tv_parser.ParsedEpisodeInfo, ReleaseInfo, SearchCriteria | None], RemoteEpisode]
SpecialParser = Callable[[tv_parser.ParsedEpisodeInfo | None, ReleaseInfo, SearchCriteria | None], tv_parser.ParsedEpisodeInfo | None]


def aggregate_languages(remote: RemoteEpisode) -> list[Language]:
    """Sonarr Download/Aggregation/Aggregators/AggregateLanguages.cs (same rules as Radarr's).
    TODO(ref): the indexer's MULTi languages setting isn't offered."""
    parsed, series = remote.parsed, remote.series
    languages = list(parsed.languages)
    release_languages = [iso.language for name in (remote.release.languages if remote.release is not None else []) if (iso := IsoLanguages.find_by_name(name))]
    if series is None:
        return release_languages or languages
    if release_languages:
        languages = release_languages
    else:
        # Remove languages that are only in the series title ("The French Chef")
        title_languages = language_parser.parse_languages(series.title)
        tokens = parsed.release_title or ""
        if Language.Unknown not in title_languages:
            normalized = tv_parser.normalize_episode_title(series.title)
            index = tokens.casefold().find(normalized.casefold())
            if index >= 0:
                tokens = tokens[:index] + tokens[index + len(normalized) :]
                still_there = language_parser.parse_languages(tokens)
                languages = [lang for lang in dict.fromkeys(languages) if lang not in title_languages or lang in still_there]
    original = series.original_language
    if original is None:
        return languages
    if not languages or (len(languages) == 1 and languages[0] == Language.Unknown):
        languages = [original]
    if Language.Original in languages:
        languages.remove(Language.Original)
        languages.append(original if original not in languages else Language.Unknown)
    return languages


class EpisodeDecisionMaker(DownloadDecisionMaker):
    def __init__(self, context: SeriesDecisionContext, mapper: EpisodeMapper, special: SpecialParser | None = None) -> None:
        super().__init__(context, mapper, default_specifications(context))  # type: ignore[arg-type]
        self.special = special

    def _decisions(self, reports: list[ReleaseInfo], pushed: bool, criteria: SearchCriteria | None = None) -> Iterator[DownloadDecision[RemoteEpisode]]:  # type: ignore[override]
        for report in reports:
            decision: DownloadDecision[RemoteEpisode] | None = None
            source = release_source(pushed, criteria)
            try:
                parsed = tv_parser.parse_title(report.title)
                if (parsed is None or parsed.is_possible_special_episode) and self.special is not None:
                    parsed = self.special(parsed, report, criteria) or parsed
                if parsed is None:
                    # Attempt to parse as a release that includes the season title without a season number
                    parsed = tv_parser.parse_season_title(report.title)
                if parsed is not None and parsed.series_title and parsed.series_title.strip():
                    remote = self.mapper(parsed, report, criteria)  # type: ignore[assignment]
                    remote.release, remote.release_source = report, source
                    if remote.series is None:
                        decision = DownloadDecision(remote, [Rejection(DownloadRejectionReason.UnknownSeries, "Unknown Series")])
                    elif not remote.episodes:
                        decision = DownloadDecision(
                            remote, [Rejection(DownloadRejectionReason.UnknownEpisode, "Unable to identify correct episode(s) using release name and scene mappings")]
                        )
                    else:
                        remote.languages = aggregate_languages(remote)
                        remote.custom_formats = self.context.formats_for_remote(remote, report.size)  # type: ignore[arg-type]
                        remote.custom_format_score = remote.series.quality_profile.calculate_custom_format_score(remote.custom_formats)
                        remote.download_allowed = True
                        decision = self.decision_for_report(remote, ReleaseDecisionInformation(pushed, criteria))  # type: ignore[arg-type]
                if criteria is not None:
                    if parsed is None:
                        parsed = tv_parser.ParsedEpisodeInfo(languages=language_parser.parse_languages(report.title), quality=quality_parser.parse_quality(report.title))
                    if not parsed.series_title or not parsed.series_title.strip():
                        remote = RemoteEpisode(release=report, parsed=parsed, languages=list(parsed.languages), release_source=source)
                        decision = DownloadDecision(remote, [Rejection(DownloadRejectionReason.UnableToParse, "Unable to parse release")])
            except Exception:  # noqa: BLE001 - one bad release must not stop the others
                log.exception("Couldn't process release.")
                decision = DownloadDecision(RemoteEpisode(release=report, release_source=source), [Rejection(DownloadRejectionReason.Error, "Unexpected error processing release")])
            if decision is not None:
                yield decision
