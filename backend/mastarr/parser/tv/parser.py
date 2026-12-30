"""TV (episode) release title parser.

Ported from Sonarr: src/NzbDrone.Core/Parser/Parser.cs, Parser/Model/{ParsedEpisodeInfo,
SeriesTitleInfo,ReleaseType}.cs, Parser/SceneChecker.cs and Parser/ValidateParsedEpisodeInfo.cs.
The ReportTitleRegex list and its order are copied verbatim: the first pattern that matches wins.
"""

from __future__ import annotations

import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from enum import IntEnum

import regex

from mastarr.parser.common import (
    IGNORE_CASE,
    RegexReplace,
    group_captures,
    group_success,
    group_value,
    is_letter_or_digit,
    is_null_or_whitespace,
    net_regex,
    parse_int,
    path_get_extension,
    path_get_file_name_without_extension,
    remove_diacritics,
    try_parse_int,
    try_parse_long,
)
from mastarr.parser.tv import language_parser, quality_parser
from mastarr.parser.tv.languages import Language
from mastarr.parser.tv.qualities import Quality, QualityModel, remove_file_extension
from mastarr.parser.tv.release_group_parser import (
    CLEAN_TORRENT_SUFFIX_REGEX,
    PATH_PRE_SUBSTITUTION_REGEX,
    PRE_SUBSTITUTION_REGEX,
    WEBSITE_POSTFIX_REGEX,
    WEBSITE_PREFIX_REGEX,
    parse_release_group,
)

log = logging.getLogger(__name__)

AIR_DATE_FORMAT = "%Y-%m-%d"  # Episode.AIR_DATE_FORMAT "yyyy-MM-dd"


class InvalidDateError(Exception):
    """Parser/InvalidDateException.cs"""


class ReleaseType(IntEnum):
    Unknown = 0
    SingleEpisode = 1
    MultiEpisode = 2
    SeasonPack = 3


@dataclass
class SeriesTitleInfo:
    title: str | None = None
    title_without_year: str | None = None
    year: int = 0
    all_titles: list[str] | None = None


@dataclass
class ParsedEpisodeInfo:
    release_title: str | None = None
    series_title: str | None = None
    series_title_info: SeriesTitleInfo | None = None
    quality: QualityModel | None = None
    season_numbers: list[int] = field(default_factory=list)
    episode_numbers: list[int] = field(default_factory=list)
    absolute_episode_numbers: list[int] = field(default_factory=list)
    special_absolute_episode_numbers: list[Decimal] = field(default_factory=list)
    air_date: str | None = None
    languages: list[Language] = field(default_factory=list)
    full_season: bool = False
    is_partial_season: bool = False
    is_season_extra: bool = False
    is_season_title: bool = False
    is_split_episode: bool = False
    is_mini_series: bool = False
    special: bool = False
    release_group: str | None = None
    release_hash: str | None = None
    season_part: int = 0
    release_tokens: str | None = None
    daily_part: int | None = None

    @property
    def season_number(self) -> int:
        return self.season_numbers[0] if self.season_numbers else 0

    @property
    def is_multi_season(self) -> bool:
        return len(self.season_numbers) > 1

    @property
    def is_daily(self) -> bool:
        return not is_null_or_whitespace(self.air_date)

    @property
    def is_absolute_numbering(self) -> bool:
        return bool(self.absolute_episode_numbers)

    @property
    def is_possible_special_episode(self) -> bool:
        first_season = self.season_numbers[0] if self.season_numbers else -1
        return (
            (
                is_null_or_whitespace(self.air_date)
                and is_null_or_whitespace(self.series_title)
                and (len(self.episode_numbers) == 0 or first_season == 0)
            )
            or (not is_null_or_whitespace(self.series_title) and self.special)
        ) or (len(self.episode_numbers) == 1 and self.episode_numbers[0] == 0)

    @property
    def is_possible_scene_season_special(self) -> bool:
        first_season = self.season_numbers[0] if self.season_numbers else 0
        return first_season != 0 and len(self.episode_numbers) == 1 and self.episode_numbers[0] == 0

    @property
    def release_type(self) -> ReleaseType:
        if len(self.episode_numbers) > 1 or len(self.absolute_episode_numbers) > 1:
            return ReleaseType.MultiEpisode
        if len(self.episode_numbers) == 1 or len(self.absolute_episode_numbers) == 1:
            return ReleaseType.SingleEpisode
        if self.full_season:
            return ReleaseType.SeasonPack
        return ReleaseType.Unknown

    def __str__(self) -> str:
        episode_string = "[Unknown Episode]"
        if self.is_daily and not self.episode_numbers:
            episode_string = f"{self.air_date}"
        elif self.full_season:
            if self.is_multi_season:
                episode_string = f"Season {self.season_numbers[0]:02d}-{self.season_numbers[-1]:02d}"
            else:
                episode_string = f"Season {self.season_numbers[0]:02d}" if self.season_numbers else "[Unknown Season]"
        elif self.episode_numbers:
            episode_string = f"S{self.season_number:02d}E" + "-".join(f"{e:02d}" for e in self.episode_numbers)
        elif self.absolute_episode_numbers:
            episode_string = "-".join(f"{e:03d}" for e in self.absolute_episode_numbers)
        elif self.special:
            if self.season_number != 0:
                episode_string = f"[Unknown Season {self.season_numbers[0]:02d} Special]"
            else:
                episode_string = "[Unknown Special]"
        return f"{self.series_title} - {episode_string} {self.quality}"


_IC = IGNORE_CASE

REPORT_TITLE_REGEX: list[regex.Pattern[str]] = [
    # Daily episode with year in series title and air time after date (Plex DVR format)
    net_regex(r"^^(?<title>.+?\((?<titleyear>\d{4})\))[-_. ]+(?<airyear>19[4-9]\d|20\d\d)(?<sep>[-_]?)(?<airmonth>0\d|1[0-2])\k<sep>(?<airday>[0-2]\d|3[01])[-_. ]\d{2}[-_. ]\d{2}[-_. ]\d{2}", _IC),
    # Daily episodes without title (2018-10-12, 20181012) (Strict pattern to avoid false matches)
    net_regex(r"^(?<airyear>19[6-9]\d|20\d\d)(?<sep>[-_]?)(?<airmonth>0\d|1[0-2])\k<sep>(?<airday>[0-2]\d|3[01])(?!\d)", _IC),
    # Multi-Part episodes without a title (S01E05.S01E06)
    net_regex(r"^(?:\W*S(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:e{1,2}(?<episode>\d{1,3}(?!\d+)))+){2,}", _IC),
    # Multi-Part episodes without a title (1x05.1x06)
    net_regex(r"^(?:\W*(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:x{1,2}(?<episode>\d{1,3}(?!\d+)))+){2,}", _IC),
    # Episodes without a title, Multi (S01E04E05, 1x04x05, etc)
    net_regex(r"^(?:S?(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:[-_]|[ex]){1,2}(?<episode>\d{2,3}(?!\d+))){2,})", _IC),
    # Split episodes (S01E05a, S01E05b, etc)
    net_regex(r"^(?<title>.+?)(?:S?(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:[-_ ]?[ex])(?<episode>\d{2,3}(?!\d+))(?<splitepisode>[a-d])(?:[ _.])))", _IC),
    # Episodes without a title, Single (S01E05, 1x05)
    net_regex(r"^(?:S?(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:[-_ ]?[ex])(?<episode>\d{2,3}(?!\d+))))", _IC),
    # Anime - [SubGroup] Title Absolute (Season+Episode)
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+))(?:[-_. ])+\((?:S(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+))))(?:v\d+)?(?:\)(?!\d+)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - [SubGroup] Title Absolute - Season+Episode
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+))(?:[-_. ](?<![()\[!]))+(?:S(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+))))(?:v\d+)?(?:[_. ](?!\d+)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])$", _IC),
    # Anime - [SubGroup] Title Season+Episode
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)(?:[-_\W](?<![()\[!]))+(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+)))+)(?:v\d+)?(?:[_. ](?!\d+)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - [SubGroup] Title Episode Absolute Episode Number ([SubGroup] Series Title Episode 01)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>.+?)[-_. ]+?(?:Episode)(?:[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+)))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - [SubGroup] Title Absolute Episode Number + Season+Episode
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+(?<absoluteepisode>\d{2,3}(\.\d{1,2})?))+(?:_|-|\s|\.)+(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+)))+).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.)", _IC),
    # Anime - [SubGroup] Title Multi-episode + optional Absolute Episode Number
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)(?:[-_\W](?<![()\[!]))+(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+))){2,})(?:(?:_|-|\s|\.)+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+|\-[a-z])))*.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - [SubGroup] Title Single episode + Absolute Episode Number
    net_regex(r"^(?:\[(?<subgroup>.+?)\](?:_|-|\s|\.)?)(?<title>.+?)(?:[-_\W](?<![()\[!]))+(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]|\W[ex]){1,2}(?<episode>\d{2}(?!\d+))))(?:(?:_|-|\s|\.)+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+|\-[a-z])))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - [SubGroup] Title with trailing number Absolute Episode Number - Batch separated with tilde
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?[^-]+?)(?:(?<![-_. ]|\b[0]\d+) - )[-_. ]?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+))\s?~\s?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+))(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title with season number in brackets Absolute Episode Number
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>[^-]+?)[_. ]+?\(Season[_. ](?<season>\d+)\)[-_. ]+?(?:[-_. ]?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+)))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title with trailing 3-digit number and sub title - Absolute Episode Number
    net_regex(r"^\[(?<subgroup>[^\]]+?)\][-_. ]?(?<title>[^]]+?)(?:[-_. ]{3}?(?<absoluteepisode>\d{2}(\.\d{1,2})?(?!-?\d+|-[a-z]+)))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Multi-season pack
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)[-_. ]+S(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:(?:-S?|[-_. ]{1,3}S)(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))){1,}", _IC),
    # Anime - [SubGroup] Partial season pack
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)(?:\W+S(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))\W+(?:(?:(?:Part|Vol)\W?|(?<!\d+\W+)e|p)(?<seasonpart>\d{1,2}(?!\d+)))+)", _IC),
    # Anime - [SubGroup] Title with trailing number Absolute Episode Number
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>[^-]+?)(?:(?<![-_. ]|\b[0]\d+) - )(?:[-_. ]?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+)))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title with trailing number S## (Full season)
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)[-_. ]+(?:S(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?![ex]?\d+))).+?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title with trailing number Absolute Episode Number
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>[^-]+?)(?:(?<![-_. ]|\b[0]\d+)[_ ]+)(?:[-_. ]?(?<absoluteepisode>\d{3}(\.\d{1,2})?(?!\d+|-[a-z]+)))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title - Absolute Episode Number
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)(?:(?<!\b[0]\d+))(?:[. ]-[. ](?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+|[-])))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title Absolute Episode Number - Absolute Episode Number (batches without full separator between title and absolute episode numbers)
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)(?:(?<!\b[0]\d+))(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+|[-]))[. ]-[. ](?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+|[-]))(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Anime - [SubGroup] Title (Season only)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ])?(?<title>.+?)[-_. ]+?[\[(](?:S|Season|Saison|Series|Stagione|Sezon)[-_. ]?(?<season>\d{1,2}(?![-_. ]?\d+))(?:[-_. )\]]|$)+(?<extras>EXTRAS|SUBPACK)?(?!\\)", _IC),
    # Anime - [SubGroup] Title Absolute Episode Number
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)[-_. ]+\(?(?:[-_. ]?#?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+|-[a-z]+)))+\)?(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Multi-episode Repeated (S01E05 - S01E06)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:e|[-_. ]e){1,2}(?<episode>\d{1,3}(?!\d+)))+){2,}", _IC),
    # Multi-episode Repeated (1x05 - 1x06)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:x{1,2}(?<episode>\d{1,3}(?!\d+)))+){2,}", _IC),
    # Single episodes with a title (S01E05, 1x05, etc) followed by ".5 [SP]"
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+|(?:[ex]|\W[ex]|_|-){1,2}\d+))(?<special>\.5[ .]\[SP\]))", _IC),
    # Single episodes with a title (S01E05, 1x05, etc) and trailing info in slashes
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+|(?:[ex]|\W[ex]|_|-){1,2}\d+))).+?(?:\[.+?\])(?!\\)", _IC),
    # Anime - Title Season EpisodeNumber + Absolute Episode Number [SubGroup]
    net_regex(r"^(?<title>.+?)(?:[-_\W](?<![()\[!]))+(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:[ex]|\W[ex]|-){1,2}(?<episode>(?<!\d+)\d{2}(?!\d+)))+)[-_. (]+?(?:[-_. ]?(?<absoluteepisode>(?<!\d+)\d{3}(\.\d{1,2})?(?!\d+|[pi])))+.+?\[(?<subgroup>.+?)\](?:$|\.mkv)", _IC),
    # Multi-Episode with a title (S01E05E06, S01E05-06, S01E05 E06, etc) and trailing info in slashes
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+)))+).+?(?:\[.+?\])(?!\\)", _IC),
    # Anime - Title Absolute Episode Number [SubGroup] [Hash]? (Series Title Episode 99-100 [RlsGroup] [ABCD1234])
    net_regex(r"^(?<title>.+?)[-_. ]Episode(?:[-_. ]+(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+)))+(?:.+?)\[(?<subgroup>.+?)\].*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title Absolute Episode Number [SubGroup] [Hash]
    net_regex(r"^(?<title>.+?)(?:(?:_|-|\s|\.)+(?<absoluteepisode>\d{3}(\.\d{1,2})(?!\d+)))+(?:.+?)\[(?<subgroup>.+?)\].*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title Absolute Episode Number (Year) [SubGroup]
    net_regex(r"^(?<title>.+?)[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2}(?!\d+))[-_. ](\(\d{4}\))[-_. ]\[(?<subgroup>.+?)\]", _IC),
    # Anime - Title with trailing number, Absolute Episode Number and hash
    net_regex(r"^(?<title>[^-]+?)(?:(?<![-_. ]|\b[0]\d+) - )(?:[-_. ]?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+)))+(?:[-_. ]+(?<special>special|ova|ovd))?.*?(?<hash>[(\[][0-9A-F]{8}[)\]])(?:$|\.mkv)", _IC),
    # Anime - Title Absolute Episode Number [Hash]
    net_regex(r"^(?<title>.+?)(?:(?:_|-|\s|\.)+(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+)))+(?:[-_. ]+(?<special>special|ova|ovd))?[-_. ]+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])$", _IC),
    # Episodes with airdate AND season/episode number, capture season/episode only
    net_regex(r"^(?<title>.+?)?\W*(?<airdate>\d{4}\W+[0-1][0-9]\W+[0-3][0-9])(?!\W+[0-3][0-9])[-_. ](?:s?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+)))(?:[ex](?<episode>(?<!\d+)(?:\d{1,3})(?!\d+)))", _IC),
    # Episodes with airdate AND season/episode number
    net_regex(r"^(?<title>.+?)?\W*(?<airyear>\d{4})\W+(?<airmonth>[0-1][0-9])\W+(?<airday>[0-3][0-9])(?!\W+[0-3][0-9]).+?(?:s?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+)))(?:[ex](?<episode>(?<!\d+)(?:\d{1,3})(?!\d+)))", _IC),
    # Episodes with absolute episode number AND airdate (TJET Wrestling)
    net_regex(r"^(?<title>.+?)?[-_. ](?:e\d{2,3}(?!\d+))[-_. ](?<airyear>\d{4})\W+(?<airmonth>[0-1][0-9])\W+(?<airday>[0-3][0-9])(?!\W+[0-3][0-9]).+?(?:\[[a-z]+\])", _IC),
    # Single or multi episode releases with multiple titles, then season and episode numbers after the last title. (Title1 / Title2 / ... / S1E1-2 of 6)
    net_regex(r"^((?<title>.*?)[ ._]\/[ ._])+\(?S(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:\W|_)?E?[ ._]?(?<episode>(?<!\d+)\d{1,2}(?!\d+))(?:-(?<episode>(?<!\d+)\d{1,2}(?!\d+)))?(?:[ ._]of[ ._](?<episodecount>\d{1,2}))?\)?[ ._][\(\[]", _IC),
    # Multi-episode with title (S01E99-100, S01E05-06)
    net_regex(r"^(?<title>.+?)(?:[-_\W](?<![()\[!]))+S(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))E(?<episode>\d{2,3}(?!\d+))(?:-(?<episode>\d{2,3}(?!\d+)))+(?:[-_. ]|$)", _IC),
    # Multi-episode with title (S01E05-06, S01E05-6)
    net_regex(r"^(?<title>.+?)(?:[-_\W](?<![()\[!]))+S(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))E(?<episode>\d{1,2}(?!\d+))(?:-(?<episode>\d{1,2}(?!\d+)))+(?:[-_. ]|$)", _IC),
    # Episodes with a Chinese title and English title, Single episodes (S01E05, 1x05, etc) & Multi-episode (S01E05E06, S01E05-06, S01E05 E06, etc)
    net_regex(r"^(?<title>[一-鿌]+)[_. ](?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:[ex]|\W[ex]){1,2}(?<episode>\d{2,3}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+)))*)(?:[-_. ]|$)", _IC),
    # Episodes with a title, Single episodes (S01E05, 1x05, etc) & Multi-episode (S01E05E06, S01E05-06, S01E05 E06, etc)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:[ex]|\W[ex]){1,2}(?<episode>\d{2,3}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+)))*)(?:[-_. ]|$)", _IC),
    # Episodes with a title, 4 digit season number, Single episodes (S2016E05, etc) & Multi-episode (S2016E05E06, S2016E05-06, S2016E05 E06, etc)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S(?<season>(?<!\d+)(?:\d{4})(?!\d+))(?:e|\We|_){1,2}(?<episode>\d{2,4}(?!\d+))(?:(?:\-|e|\We|_){1,2}(?<episode>\d{2,3}(?!\d+)))*)\W?(?!\\)", _IC),
    # Episodes with a title, 4 digit season number, Single episodes (2016x05, etc) & Multi-episode (2016x05x06, 2016x05-06, 2016x05 x06, etc)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+(?<season>(?<!\d+)(?:\d{4})(?!\d+))(?:x|\Wx){1,2}(?<episode>\d{2,4}(?!\d+))(?:(?:\-|x|\Wx|_){1,2}(?<episode>\d{2,3}(?!\d+)))*)\W?(?!\\)", _IC),
    # Episodes with a title, Single episodes (s01.05)
    net_regex(r"^(?<title>.+?)(?:[-_\W](?<![()\[!]))+S(?<season>(?<!\d+)(?:\d{2})(?!\d+))(?:\.)(?<episode>\d{2,3}(?!\d+))(?:[-_. ]|$)", _IC),
    # Multi-season pack
    net_regex(r"^(?<title>.+?)(Complete Series)?[-_. ]+(?:S|(?:Season|Saison|Series|Stagione)[_. ])(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:(?:[-_. ]{1}|[-_. ]{3})(?:S|(?:Season|Saison|Series|Stagione)[_. ])?(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))){1,}", _IC),
    # Partial season pack
    net_regex(r"^(?<title>.+?)(?:\W+S(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))\W+(?:(?:(?:Part|Vol)\W?|(?<!\d+\W+)e|p)(?<seasonpart>\d{1,2}(?!\d+)))+)", _IC),
    # Anime - 4 digit absolute episode number in batch (1017-1088) or 1017-1088
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>.+?)[-_. ]+?\(?(?<absoluteepisode>\d{4}(\.\d{1,2})?(?!\d+))[-](?<absoluteepisode>\d{4}(\.\d{1,2})?(?!\d+))\)?", _IC),
    # Anime - 4 digit absolute episode number
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>.+?)[-_. ]+?(?<absoluteepisode>\d{4}(\.\d{1,2})?(?!\d+))", _IC),
    # Mini-Series, treated as season 1, multi episodes are labelled as E1-E2
    net_regex(r"^(?<title>.+?)(?:[-._ ][e])(?<episode>\d{2,3}(?!\d+))(?:(?:\-?[e])(?<episode>\d{2,3}(?!\d+)))+", _IC),
    # 5 digit episode number with a title
    net_regex(r"^(?:(?<title>.+?)(?:_|-|\s|\.)+)(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+)))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>(?<!\d+)\d{5}(?!\d+)))", _IC),
    # 5 digit multi-episode with a title
    net_regex(r"^(?:(?<title>.+?)(?:_|-|\s|\.)+)(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+)))(?:(?:[-_. ]{1,3}ep){1,2}(?<episode>(?<!\d+)\d{5}(?!\d+)))+", _IC),
    # Episodes with airdate and part (2018.04.28.Part.2)
    net_regex(r"^(?<title>.+?)?\W*(?<airyear>\d{4})[-_. ]+(?<airmonth>[0-1][0-9])[-_. ]+(?<airday>[0-3][0-9])(?![-_. ]+[0-3][0-9])[-_. ]+Part[-_. ]?(?<part>[1-9])", _IC),
    # Episodes with airdate (2018.04.28)
    net_regex(r"^(?<title>.+?)?\W*(?<airyear>\d{4})[-_. ]+(?<airmonth>[0-1][0-9])[-_. ]+(?<airday>[0-3][0-9])(?![-_. ]+[0-3][0-9])", _IC),
    # Anime - Title 4-digit Absolute Episode Number [SubGroup]
    net_regex(r"^(?<title>.+?)[-_. ]+(?<absoluteepisode>(?<!\d+)\d{4}(?!\d+))[-_. ]\[(?<subgroup>.+?)\]", _IC),
    # Mini-Series with year in title, treated as season 1, episodes are labelled as Part01, Part 01, Part.1
    net_regex(r"^(?<title>.+?\d{4})(?:\W+(?:(?:Part\W?|e)(?<episode>\d{1,2}(?!\d+)))+)", _IC),
    # 3-digit season number
    # Single episode: Title.S001E01
    # Multi episode: Title.S001E01-E02
    net_regex(r"^(?<title>.+?)[-_. ]+S(?<season>(?<!\d+)\d{3}(?!\d+))E(?<episode>(?<!\d+)\d{2}(?!\d+))(?:-[ex](?<episode>(?<!\d+)\d{2}(?!\d+)))?([_. ]|$)(?!\\)", _IC),
    # Mini-Series, treated as season 1, episodes are labelled as XofY
    net_regex(r"^(?<title>.+?)(?:\W+(?:(?<episode>(?<!\d+)\d{1,2}(?!\d+))of\d+)+)", _IC),
    # Supports Season 01 Episode 03
    net_regex(r"(?:.*(?:\"|^))(?<title>.*?)(?:[-_\W](?<![()\[]))+(?:\W?Season\W?)(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:\W|_)+(?:Episode\W)(?:[-_. ]?(?<episode>(?<!\d+)\d{1,2}(?!\d+)))+", _IC),
    # Multi-episode with episodes in square brackets (Series Title [S01E11E12] or Series Title [S01E11-12])
    net_regex(r"(?:.*(?:^))(?<title>.*?)[-._ ]+\[S(?<season>(?<!\d+)\d{2}(?!\d+))(?:[E-]{1,2}(?<episode>(?<!\d+)\d{2}(?!\d+)))+\]", _IC),
    # Multi-episode with episodes in brackets (Series Title (S01E11E12) or Series Title (S01E11-12) or Series Title (S01E1-3 of 12))
    net_regex(r"(?:.*(?:^))(?<title>.*?)[-._ ]+\(S(?<season>(?<!\d+)\d{2}(?!\d+))(?:[E-]{1,2}(?<episode>(?<!\d+)\d{1,2}(?!\d+)))+([._ ]+of[._ ]+[\dx]+)?\)", _IC),
    # Multi-episode release with no space between series title and season (S01E11E12)
    net_regex(r"(?:.*(?:^))(?<title>.*?)S(?<season>(?<!\d+)\d{2}(?!\d+))(?:E(?<episode>(?<!\d+)\d{2}(?!\d+)))+", _IC),
    # Multi-episode with single episode numbers (S6.E1-E2, S6.E1E2, S6E1E2, etc)
    net_regex(r"^(?<title>.+?)[-_. ]S(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:[-_. ]?[ex]?(?<episode>(?<!\d+)\d{1,2}(?!\d+)))+", _IC),
    # Single or multi episode releases with multiple titles, each followed by season and episode numbers in brackets
    net_regex(r"^(?<title>.*?)[ ._]\(S(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:\W|_)?E?[ ._]?(?<episode>(?<!\d+)\d{1,2}(?!\d+))(?:-(?<episode>(?<!\d+)\d{1,2}(?!\d+)))?\)(?:[ ._]\/[ ._])(?<title>.*?)[ ._]\(", _IC),
    # Multi-episode with episodes in brackets (Series Title (S01E11E12) or Series Title (S1E11-12) or Series Title (S1E1-3 of 12))
    net_regex(r"(?:.*(?:^))(?<title>.*?)[-._ ]+\(S(?<season>(?<!\d+)\d{1}(?!\d+))(?:[E-]{1,2}(?<episode>(?<!\d+)\d{1,2}(?!\d+)))+([._ ]+of[._ ]+[\dx]+)?\)", _IC),
    # Single episode season or episode S1E1 or S1-E1 or S1.Ep1 or S01.Ep.01
    net_regex(r"(?:.*(?:\"|^))(?<title>.*?)(?:\W?|_)S(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:\W|_)?Ep?[ ._]?(?<episode>(?<!\d+)\d{1,2}(?!\d+))", _IC),
    # 3 digit season S010E05
    net_regex(r"(?:.*(?:\"|^))(?<title>.*?)(?:\W?|_)S(?<season>(?<!\d+)\d{3}(?!\d+))(?:\W|_)?E(?<episode>(?<!\d+)\d{1,2}(?!\d+))", _IC),
    # Separated season and episode numbers S01 - E01
    net_regex(r"^(?<title>.+?)(?:_|-|\s|\.)+S(?<season>\d{2}(?!\d+))(\W-\W)E(?<episode>(?<!\d+)\d{2}(?!\d+))(?!\\)", _IC),
    # Season and episode numbers in square brackets (single and multi-episode)
    # Series Title - [02x01] - Episode 1
    # Series Title - [02x01x02] - Episode 1
    net_regex(r"^(?<title>.+?)?(?:[-_\W](?<![()\[!]))+\[(?:s)?(?<season>(?<!\d+)\d{1,2})(?:(?:[ex])(?<episode>\d{2}))(?:(?:[-ex]){1,2}(?<episode>\d{2}))*\].+?(?:\.|$)", _IC),
    # Anime - Title with season number - Absolute Episode Number (Title S01 - EP14)
    net_regex(r"^(?<title>.+?S\d{1,2})[-_. ]{3,}(?:EP)?(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+|[-]))", _IC),
    # Anime - French titles with single episode numbers, with or without leading sub group ([RlsGroup] Title - Episode 1)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)[-_. ]+?(?:Episode[-_. ]+?)(?<absoluteepisode>\d{1}(\.\d{1,2})?(?!\d+))", _IC),
    # Anime - Absolute episode number in square brackets
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>.+?)[-_. ]+?\[(?<absoluteepisode>\d{2,3}(\.\d{1,2})?(?!\d+))\]", _IC),
    # Japanese variety shows with leading date
    net_regex(r"^(?<airyear>\d{2})(?<airmonth>[0-1][0-9])(?<airday>[0-3][0-9])(?![-_. ]+[0-3][0-9])[-_. ](?<title>.+?)[-_. ](?:Season[-_. ]?(?<season>\d{1,2})[-_. ])?(?:ep|#)(?<episode>\d{2,3})", _IC),
    # Season only releases followed by year
    net_regex(r"^(?<title>.+?)[-_. ]+?(?:S|Season|Saison|Series|Stagione)[-_. ]?(?<season>\d{1,2}(?=[-_. ]\d{4}[-_. ]+))(?<extras>EXTRAS|SUBPACK)?(?!\\)", _IC),
    # Season only releases
    net_regex(r"^(?<title>.+?)[-_. ]+?(?:S|Season|Saison|Series|Stagione)[-_. ]?(?<season>\d{1,2}(?![-_. ]?\d+))(?:[-_. ]|$)+(?<extras>EXTRAS|SUBPACK)?(?!\\)", _IC),
    # 4 digit season only releases
    net_regex(r"^(?<title>.+?)[-_. ]+?(?:S|Season|Saison|Series|Stagione)[-_. ]?(?<season>\d{4}(?![-_. ]?\d+))(\W+|_|$)(?<extras>EXTRAS|SUBPACK)?(?!\\)", _IC),
    # Spanish tracker releases
    net_regex(r"^(?<title>.+?)(?:(?:[-_. ]+?Temporada.+?|\[.+?\])\[Cap)(?:[-_. ]+(?<season>(?<!\d+)\d{1,2})(?<episode>(?<!e|x)(?:[1-9][0-9]|[0][1-9])))+(?:\])", _IC),
    # Supports 103/113 naming
    net_regex(r"^(?<title>.+?)?(?:(?:[_.-](?<![()\[!]))+(?<season>(?<!\d+)[1-9])(?<episode>[1-9][0-9]|[0][1-9])(?![a-z]|\d+))+(?:[_.]|$)", _IC),
    # 4 digit episode number
    # Episodes without a title, Single (S01E05, 1x05) AND Multi (S01E04E05, 1x04x05, etc)
    net_regex(r"^(?:S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{4}(?!\d+|i|p)))+)(\W+|_|$)(?!\\)", _IC),
    # 4 digit episode number
    # Episodes with a title, Single episodes (S01E05, 1x05, etc) & Multi-episode (S01E05E06, S01E05-06, S01E05 E06, etc)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]|\d{1,2}-))+S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{4}(?!\d+|i|p)))+)\W?(?!\\)", _IC),
    # Turkish tracker releases (01 BLM, 3. Blm, 04.Bolum, etc)
    net_regex(r"^(?<title>.+?)[_. ](?<absoluteepisode>\d{1,4})(?:[_. ]+)(?:BLM|B[oö]l[uü]m)", _IC),
    # Episodes with airdate (04.28.2018)
    net_regex(r"^(?<title>.+?)?\W*(?<ambiguousairmonth>[0-1][0-9])[-_. ]+(?<ambiguousairday>[0-3][0-9])[-_. ]+(?<airyear>\d{4})(?!\d+)", _IC),
    # Episodes with airdate (28.04.2018)
    net_regex(r"^(?<title>.+?)?\W*(?<ambiguousairday>[0-3][0-9])[-_. ]+(?<ambiguousairmonth>[0-1][0-9])[-_. ]+(?<airyear>\d{4})(?!\d+)", _IC),
    # Episodes with airdate (20180428)
    net_regex(r"^(?<title>.+?)?\W*(?<!\d+)(?<airyear>\d{4})(?<airmonth>[0-1][0-9])(?<airday>[0-3][0-9])(?!\d+)", _IC),
    # Anime - Title Absolute Episode Number (E195 or E1206)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:(?:_|-|\s|\.)+(?:e|ep)(?<absoluteepisode>(\d{3}|\d{4})(\.\d{1,2})?))+[-_. ].*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Daily episodes that use short month format instead of number
    net_regex(r"^(?<title>.+?)[-_. ]+(?<airday>[1-2]\d|3[01]|[1-9])(?:th|st|rd)[-_. ](?<shortairmonth>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[-_. ](?<airyear>19[4-9]\d|20\d\d)", _IC),
    # Supports 1103/1113 naming
    net_regex(r"^(?<title>.+?)?(?:(?:[-_. ](?<![()\[!]))*(?<!\d{1,2}-)(?<season>(?<!\d+|\(|\[|e|x)\d{2})(?<episode>(?<!e|x)(?:[1-9][0-9]|[0][1-9])(?!p|i|\d+|\)|\]|\W\d+|\W(?:e|ep|x)\d+)))+([-_. ]+|$)(?!\\)", _IC),
    # Dutch/Flemish release titles
    net_regex(r"^(?<title>.+?)[-_. ](?:Se\.(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:[-_ ]?afl\.)(?<episode>\d{1,3}(?!\d+))(?:(?:[-]|[-_ ]en[-_ ])(?<episode>\d{1,3}(?!\d+)))*))", _IC),
    # Episodes with single digit episode number (S01E1, S01E5E6, etc)
    net_regex(r"^(?<title>.*?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)\d{1,2}(?!\d+))(?:(?:\-|[ex]){1,2}(?<episode>\d{1}))+)+(\W+|_|$)(?!\\)", _IC),
    # iTunes Season 1\05 Title (Quality).ext
    net_regex(r"^(?:Season(?:_|-|\s|\.)(?<season>(?<!\d+)\d{1,2}(?!\d+)))(?:_|-|\s|\.)(?<episode>(?<!\d+)\d{1,2}(?!\d+))", _IC),
    # iTunes 1-05 Title (Quality).ext
    net_regex(r"^(?:(?<season>(?<!\d+)(?:\d{1,2})(?!\d+))(?:-(?<episode>\d{2,3}(?!\d+))))", _IC),
    # Mini-Series, treated as season 1, episodes are labelled as Part01, Part 01, Part.1
    net_regex(r"^(?<title>.+?)(?:\W+(?:(?:(?<!\()Part\W?|(?<!\d+\W+)e)(?<episode>\d{1,2}(?!\d+|\))))+)", _IC),
    # Mini-Series, treated as season 1, episodes are labelled as Part One/Two/Three/...Nine, Part.One, Part_One
    net_regex(r"^(?<title>.+?)(?:\W+(?:Part[-._ ](?<episode>One|Two|Three|Four|Five|Six|Seven|Eight|Nine)(?>[-._ ])))", _IC),
    # Anime Range - Title Absolute Episode Number (ep01-12)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:_|\s|\.)+(?:e|ep)(?<absoluteepisode>\d{2,3}(\.\d{1,2})?)-(?<absoluteepisode>(?<!\d+)\d{1,2}(\.\d{1,2})?(?!\d+|-)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title Absolute Episode Number (e66)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:(?:_|-|\s|\.)+(?:e|ep)(?<absoluteepisode>\d{2,4}(\.\d{1,2})?))+[-_. ].*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title Episode Absolute Episode Number (Series Title Episode 01)
    net_regex(r"^(?<title>.+?)[-_. ](?:Episode)(?:[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+)))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime Range - Title Absolute Episode Number (1 or 2 digit absolute episode numbers in a range, 1-10)
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)[_. ]+(?<absoluteepisode>(?<!\d+)\d{1,2}(\.\d{1,2})?(?!\d+))-(?<absoluteepisode>(?<!\d+)\d{1,2}(\.\d{1,2})?(?!\d+|-)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title Episode/Episodio Absolute Episode Number
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)[-_. ]+(?:Episode|Episodio)(?:[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,4}(\.\d{1,2})?(?!\d+|[ip])))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title [Absolute Episode Number] from AniLibriaTV
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:[-_. ]\[)(?:(?:-?)(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+|[ip])))+(?:\][-_. ]).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Simple season releases in the format 'Series (year) - Temporada season'
    net_regex(r"^(?<title>.+?)[_. ]-[_. ](?:Temporada)[-_. ]?(?<season>\d{1,2}(?![_. ]?\d+))(?:[_. ]|$)+(?<extras>EXTRAS|SUBPACK)?(?!\\)", _IC),
    # Anime - Title Absolute Episode Number
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:[-_. ]+(?<absoluteepisode>(?<!\d+)\d{2,4}(\.\d{1,2})?(?!\d+|[ip])))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Anime - Title {Absolute Episode Number}
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)?(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+(?<absoluteepisode>(?<!\d+)\d{2,3}(\.\d{1,2})?(?!\d+|[ip])))+.*?(?<hash>[(\[][0-9A-F]{8}[)\]])?$", _IC),
    # Extant, terrible multi-episode naming (extant.10708.hdtv-lol.mp4)
    net_regex(r"^(?<title>.+?)[-_. ](?<season>[0]?\d?)(?:(?<episode>\d{2}){2}(?!\d+))[-_. ]", _IC),
    # Episodes without a title, Single episode numbers (S1E1, 1x1)
    net_regex(r"^(?:S?(?<season>(?<!\d+)(?:\d{1,2}|\d{4})(?!\d+))(?:(?:[-_ ]?[ex])(?<episode>\d{1}(?!\d+))))", _IC),
    # Anime OVA special
    net_regex(r"^\[(?<subgroup>.+?)\][-_. ]?(?<title>.+?)(?:[-_. ]+(?<special>special|ova|ovd|ncop|nced)).*?(?<hash>[(\[][0-9A-F]{8}[)\]])?(?:$|\.mkv)", _IC),
    # Episodes with a title, 3 digit season number, Single episodes (S001E05, 1x05, etc) & Multi-episode (S001E05E06, S001E05-06, S001E05 E06, etc)
    net_regex(r"^(?<title>.+?)(?:(?:[-_\W](?<![()\[!]))+S?(?<season>(?<!\d+)(?:\d{3})(?!\d+))(?:[ex]|\W[ex]){1,2}(?<episode>\d{2,3}(?!\d+))(?:(?:\-|[ex]|\W[ex]|_){1,2}(?<episode>\d{2,3}(?!\d+)))*)(?:[-_. ]|$)", _IC),
]

SPECIAL_EPISODE_TITLE_REGEX: list[regex.Pattern[str]] = [
    net_regex(r"\.S\d+E00\.(?<episodetitle>.+?)(?:\.(?:720p|1080p|2160p|HDTV|WEB|WEBRip|WEB-DL)\.|$)", _IC),
    net_regex(r"\.S\d+\.Special\.(?<episodetitle>.+?)(?:\.(?:720p|1080p|2160p|HDTV|WEB|WEBRip|WEB-DL)\.|$)", _IC),
]

REJECT_HASHED_RELEASES_REGEXES: list[regex.Pattern[str]] = [
    # Generic match for md5 and mixed-case hashes.
    net_regex(r"^[0-9a-zA-Z]{32}"),
    # Generic match for shorter lower-case hashes.
    net_regex(r"^[a-z0-9]{24}$"),
    # Format seen on some NZBGeek releases
    # Be very strict with these coz they are very close to the valid 101 ep numbering.
    net_regex(r"^[A-Z]{11}\d{3}$"),
    net_regex(r"^[a-z]{12}\d{3}$"),
    # Backup filename (Unknown origins)
    net_regex(r"^Backup_\d{5,}S\d{2}-\d{2}$"),
    # 123 - Started appearing December 2014
    net_regex(r"^123$"),
    # abc - Started appearing January 2015
    net_regex(r"^abc$", _IC),
    # abc - Started appearing 2020
    net_regex(r"^abc[-_. ]xyz", _IC),
    # b00bs - Started appearing January 2015
    net_regex(r"^b00bs$", _IC),
    # 170424_26 - Started appearing August 2018
    net_regex(r"^\d{6}_\d{2}$"),
    # additional Generic match for mixed-case hashes. - Started appearing Dec 2020
    net_regex(r"^[0-9a-zA-Z]{30}"),
    # additional Generic match for mixed-case hashes. - Started appearing Jan 2021
    net_regex(r"^[0-9a-zA-Z]{26}"),
    # additional Generic match for mixed-case hashes. - Started appearing Jan 2021
    net_regex(r"^[0-9a-zA-Z]{39}"),
    # additional Generic match for mixed-case hashes. - Started appearing Jan 2021
    net_regex(r"^[0-9a-zA-Z]{24}"),
]

SEASON_FOLDER_REGEXES: list[regex.Pattern[str]] = [net_regex(r"^(Season[ ._-]*\d+|Specials)$")]

# Regex to detect whether the title was reversed.
REVERSED_TITLE_REGEX = net_regex(r"(?:^|[-._ ])(p027|p0801|\d{2,3}E-?\d{2}S)[-._ ]")

ANIME_SEASON_RELEASE_METADATA_REGEX = net_regex(r"\[[^\[\]]+\]|\([^()]+\)|\{[^{}]+\}")

ANIME_SPECIAL_MARKER_REGEX = net_regex(r"\b(special|ova|ovd|ncop|nced)\b", _IC)

NORMALIZE_REGEX = RegexReplace(r"((?:\b|_)(?<!^)([aà](?!$)|an|the|and|or|of)(?!$)(?:\b|_))|\W|_", "", _IC)

PERCENT_REGEX = net_regex(r"(?<=\b\d+)%")

SIMPLE_TITLE_REGEX = RegexReplace(
    r"(?:(480|540|576|720|1080|1440|2160)[ip]|[xh][\W_]?26[456]|DD\W?5\W1|[<>?*]|848x480|1280x720|1920x1080|3840x2160|4096x2160|(?<![a-f0-9])(8|10)[ -]?(b(?![a-z0-9])|bit))\s*?",
    "",
    _IC,
)

SIX_DIGIT_AIR_DATE_REGEX = net_regex(
    r"(?<=[_.-])(?<airdate>(?<!\d)(?<airyear>[1-9]\d{1})(?<airmonth>[0-1][0-9])(?<airday>[0-3][0-9]))(?=[_.-])", _IC
)

CLEAN_QUALITY_BRACKETS_REGEX = net_regex(r"\[[a-z0-9 ._-]+\]$", _IC)

YEAR_IN_TITLE_REGEX = net_regex(r"^(?<title>.+?)[-_. ]+?[\(\[]?(?<year>\d{4})[\]\)]?", _IC)

TITLE_COMPONENTS_REGEX = net_regex(
    r"^(?:(?<title>.+?) \((?<title>.+?)\)|(?<title>.+?) \| (?<title>.+?)|(?<title>.+?) AKA (?<title>.+?)|(?<title>.+?) / (?<title>.+?))$",
    _IC,
)

PART_REGEX = net_regex(r"\(\d+\)$")
PUNCTUATION_REGEX = net_regex(r"[^\w\s]")
ARTICLE_WORD_REGEX = net_regex(r"^(a|an|the)\s", _IC)
SPECIAL_EPISODE_WORD_REGEX = net_regex(r"\b(part|special|edition|christmas)\b\s?", _IC)
DUPLICATE_SPACES_REGEX = net_regex(r"\s{2,}")
SEASON_FOLDER_REGEX = net_regex(r"^(?:S|Season|Saison|Series|Stagione|Sezon)[-_. ]*(?<season>(?<!\d+)\d{1,4}(?!\d+))(?:[_. ]+(?!\d+)|$)", _IC)
SIMPLE_EPISODE_NUMBER_REGEX = net_regex(
    r"^[ex]?(?<episode>(?<!\d+)\d{1,3}(?!\d+))(?:[ex-](?<episode>(?<!\d+)\d{1,3}(?!\d+)))?(?:[_. ](?!\d+)(?<remaining>.+)|$)", _IC
)

REQUEST_INFO_REGEX = net_regex(r"^(?:\[.+?\])+")

NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]

MULTI_REGEX = net_regex(r"[-_. \[](?<multi>multi|multilang|multilanguage)[-_. \]]", _IC)

SHORT_MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}


# -- helpers mirroring .NET Group/Capture semantics --------------------------------------------


def _group_end(match: regex.Match[str], name: str) -> int:
    """Group.EndIndex(): Index + Length of the last capture; 0 for an unsuccessful group."""
    try:
        end = match.end(name)
    except IndexError:
        return 0
    return end if end >= 0 else 0


def _capture_spans(match: regex.Match[str], name: str) -> list[tuple[str, int]]:
    """(value, end index) for every capture of a group, in order."""
    try:
        return [(v, e) for v, (_, e) in zip(match.captures(name), match.spans(name), strict=True)]
    except IndexError:
        return []


def _split_path(path: str) -> tuple[str, str | None]:
    """FileInfo.Name and FileInfo.Directory.Name for a path ('/' or '\\' separated)."""
    norm = path.replace("\\", "/")
    parts = norm.split("/")
    name = parts[-1]
    directory = parts[-2] if len(parts) >= 2 else None
    if directory == "":
        directory = None if len(parts) == 2 else directory
    return name, directory


# -- public API ------------------------------------------------------------------------------


def parse_path(path: str) -> ParsedEpisodeInfo | None:
    file_name, directory = _split_path(path)

    for replace in PATH_PRE_SUBSTITUTION_REGEX:
        matched, file_name = replace.try_replace(file_name)
        if matched:
            log.debug("Substituted with %s", file_name)

    result = parse_title(file_name)

    # Parse using the folder and file separately, but combine if they both parse correctly.
    episode_number_match = SIMPLE_EPISODE_NUMBER_REGEX.search(file_name)

    if episode_number_match is not None and directory is not None and (result is None or result.is_mini_series or result.absolute_episode_numbers):
        season_match = SEASON_FOLDER_REGEX.search(directory)
        if season_match is not None and group_success(season_match, "season"):
            episode_captures = group_captures(episode_number_match, "episode")
            first = _parse_number(episode_captures[0])
            last = _parse_number(episode_captures[-1])
            path_title = f"S{group_value(season_match, 'season')}E{first:02d}"
            if first != last:
                path_title += f"-E{last:02d}"
            if group_success(episode_number_match, "remaining"):
                path_title += f" {group_value(episode_number_match, 'remaining')}"
            parsed_file_info = parse_title(path_title)
            log.debug("Episode parsed from file and folder names. %s", parsed_file_info)
            return parsed_file_info

    number = try_parse_int(path_get_file_name_without_extension(file_name))
    if result is None and number is not None:
        log.debug("Attempting to parse episode info using directory and file names. %s", directory)
        result = parse_title(directory or "")
        if result is not None and number in result.absolute_episode_numbers:
            result.absolute_episode_numbers = [number]
        elif result is not None and number in result.episode_numbers:
            result.episode_numbers = [number]
        else:
            result = None

    # TODO: Skip for anime specials

    if result is None:
        log.debug("Attempting to parse episode info using combined directory and file names. %s", directory)
        result = parse_title(f"{directory or ''} {file_name}")

    if result is None:
        log.debug("Attempting to parse episode info using directory name. %s", directory)
        result = parse_title((directory or "") + path_get_extension(file_name))

    return result


def _reverse_if_needed(title: str) -> str:
    if REVERSED_TITLE_REGEX.search(title):
        title_without_extension = remove_file_extension(title)
        title = title_without_extension[::-1] + title[len(title_without_extension) :]
        log.debug("Reversed name detected. Converted to '%s'", title)
    return title


def parse_title(title: str) -> ParsedEpisodeInfo | None:  # noqa: C901
    try:
        if not _validate_before_parsing(title):
            return None

        log.debug("Parsing string '%s'", title)

        title = _reverse_if_needed(title)

        release_title = remove_file_extension(title)

        release_title = release_title.replace("【", "[").replace("】", "]")

        for replace in PRE_SUBSTITUTION_REGEX:
            matched, release_title = replace.try_replace(release_title)
            if matched:
                log.debug("Substituted with %s", release_title)

        simple_title = SIMPLE_TITLE_REGEX.replace(release_title)

        # TODO: Quick fix stripping [url] - prefixes and postfixes.
        simple_title = WEBSITE_PREFIX_REGEX.replace(simple_title)
        simple_title = WEBSITE_POSTFIX_REGEX.replace(simple_title)
        simple_title = CLEAN_TORRENT_SUFFIX_REGEX.replace(simple_title)

        def _clean_quality_brackets(m: regex.Match[str]) -> str:
            if quality_parser.parse_quality_name(m.group(0)).quality != Quality.Unknown:
                return ""
            return m.group(0)

        simple_title = CLEAN_QUALITY_BRACKETS_REGEX.sub(_clean_quality_brackets, simple_title)

        six_digit = SIX_DIGIT_AIR_DATE_REGEX.search(simple_title)
        if six_digit is not None:
            air_year = group_value(six_digit, "airyear")
            air_month = group_value(six_digit, "airmonth")
            air_day = group_value(six_digit, "airday")
            if air_month != "00" or air_day != "00":
                fixed_date = f"20{air_year}.{air_month}.{air_day}"
                simple_title = simple_title.replace(group_value(six_digit, "airdate"), fixed_date)

        for rx in REPORT_TITLE_REGEX:
            matches = list(rx.finditer(simple_title))
            if not matches:
                continue
            log.log(5, rx.pattern)
            try:
                result = _parse_match_collection(matches, release_title)
                if result is None:
                    continue

                if result.full_season and "special" in (result.release_tokens or "").lower():
                    result.full_season = False
                    result.special = True

                result.languages = language_parser.parse_languages(result.release_tokens or "")
                log.debug("Languages parsed: %s", ", ".join(map(str, result.languages)))

                result.quality = quality_parser.parse_quality(title)
                log.debug("Quality parsed: %s", result.quality)

                result.release_group = parse_release_group(release_title)

                sub_group = _get_sub_group(matches)
                if not is_null_or_whitespace(sub_group):
                    result.release_group = sub_group

                log.debug("Release Group parsed: %s", result.release_group)

                result.release_hash = _get_release_hash(matches)
                if not is_null_or_whitespace(result.release_hash):
                    log.debug("Release Hash parsed: %s", result.release_hash)

                return result
            except InvalidDateError as ex:
                log.debug("%s", ex)
                break
    except Exception:
        if "password" not in title.lower() and "yenc" not in title.lower():
            log.exception("An error has occurred while trying to parse %s", title)

    log.debug("Unable to parse %s", title)
    return None


def parse_season_title(title: str) -> ParsedEpisodeInfo | None:
    release_title = remove_file_extension(title)

    if ANIME_SPECIAL_MARKER_REGEX.search(release_title):
        return None

    # Anime season packs are commonly named after the season's own title with no season or
    # episode numbers. ParsingService will determine the correct series and season number
    # from scene mappings.
    series_title = ANIME_SEASON_RELEASE_METADATA_REGEX.sub(" ", release_title)
    series_title = DUPLICATE_SPACES_REGEX.sub(" ", series_title)
    series_title = series_title.strip()

    # If any brackets remain we were unable to extract the season title correctly.
    if is_null_or_whitespace(series_title) or any(c in series_title for c in "[](){}"):
        return None

    result = ParsedEpisodeInfo(
        release_title=release_title,
        series_title=series_title,
        series_title_info=SeriesTitleInfo(title=series_title, title_without_year=series_title),
        episode_numbers=[],
        absolute_episode_numbers=[],
        full_season=True,
        is_season_title=True,
        languages=language_parser.parse_languages(release_title),
        quality=quality_parser.parse_quality(title),
        release_group=parse_release_group(release_title),
    )
    log.debug("Title only parse. %s", result)
    return result


def parse_series_name(title: str) -> str | None:
    log.debug("Parsing string '%s'", title)
    parse_result = parse_title(title)
    if parse_result is None:
        return clean_series_title(title)
    return parse_result.series_title


def clean_series_title(title: str | None) -> str | None:
    if is_null_or_whitespace(title):
        return title
    assert title is not None
    # If Title only contains numbers return it as is.
    if try_parse_long(title) is not None:
        return title
    # Replace `%` with `percent` to deal with the 3% case
    title = PERCENT_REGEX.sub("percent", title)
    return remove_diacritics(NORMALIZE_REGEX.replace(title).lower())


def normalize_episode_title(title: str) -> str:
    match = next((m for m in (rx.search(title) for rx in SPECIAL_EPISODE_TITLE_REGEX) if m is not None), None)
    if match is not None:
        title = group_value(match, "episodetitle")

    # Disabled, Until we run into specific testcases for the removal of these words.
    # title = SpecialEpisodeWordRegex.Replace(title, string.Empty);

    title = PART_REGEX.sub("", title)
    title = PUNCTUATION_REGEX.sub(" ", title)
    title = DUPLICATE_SPACES_REGEX.sub(" ", title)
    return title.strip().lower()


def normalize_title(title: str) -> str:
    title = PUNCTUATION_REGEX.sub("", title)
    title = ARTICLE_WORD_REGEX.sub("", title)
    title = DUPLICATE_SPACES_REGEX.sub(" ", title)
    return title.strip().lower()


_IMDB_NORMALIZE_REGEX = net_regex(r"^(\d{1,10}|(tt)\d{1,10})$")


def normalize_imdb_id(imdb_id: str) -> str | None:
    if not _IMDB_NORMALIZE_REGEX.search(imdb_id):
        return None
    if len(imdb_id) > 2:
        imdb_id = imdb_id.replace("tt", "").rjust(7, "0")
        return f"tt{imdb_id}"
    return None


def has_multiple_languages(title: str) -> bool:
    return MULTI_REGEX.search(title) is not None


def _get_series_title_info(title: str, matches: list[regex.Match[str]]) -> SeriesTitleInfo:
    info = SeriesTitleInfo(title=title)

    match = YEAR_IN_TITLE_REGEX.search(title)
    if match is None:
        info.title_without_year = title
    else:
        info.title_without_year = group_value(match, "title")
        info.year = parse_int(group_value(match, "year"))

    match_components = TITLE_COMPONENTS_REGEX.search(info.title_without_year)
    if match_components is not None:
        info.all_titles = group_captures(match_components, "title")
    elif len(group_captures(matches[0], "title")) > 1:
        info.all_titles = [c.replace(".", " ").replace("_", " ") for c in group_captures(matches[0], "title")]

    return info


def _parse_match_collection(matches: list[regex.Match[str]], release_title: str) -> ParsedEpisodeInfo | None:  # noqa: C901, PLR0912, PLR0915
    first_match = matches[0]
    series_name = group_value(first_match, "title").replace(".", " ").replace("_", " ")
    series_name = REQUEST_INFO_REGEX.sub("", series_name).strip(" ")

    air_year = try_parse_int(group_value(first_match, "airyear")) or 0

    last_index = _group_end(first_match, "title")

    if air_year < 1900:
        result = ParsedEpisodeInfo(release_title=release_title, season_numbers=[0], episode_numbers=[], absolute_episode_numbers=[])

        for match_group in matches:
            episode_captures = _capture_spans(match_group, "episode")
            absolute_episode_captures = _capture_spans(match_group, "absoluteepisode")

            # Allows use to return a list of 0 episodes (We can handle that as a full season release)
            if episode_captures:
                first = _parse_number(episode_captures[0][0])
                last = _parse_number(episode_captures[-1][0])
                if first > last:
                    return None
                result.episode_numbers = list(range(first, last + 1))
                last_index = max(last_index, episode_captures[-1][1])
                if group_success(match_group, "special"):
                    result.special = True
                if group_success(match_group, "splitepisode"):
                    result.is_split_episode = True

            if absolute_episode_captures:
                first_d = _parse_decimal(absolute_episode_captures[0][0])
                last_d = _parse_decimal(absolute_episode_captures[-1][0])
                if first_d > last_d:
                    return None
                if first_d % 1 != 0 or last_d % 1 != 0:
                    if len(absolute_episode_captures) != 1:
                        return None  # Multiple matches not allowed for specials
                    result.special_absolute_episode_numbers = [first_d]
                    result.special = True
                    last_index = max(last_index, absolute_episode_captures[0][1])
                else:
                    result.absolute_episode_numbers = list(range(int(first_d), int(last_d) + 1))
                    if group_success(match_group, "special"):
                        result.special = True
                    last_index = max(last_index, absolute_episode_captures[-1][1])

            if not episode_captures and not absolute_episode_captures:
                # Check to see if this is an "Extras" or "SUBPACK" release, if it is, set
                # IsSeasonExtra so they can be filtered out
                if not is_null_or_whitespace(group_value(first_match, "extras")):
                    result.is_season_extra = True

                # Partial season packs will have a seasonpart group so they can be differentiated
                # from a full season/single episode release
                season_part = group_value(first_match, "seasonpart")
                if not is_null_or_whitespace(season_part):
                    result.season_part = parse_int(season_part)
                    result.is_partial_season = True
                elif group_success(first_match, "special"):
                    result.special = True
                else:
                    result.full_season = True

            if (
                len(episode_captures) == 2
                and group_success(first_match, "episodecount")
                and episode_captures[-1][0] == group_value(first_match, "episodecount")
            ):
                result.episode_numbers = []
                result.full_season = True

        seasons: list[int] = []
        for value, end in _capture_spans(first_match, "season"):
            parsed_season = try_parse_int(value)
            if parsed_season is not None:
                seasons.append(parsed_season)
                last_index = max(last_index, end)

        distinct_seasons = sorted(set(seasons))

        if len(distinct_seasons) == 1 or len(distinct_seasons) > 2:
            result.season_numbers = distinct_seasons
        elif len(distinct_seasons) == 2:
            result.season_numbers = list(range(distinct_seasons[0], distinct_seasons[-1] + 1))
        elif not result.absolute_episode_numbers and result.episode_numbers:
            # If no season was found and it's not an absolute only release it should be treated as a mini series and season 1
            result.season_numbers = [1]
            result.is_mini_series = True
    else:
        # Try to Parse as a daily show
        if group_success(first_match, "ambiguousairmonth") and group_success(first_match, "ambiguousairday"):
            ambiguous_air_month = parse_int(group_value(first_match, "ambiguousairmonth"))
            ambiguous_air_day = parse_int(group_value(first_match, "ambiguousairday"))
            if ambiguous_air_day <= 12 and ambiguous_air_month <= 12:
                raise InvalidDateError(f"Ambiguous Date, cannot validate month and day with {ambiguous_air_month} and {ambiguous_air_day}")
            airmonth, airday = ambiguous_air_month, ambiguous_air_day
        elif group_success(first_match, "shortairmonth"):
            short_month_value = group_value(first_match, "shortairmonth")
            short_month = SHORT_MONTHS.get(short_month_value.lower())
            if short_month is None:
                raise InvalidDateError(f"Unable to determine air month from month: {short_month_value}")
            airmonth = short_month
            airday = parse_int(group_value(first_match, "airday"))
        else:
            airmonth = parse_int(group_value(first_match, "airmonth"))
            airday = parse_int(group_value(first_match, "airday"))

        # Swap day and month if month is bigger than 12 (scene fail)
        if airmonth > 12:
            airday, airmonth = airmonth, airday

        try:
            air_date = date(air_year, airmonth, airday)
        except ValueError as exc:
            raise InvalidDateError(f"Invalid date found: {air_year}-{airmonth}-{airday}") from exc

        # Allow early releases, but reject dates too far in the future (most likely a parse error)
        if air_date > (datetime.now() + timedelta(days=14)).date():
            raise InvalidDateError(f"Invalid date found: {air_date}")

        # If the parsed air date is before 1970 and the title year wasn't matched (not a match for the Plex DVR format) throw an error
        if air_date < date(1970, 1, 1) and is_null_or_whitespace(group_value(first_match, "titleyear")):
            raise InvalidDateError(f"Invalid date found: {air_date}")

        last_index = max(last_index, _group_end(first_match, "airyear"))
        last_index = max(last_index, _group_end(first_match, "airmonth"))
        last_index = max(last_index, _group_end(first_match, "airday"))

        result = ParsedEpisodeInfo(release_title=release_title, season_numbers=[0], air_date=air_date.strftime(AIR_DATE_FORMAT))

        if group_success(first_match, "part"):
            result.daily_part = parse_int(group_value(first_match, "part"))

    if last_index < len(release_title):
        result.release_tokens = release_title[last_index:]
    else:
        result.release_tokens = release_title

    result.series_title = series_name
    result.series_title_info = _get_series_title_info(result.series_title, matches)

    log.debug("Episode Parsed. %s", result)
    return result


def _validate_before_parsing(title: str) -> bool:
    if "password" in title.lower() and "yenc" in title.lower():
        return False

    if not any(is_letter_or_digit(c) for c in title):
        return False

    title_without_extension = remove_file_extension(title)

    if any(rx.search(title_without_extension) for rx in REJECT_HASHED_RELEASES_REGEXES):
        log.debug("Rejected Hashed Release Title: %s", title)
        return False

    if any(rx.search(title_without_extension) for rx in SEASON_FOLDER_REGEXES):
        log.debug("Rejected Season Folder Release Title: %s", title)
        return False

    return True


def _get_sub_group(matches: list[regex.Match[str]]) -> str:
    return group_value(matches[0], "subgroup") if group_success(matches[0], "subgroup") else ""


def _get_release_hash(matches: list[regex.Match[str]]) -> str:
    if group_success(matches[0], "hash"):
        hash_value = group_value(matches[0], "hash").strip("[]()")
        if hash_value == "1280x720":
            return ""
        return hash_value
    return ""


def _convert_to_numerals(text: str) -> str:
    out = []
    for c in text:
        value = unicodedata.numeric(c, None)
        if value is not None:
            # StringBuilder.Append(double) formats 5.0 as "5" and 0.5 as "0.5"
            out.append(str(int(value)) if float(value).is_integer() else repr(float(value)))
        else:
            out.append(c)
    return "".join(out)


def _parse_number(value: str) -> int:
    normalized = _convert_to_numerals(unicodedata.normalize("NFKC", value))
    number = try_parse_int(normalized)
    if number is not None:
        return number
    if value.lower() in NUMBERS:
        return NUMBERS.index(value.lower())
    raise ValueError(f"{value} isn't a number")


_DECIMAL_FLOAT = net_regex(r"^[ \t\n\v\f\r]*[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?[ \t\n\v\f\r]*$")


def _parse_decimal(value: str) -> Decimal:
    normalized = _convert_to_numerals(unicodedata.normalize("NFKC", value))
    if _DECIMAL_FLOAT.search(normalized):
        try:
            return Decimal(normalized.strip())
        except InvalidOperation:
            pass
    raise ValueError(f"{value} isn't a number")


# -- SceneChecker.cs ----------------------------------------------------------------------------


def is_scene_title(title: str) -> bool:
    """This method should prefer false negatives over false positives."""
    if "." not in title:
        return False
    if " " in title:
        return False
    parsed_title = parse_title(title)
    return not (
        parsed_title is None
        or parsed_title.release_group is None
        or parsed_title.quality is None
        or parsed_title.quality.quality == Quality.Unknown
        or is_null_or_whitespace(parsed_title.series_title)
    )
