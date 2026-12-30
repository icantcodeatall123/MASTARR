"""DownloadDecisionMaker for movies.

Ported from Radarr src/NzbDrone.Core/DecisionEngine/DownloadDecisionMaker.cs: parse each release, map it to a movie,
work out its custom formats and score, then run the specifications in priority groups; the first group with a
rejection stops evaluation. A specification that throws becomes a DecisionError rejection.
The mapping (ParsingService.Map) is passed in: phase 8 maps to library movies; interactive search without a movie
uses a stand-in movie built from the chosen profile.
RemoteMovieAggregationService.Augment runs AggregateLanguages (Download/Aggregation/Aggregators/AggregateLanguages.cs).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import DownloadDecision, Rejection, ReleaseDecisionInformation, SearchCriteria
from mastarr.decisions.movie.models import DownloadRejectionReason, Movie, RemoteMovie
from mastarr.decisions.movie.specifications import Specification, default_specifications
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.movie import language_parser, quality_parser
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.languages import IsoLanguages, Language

log = logging.getLogger(__name__)

# ParsingService.Map(parsedMovieInfo, imdbId, tmdbId, searchCriteria) -> the movie, or None when it doesn't match one.
MovieMapper = Callable[[movie_parser.ParsedMovieInfo, ReleaseInfo, SearchCriteria | None], Movie | None]


def _distinct(languages: list[Language]) -> list[Language]:
    return list(dict.fromkeys(languages))


def aggregate_languages(remote: RemoteMovie) -> list[Language]:
    """AggregateLanguages.Aggregate.

    TODO(ref): the indexer's MultiLanguages setting (languages a MULTi release has) isn't ported; indexers have no
    such setting yet.
    """
    parsed = remote.parsed
    release = remote.release
    languages = list(parsed.languages) if parsed is not None else []
    movie = remote.movie
    # ReleaseInfo.Languages: Torznab language names mapped with IsoLanguages.FindByName
    release_languages = [iso.language for name in (release.languages if release is not None else []) if (iso := IsoLanguages.find_by_name(name)) is not None]
    if movie is None or parsed is None:
        log.debug("Unable to aggregate languages, using parsed values: %s", ", ".join(map(str, languages)))
        return release_languages or languages

    release_tokens = parsed.simple_release_title or parsed.release_title or ""
    normalized_release_tokens = movie_parser.normalize_movie_title(release_tokens)
    languages_to_remove: list[Language] = []
    if release_languages:
        log.debug("Languages provided by indexer, using release values: %s", ", ".join(map(str, release_languages)))
        # Use languages from release (given by indexer or user) if available
        languages = release_languages
    else:
        movie_title_language = language_parser.parse_languages(movie.title)
        if Language.Unknown not in movie_title_language:
            normalized_title = movie_parser.normalize_movie_title(movie.title)
            index = normalized_release_tokens.casefold().find(normalized_title.casefold())
            if index >= 0:
                release_tokens = release_tokens[:index] + release_tokens[index + len(normalized_title) :]
                languages_to_remove.extend(movie_title_language)
        # Remove any languages still in the title that would normally be removed
        still_there = language_parser.parse_languages(release_tokens)
        languages_to_remove = [lang for lang in _distinct(languages_to_remove) if lang not in still_there]
        # Remove all languages that aren't part of the updated releaseTokens
        languages = [lang for lang in _distinct(languages) if lang not in languages_to_remove]

    original = movie.metadata.original_language if movie.metadata is not None else None
    if original is None:
        # Mastarr: a stand-in title without metadata has no original language to fall back to.
        return languages
    # Use movie language as fallback if we couldn't parse a language
    if not languages or (len(languages) == 1 and languages[0] == Language.Unknown):
        languages = [original]
        log.debug("Language couldn't be parsed from release, fallback to movie original language: %s", original.name)
    if Language.Original in languages:
        languages.remove(Language.Original)
        languages.append(original if original not in languages else Language.Unknown)
    log.debug("Selected languages: %s", ", ".join(map(str, languages)))
    return languages


def release_source(pushed: bool, criteria: SearchCriteria | None) -> str:
    if criteria is None:
        return "releasePush" if pushed else "rss"
    if criteria.interactive_search:
        return "interactiveSearch"
    return "userInvokedSearch" if criteria.user_invoked_search else "search"


class DownloadDecisionMaker:
    def __init__(self, context: MovieDecisionContext, mapper: MovieMapper, specifications: list[Specification] | None = None) -> None:
        self.context = context
        self.mapper = mapper
        self.specifications = specifications if specifications is not None else default_specifications(context)

    def get_rss_decision(self, reports: list[ReleaseInfo], pushed: bool = False) -> list[DownloadDecision[RemoteMovie]]:
        return list(self._decisions(reports, pushed))

    def get_search_decision(self, reports: list[ReleaseInfo], criteria: SearchCriteria) -> list[DownloadDecision[RemoteMovie]]:
        return list(self._decisions(reports, False, criteria))

    def _decisions(self, reports: list[ReleaseInfo], pushed: bool, criteria: SearchCriteria | None = None):  # type: ignore[no-untyped-def]
        for report in reports:
            decision: DownloadDecision[RemoteMovie] | None = None
            try:
                parsed = movie_parser.parse_movie_title(report.title)
                if parsed is not None and parsed.primary_movie_title and parsed.primary_movie_title.strip():
                    movie = self.mapper(parsed, report, criteria)
                    remote = RemoteMovie(release=report, parsed=parsed, movie=movie, languages=list(parsed.languages), release_source=release_source(pushed, criteria))
                    remote.languages = aggregate_languages(remote)
                    if movie is None:
                        message = (
                            "Unknown Movie. Unable to match to existing movie in Library using release title."
                            if pushed
                            else "Unknown Movie. Unable to match to correct movie using release title."
                        )
                        decision = DownloadDecision(remote, [Rejection(DownloadRejectionReason.UnknownMovie, message)])
                    else:
                        remote.custom_formats = self.context.formats_for_remote(remote, report.size)
                        remote.custom_format_score = movie.quality_profile.calculate_custom_format_score(remote.custom_formats) if movie.quality_profile else 0
                        remote.download_allowed = True
                        decision = self.decision_for_report(remote, ReleaseDecisionInformation(pushed, criteria))
                if criteria is not None:
                    if parsed is None:
                        parsed = movie_parser.ParsedMovieInfo(languages=language_parser.parse_languages(report.title), quality=quality_parser.parse_quality(report.title))
                    if not parsed.primary_movie_title or not parsed.primary_movie_title.strip():
                        remote = RemoteMovie(release=report, parsed=parsed, languages=list(parsed.languages), release_source=release_source(pushed, criteria))
                        decision = DownloadDecision(remote, [Rejection(DownloadRejectionReason.UnableToParse, "Unable to parse release")])
            except Exception:  # noqa: BLE001 - one bad release must not stop the others
                log.exception("Couldn't process release.")
                remote = RemoteMovie(release=report, release_source=release_source(pushed, criteria))
                decision = DownloadDecision(remote, [Rejection(DownloadRejectionReason.Error, "Unexpected error processing release")])
            if decision is not None:
                if decision.rejections:
                    log.debug("Release '%s' from '%s' rejected for the following reasons: %s", report.title, report.indexer, ", ".join(str(r) for r in decision.rejections))
                else:
                    log.debug("Release '%s' from '%s' accepted", report.title, report.indexer)
                yield decision

    def decision_for_report(self, remote: RemoteMovie, information: ReleaseDecisionInformation) -> DownloadDecision[RemoteMovie]:
        reasons: list[Rejection[DownloadRejectionReason]] = []
        for priority in sorted({s.priority for s in self.specifications}):
            reasons = [r for s in self.specifications if s.priority == priority if (r := self._evaluate(s, remote, information)) is not None]
            if reasons:
                break
        return DownloadDecision(remote, reasons)

    def _evaluate(self, spec: Specification, remote: RemoteMovie, information: ReleaseDecisionInformation) -> Rejection[DownloadRejectionReason] | None:
        try:
            result = spec.is_satisfied_by(remote, information)
            if not result.accepted:
                return Rejection(result.reason, result.message or "", spec.type)
        except NotImplementedError:
            log.debug("Spec %s does not care about movies.", type(spec).__name__)
        except Exception as e:  # noqa: BLE001
            log.exception("Couldn't evaluate decision on %s, with spec: %s", remote.release.title, type(spec).__name__)
            return Rejection(DownloadRejectionReason.DecisionError, f"{type(spec).__name__}: {e}")
        return None
