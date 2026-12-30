"""Sonarr's ParsingService: map a parsed release or file to a library series and its episodes.

Ported from Sonarr src/NzbDrone.Core/Parser/ParsingService.cs (GetSeries, Map, FindSeries, GetEpisodes, GetDailyEpisode,
GetStandardEpisodes, ParseSpecialEpisodeTitle). TODO(ref): scene mappings and scene numbering (TheXEM) and anime
absolute numbering are deferred; TMDB alternative titles stand in for scene mapping aliases.
"""

from __future__ import annotations

import logging
from enum import Enum

from mastarr.decisions.core import SearchCriteria, TvSearchCriteria
from mastarr.decisions.tv.models import Episode, RemoteEpisode, Series
from mastarr.parser.tv import language_parser, quality_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.release_group_parser import parse_release_group
from mastarr.tv.library import SeriesLibrary

log = logging.getLogger(__name__)


class SeriesMatchType(Enum):
    Unknown = 0
    Title = 1
    Alias = 2
    Id = 3


class ParsingService:
    def __init__(self, library: SeriesLibrary) -> None:
        self.library = library

    def get_series(self, title: str) -> Series | None:
        """GetSeries(string title): by the parsed series title, its other titles, then title and year."""
        parsed = tv_parser.parse_title(title)
        if parsed is None or not parsed.series_title:
            return self.library.find_by_title(title)
        series = self.library.find_by_title(parsed.series_title)
        if series is None and parsed.series_title_info is not None:
            for alt in parsed.series_title_info.all_titles or []:
                series = self.library.find_by_title(alt)
                if series is not None:
                    break
            if series is None and parsed.series_title_info.year > 0 and parsed.series_title_info.title_without_year:
                series = self.library.find_by_title(parsed.series_title_info.title_without_year, parsed.series_title_info.year)
        return series

    def _find_series(self, parsed: tv_parser.ParsedEpisodeInfo, tvdb_id: int, imdb_id: str | None, criteria: SearchCriteria | None) -> tuple[Series | None, SeriesMatchType]:
        clean = tv_parser.clean_series_title(parsed.series_title) or ""
        if isinstance(criteria, TvSearchCriteria) and criteria.series is not None:
            target = criteria.series
            if target.clean_original_title and target.clean_original_title == clean:
                return target, SeriesMatchType.Title
            if target.clean_title == clean or clean in target.alternative_titles:
                return target, SeriesMatchType.Title
            if tvdb_id > 0 and tvdb_id == target.tvdb_id:
                return target, SeriesMatchType.Id
            if imdb_id and imdb_id == target.imdb_id and tvdb_id <= 0:
                return target, SeriesMatchType.Id
        series = self.library.find_by_title(parsed.series_title or "")
        match = SeriesMatchType.Title
        info = parsed.series_title_info
        if series is None and info is not None and info.all_titles:
            series = next((s for t in info.all_titles if (s := self.library.find_by_title(t)) is not None), None)
        if series is None and info is not None and info.year > 0 and info.title_without_year:
            series = self.library.find_by_title(info.title_without_year, info.year)
        if series is None and tvdb_id > 0:
            series, match = self.library.find_by_tvdb_id(tvdb_id), SeriesMatchType.Id
        if series is None and imdb_id and tvdb_id <= 0:
            series, match = self.library.find_by_imdb_id(imdb_id), SeriesMatchType.Id
        return (series, match) if series is not None else (None, SeriesMatchType.Unknown)

    def map(self, parsed: tv_parser.ParsedEpisodeInfo, tvdb_id: int = 0, imdb_id: str | None = None, criteria: SearchCriteria | None = None, series: Series | None = None) -> RemoteEpisode:
        remote = RemoteEpisode(parsed=parsed, mapped_season_number=parsed.season_number)
        if series is None:
            series, _ = self._find_series(parsed, tvdb_id, imdb_id, criteria)
        if series is None:
            return remote
        remote.series = series
        remote.episodes = self.get_episodes(parsed, series, criteria)
        return remote

    def get_episodes(self, parsed: tv_parser.ParsedEpisodeInfo, series: Series, criteria: SearchCriteria | None = None) -> list[Episode]:
        if parsed.full_season:
            if parsed.is_multi_season:
                return [e for n in parsed.season_numbers for e in self.library.episodes(series, n)]
            return self.library.episodes(series, parsed.season_number)
        if parsed.is_daily:
            episode = self._daily(series, parsed.air_date or "", parsed.daily_part, criteria)
            return [episode] if episode is not None else []
        if parsed.is_absolute_numbering:
            return []  # TODO(ref): anime absolute numbering is deferred
        if parsed.is_possible_scene_season_special:
            special = self.parse_special_episode_title(parsed, parsed.release_title or "", series)
            if special is not None:
                return self._standard(series, special, special.season_number, None)
        if parsed.special and parsed.season_number != 0:
            return []
        return self._standard(series, parsed, parsed.season_number, criteria)

    def _daily(self, series: Series, air_date: str, part: int | None, criteria: SearchCriteria | None) -> Episode | None:
        if isinstance(criteria, TvSearchCriteria):
            found = [e for e in criteria.episodes if e.air_date and e.air_date.isoformat() == air_date]
            if len(found) == 1:
                return found[0]
        return self.library.find_daily_episode(series, air_date, part) if air_date else None

    def _standard(self, series: Series, parsed: tv_parser.ParsedEpisodeInfo, season_number: int, criteria: SearchCriteria | None) -> list[Episode]:
        result: list[Episode] = []
        for number in parsed.episode_numbers:
            episode = None
            if isinstance(criteria, TvSearchCriteria):
                episode = next((e for e in criteria.episodes if e.season_number == season_number and e.episode_number == number), None)
            if episode is None:
                episode = self.library.find_episode(series, season_number, number)
            if episode is not None:
                result.append(episode)
            else:
                log.debug("Unable to find %s S%02dE%02d", series.title, season_number, number)
        return result

    def parse_special_episode_title(self, parsed: tv_parser.ParsedEpisodeInfo | None, release_title: str, series: Series | None = None, tvdb_id: int = 0, imdb_id: str | None = None) -> tv_parser.ParsedEpisodeInfo | None:
        """ParseSpecialEpisodeTitle: find the special (season 0) whose title is in the release title."""
        if series is None:
            series = self.get_series(release_title) or self.library.find_by_title_inexact(release_title)
            if series is None and tvdb_id > 0:
                series = self.library.find_by_tvdb_id(tvdb_id)
            if series is None and imdb_id:
                series = self.library.find_by_imdb_id(imdb_id)
            if series is None:
                return None
        episode = self.library.find_episode_by_title(series, 0, release_title)
        if episode is None:
            return None
        return tv_parser.ParsedEpisodeInfo(
            release_title=release_title,
            series_title=series.title,
            series_title_info=tv_parser.SeriesTitleInfo(title=series.title),
            season_numbers=[episode.season_number],
            episode_numbers=[episode.episode_number],
            full_season=False,
            quality=quality_parser.parse_quality(release_title),
            release_group=parse_release_group(release_title),
            languages=language_parser.parse_languages(release_title),
            special=True,
        )
