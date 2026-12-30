"""Ported from Sonarr: src/NzbDrone.Core.Test/ParserTests/*Fixture.cs (episode parsing).

Covers ParserFixture, SingleEpisode, MultiEpisode, AbsoluteEpisodeNumber, DailyEpisode, Season,
AnimeMetadata, CrapParser, HashedRelease, IsPossibleSpecialEpisode, MiniSeries, NormalizeEpisodeTitle,
NormalizeSeriesTitle, ParsedEpisodeInfo, PathParser, ReleaseGroupParser, SceneChecker, SeasonTitleParser,
SubGroupParser, UnicodeReleaseParser, Url and SeriesTitleInfo fixtures.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from mastarr.parser.common import xml_replace_unicode
from mastarr.parser.tv import parser as P
from mastarr.parser.tv.languages import Language
from mastarr.parser.tv.qualities import Quality, QualityDetectionSource
from mastarr.parser.tv.release_group_parser import parse_release_group
from tests.parser.porting import cases

APP = "sonarr"
REFS = {"Language": Language, "Quality": Quality}


def _c(fixture: str, method: str):  # noqa: ANN202
    return cases(APP, fixture, method, REFS)


def _os_agnostic(path: str) -> str:
    return "/C" + path[2:].replace("\\", "/") if path.startswith("C:\\") else path.replace("\\", "/")


def _same_items(a: list, b: list) -> bool:  # noqa: ANN001
    return Counter(a) == Counter(b)


# -- ParserFixture.cs -------------------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "title"), _c("ParserFixture", "should_parse_series_name"))
def test_should_parse_series_name(post_title: str, title: str) -> None:
    assert P.clean_series_title(P.parse_series_name(post_title)) == P.clean_series_title(title)


@pytest.mark.parametrize(("post_title", "title_without_year", "year"), _c("ParserFixture", "should_parse_series_title_info"))
def test_should_parse_series_title_info(post_title: str, title_without_year: str, year: int) -> None:
    info = P.parse_title(post_title).series_title_info
    assert info.title_without_year == title_without_year
    assert info.year == year


def test_should_remove_accents_from_title() -> None:
    assert P.clean_series_title("Seri\u00e0es") == "seriaes"


@pytest.mark.parametrize("post_title", _c("ParserFixture", "should_clean_up_invalid_path_characters"))
def test_should_clean_up_invalid_path_characters(post_title: str) -> None:
    P.parse_title(post_title)


@pytest.mark.parametrize(("post_title", "title"), _c("ParserFixture", "should_remove_request_info_from_title"))
def test_should_remove_request_info_from_title(post_title: str, title: str) -> None:
    assert P.parse_title(post_title).series_title == title


@pytest.mark.parametrize("title", _c("ParserFixture", "should_parse_quality_from_extension"))
def test_should_parse_quality_from_extension(title: str) -> None:
    quality = P.parse_title(title).quality
    assert quality.quality != Quality.Unknown
    assert quality.source_detection_source == QualityDetectionSource.Extension
    assert quality.resolution_detection_source == QualityDetectionSource.Extension


@pytest.mark.parametrize(("path", "release_title"), _c("ParserFixture", "should_parse_releasetitle"))
def test_should_parse_releasetitle(path: str, release_title: str) -> None:
    assert P.parse_title(path).release_title == release_title


def _multiple_titles_cases():  # noqa: ANN202
    # `params string[] titles`: everything after the first argument is the expected list.
    return [pytest.param(p.values[0], [v for v in p.values[1:] if v is not None], id=p.id) for p in _c("ParserFixture", "should_parse_multiple_series_titles")]


@pytest.mark.parametrize(("post_title", "titles"), _multiple_titles_cases())
def test_should_parse_multiple_series_titles(post_title: str, titles: list[str]) -> None:
    flat = []
    for t in titles:
        flat.extend(t if isinstance(t, list) else [t])
    assert _same_items(P.parse_title(post_title).series_title_info.all_titles or [], flat)


@pytest.mark.parametrize(("post_title", "expected_language"), _c("ParserFixture", "should_parse_language_after_parsing_title"))
def test_should_parse_language_after_parsing_title(post_title: str, expected_language: str) -> None:
    result = P.parse_title(post_title)
    assert result.languages == [Language.find_by_name(expected_language)]


# -- SingleEpisodeParserFixture.cs ---------------------------------------------------------------

def _assert_single(result: P.ParsedEpisodeInfo | None, title: str, season: int, episode: int) -> P.ParsedEpisodeInfo:
    assert result is not None
    assert len(result.episode_numbers) == 1
    assert result.season_numbers == [season]
    assert result.episode_numbers[0] == episode
    assert result.series_title == title
    assert result.absolute_episode_numbers == []
    assert result.full_season is False
    return result


@pytest.mark.parametrize(
    ("post_title", "title", "season", "episode"),
    _c("SingleEpisodeParserFixture", "should_parse_single_episode") + _c("SingleEpisodeParserFixture", "should_parse_japanese_variety_show_format"),
)
def test_should_parse_single_episode(post_title: str, title: str, season: int, episode: int) -> None:
    _assert_single(P.parse_title(post_title), title, season, episode)


@pytest.mark.parametrize(("post_title", "title", "season", "episode"), _c("SingleEpisodeParserFixture", "should_parse_decimal_number_as_special"))
def test_should_parse_decimal_number_as_special(post_title: str, title: str, season: int, episode: int) -> None:
    assert _assert_single(P.parse_title(post_title), title, season, episode).special is True


@pytest.mark.parametrize(("post_title", "title", "season", "episode"), _c("SingleEpisodeParserFixture", "should_parse_split_episode"))
def test_should_parse_split_episode(post_title: str, title: str, season: int, episode: int) -> None:
    assert _assert_single(P.parse_title(post_title), title, season, episode).is_split_episode is True


# -- MultiEpisodeParserFixture.cs ----------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "title", "season", "episodes"), _c("MultiEpisodeParserFixture", "should_parse_multiple_episodes"))
def test_should_parse_multiple_episodes(post_title: str, title: str, season: int, episodes: list[int]) -> None:
    result = P.parse_title(post_title)
    assert result.season_numbers == [season]
    assert _same_items(result.episode_numbers, episodes)
    assert result.series_title == title
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


# -- AbsoluteEpisodeNumberParserFixture.cs ---------------------------------------------------------

_ABS = "AbsoluteEpisodeNumberParserFixture"


@pytest.mark.parametrize(("post_title", "title", "absolute", "season", "episode"), _c(_ABS, "should_parse_absolute_numbers"))
def test_should_parse_absolute_numbers(post_title: str, title: str, absolute: int, season: int, episode: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.absolute_episode_numbers == [absolute]
    assert result.season_numbers == [season]
    assert len(result.episode_numbers) <= 1  # SingleOrDefault
    assert (result.episode_numbers[0] if result.episode_numbers else 0) == episode
    assert result.series_title == title
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "absolute"), _c(_ABS, "should_parse_absolute_specials"))
def test_should_parse_absolute_specials(post_title: str, title: str, absolute: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.absolute_episode_numbers == [absolute]
    assert result.season_numbers == [0]
    assert (result.episode_numbers[0] if result.episode_numbers else 0) == 0
    assert result.series_title == title
    assert result.full_season is False
    assert result.special is True


@pytest.mark.parametrize(("post_title", "title", "absolute"), _c(_ABS, "should_parse_absolute_specials_without_absolute_number"))
def test_should_parse_absolute_specials_without_absolute_number(post_title: str, title: str, absolute: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.absolute_episode_numbers == []
    assert result.season_numbers == [0]
    assert result.episode_numbers == []
    assert result.series_title == title
    assert result.full_season is False
    assert result.special is True


@pytest.mark.parametrize(("post_title", "title", "first", "last"), _c(_ABS, "should_parse_multi_episode_absolute_numbers"))
def test_should_parse_multi_episode_absolute_numbers(post_title: str, title: str, first: int, last: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert _same_items(result.absolute_episode_numbers, list(range(first, last + 1)))
    assert result.series_title == title
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "season"), _c(_ABS, "should_parse_anime_season_packs"))
def test_should_parse_anime_season_packs(post_title: str, title: str, season: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.absolute_episode_numbers == []
    assert result.series_title == title
    assert result.full_season is True
    assert result.season_numbers == [season]


@pytest.mark.parametrize(("post_title", "title", "special"), _c(_ABS, "should_handle_anime_recap_numbering"))
def test_should_handle_anime_recap_numbering(post_title: str, title: str, special: float) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.series_title == title
    assert result.absolute_episode_numbers == []
    assert result.special_absolute_episode_numbers == [Decimal(str(special))]
    assert result.full_season is False


@pytest.mark.parametrize(("release_name", "filename", "title", "absolute"), _c(_ABS, "should_handle_ambiguously_named_anime_files_in_batch_release"))
def test_should_handle_ambiguously_named_anime_files_in_batch_release(release_name: str, filename: str, title: str, absolute: int) -> None:
    result = P.parse_path("/C/Test/" + release_name + "/" + filename)
    assert result is not None
    assert result.absolute_episode_numbers == [absolute]
    assert result.season_numbers == [0]
    assert result.episode_numbers == []
    assert result.series_title == title
    assert result.full_season is False


@pytest.mark.parametrize(("release_name", "title", "special", "season", "episode"), _c(_ABS, "should_parse_absolute_followed_by_standard_as_standard"))
def test_should_parse_absolute_followed_by_standard_as_standard(release_name: str, title: str, special: float, season: int, episode: int) -> None:
    result = P.parse_title(release_name)
    assert result is not None
    assert len(result.episode_numbers) == 1
    assert result.season_numbers == [season]
    assert result.episode_numbers[0] == episode
    assert result.series_title == title
    assert result.special_absolute_episode_numbers == [Decimal(str(special))]
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


# -- DailyEpisodeParserFixture.cs ------------------------------------------------------------------

_DAILY = "DailyEpisodeParserFixture"


def test_should_parse_daily_episode_into_season_zero() -> None:
    assert P.parse_title("A.Late.Talk.Show.2010.10.11.Johnny.Knoxville.iTouch-MW").season_numbers == [0]


@pytest.mark.parametrize(
    ("post_title", "title", "year", "month", "day"),
    _c(_DAILY, "should_parse_daily_episode") + _c(_DAILY, "should_parse_daily_episode_using_short_month_format"),
)
def test_should_parse_daily_episode(post_title: str, title: str, year: int, month: int, day: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.series_title == title
    assert result.air_date == date(year, month, day).isoformat()
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "year", "month", "day", "part"), _c(_DAILY, "should_parse_daily_episode_with_multiple_parts"))
def test_should_parse_daily_episode_with_multiple_parts(post_title: str, title: str, year: int, month: int, day: int, part: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.series_title == title
    assert result.air_date == date(year, month, day).isoformat()
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is False
    assert result.daily_part == part


@pytest.mark.parametrize("title", _c(_DAILY, "should_not_accept_ancient_daily_series"))
def test_should_not_accept_ancient_daily_series(title: str) -> None:
    assert P.parse_title(title.format(year=1950, month=10, day=14)) is None


@pytest.mark.parametrize("title", _c(_DAILY, "should_accept_dates_within_future_limit"))
def test_should_accept_dates_within_future_limit(title: str) -> None:
    two_days = datetime.now() + timedelta(days=2)
    valid = title.format(year=two_days.year, month=f"{two_days.month:02d}", day=f"{two_days.day:02d}")
    result = P.parse_title(valid)
    assert result is not None
    assert result.air_date == two_days.date().isoformat()


@pytest.mark.parametrize("days", _c(_DAILY, "should_parse_episodes_released_before_their_air_date"))
def test_should_parse_episodes_released_before_their_air_date(days: int) -> None:
    air_date = date.today() + timedelta(days=days)
    title = f"A.Talk.Show.{air_date:%Y.%m.%d}.1080p.WEB-DL.H264-Sonarr"
    assert P.parse_title(title).air_date == air_date.isoformat()


@pytest.mark.parametrize("days", _c(_DAILY, "should_not_parse_dates_beyond_future_limit"))
def test_should_not_parse_dates_beyond_future_limit(days: int) -> None:
    air_date = date.today() + timedelta(days=days)
    assert P.parse_title(f"A.Talk.Show.{air_date:%Y.%m.%d}.1080p.WEB-DL.H264-Sonarr") is None


@pytest.mark.parametrize("post_title", _c(_DAILY, "should_not_parse_ambiguous_daily_episode"))
def test_should_not_parse_ambiguous_daily_episode(post_title: str) -> None:
    assert P.parse_title(post_title) is None


# -- SeasonParserFixture.cs ------------------------------------------------------------------------

_SEASON = "SeasonParserFixture"


@pytest.mark.parametrize(("post_title", "title", "season"), _c(_SEASON, "should_parse_full_season_release"))
def test_should_parse_full_season_release(post_title: str, title: str, season: int) -> None:
    result = P.parse_title(post_title)
    assert result.season_numbers == [season]
    assert result.series_title == title
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is True


@pytest.mark.parametrize(
    ("post_title", "title", "season"),
    _c(_SEASON, "should_parse_season_extras") + _c(_SEASON, "should_parse_season_subpack"),
)
def test_should_parse_season_extras(post_title: str, title: str, season: int) -> None:
    result = P.parse_title(post_title)
    assert result.season_numbers == [season]
    assert result.series_title == title
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is True
    assert result.is_season_extra is True


@pytest.mark.parametrize(("post_title", "title", "season", "season_part"), _c(_SEASON, "should_parse_partial_season_release"))
def test_should_parse_partial_season_release(post_title: str, title: str, season: int, season_part: int) -> None:
    result = P.parse_title(post_title)
    assert result.season_numbers == [season]
    assert result.series_title == title
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is False
    assert result.is_partial_season is True
    assert result.season_part == season_part


@pytest.mark.parametrize(("post_title", "title", "expected_seasons"), _c(_SEASON, "should_parse_multi_season_release"))
def test_should_parse_multi_season_release(post_title: str, title: str, expected_seasons: list[int]) -> None:
    result = P.parse_title(post_title)
    assert result.series_title == title
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.full_season is True
    assert result.is_partial_season is False
    assert result.is_multi_season is True
    assert result.season_numbers == expected_seasons


@pytest.mark.parametrize(("post_title", "season"), _c(_SEASON, "should_not_be_multi_season_for_a_single_season_release"))
def test_should_not_be_multi_season_for_a_single_season_release(post_title: str, season: int) -> None:
    result = P.parse_title(post_title)
    assert result.is_multi_season is False
    assert result.season_numbers == [season]


def test_should_not_parse_season_folders() -> None:
    assert P.parse_title("Season 3") is None


# -- AnimeMetadataParserFixture.cs -----------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "sub_group", "hash_"), _c("AnimeMetadataParserFixture", "should_parse_releasegroup_and_hash"))
def test_should_parse_releasegroup_and_hash(post_title: str, sub_group: str, hash_: str) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.release_group == sub_group
    assert result.release_hash == hash_


@pytest.mark.parametrize(("post_title", "hash_"), _c("AnimeMetadataParserFixture", "should_parse_release_hashes_with_10b_or_8b"))
def test_should_parse_release_hashes_with_10b_or_8b(post_title: str, hash_: str) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.release_hash == hash_


# -- CrapParserFixture.cs ------------------------------------------------------------------------

_CRAP = "CrapParserFixture"


@pytest.mark.parametrize(
    "title",
    _c(_CRAP, "should_not_parse_crap")
    + _c(_CRAP, "should_not_parse_file_name_without_proper_spacing")
    + _c(_CRAP, "should_not_parse_invalid_release_name")
    + _c(_CRAP, "should_not_parse_special_with_part_number"),
)
def test_should_not_parse(title: str) -> None:
    assert P.parse_title(title) is None


@pytest.mark.parametrize("title", _c(_CRAP, "should_parse_unknown_formats_without_error"))
def test_should_parse_unknown_formats_without_error(title: str) -> None:
    assert P.parse_title(title) is not None


def test_should_not_parse_md5() -> None:
    hash_ = "CRAPPY TEST SEED"
    success = 0
    for _ in range(100):
        hash_ = hashlib.md5(hash_.encode("utf-8")).hexdigest().upper()  # noqa: S324
        if P.parse_title(hash_) is None:
            success += 1
    assert success == 100


@pytest.mark.parametrize("length", _c(_CRAP, "should_not_parse_random"))
def test_should_not_parse_random(length: int) -> None:
    charset = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    rng = random.Random(length)
    success = 0
    for _ in range(500):
        value = "".join(charset[rng.randrange(len(charset))] for _ in range(length))
        if P.parse_title(value) is None:
            success += 1
    assert success == 500


# -- HashedReleaseFixture.cs (TestCaseSource) -------------------------------------------------------

HASHED_RELEASE_PARSER_CASES = [
    (r"C:\Test\Some.Hashed.Release.S01E01.720p.WEB-DL.AAC2.0.H.264-Mercury\0e895c37245186812cb08aab1529cf8ee389dd05.mkv", "Some Hashed Release", Quality.WEBDL720p, "Mercury"),
    (r"C:\Test\0e895c37245186812cb08aab1529cf8ee389dd05\Some.Hashed.Release.S01E01.720p.WEB-DL.AAC2.0.H.264-Mercury.mkv", "Some Hashed Release", Quality.WEBDL720p, "Mercury"),
    (r"C:\Test\Fake.Dir.S01E01-Test\yrucreM-462.H.0.2CAA.LD-BEW.p027.10E10S.esaeleR.dehsaH.emoS.mkv", "Some Hashed Release", Quality.WEBDL720p, "Mercury"),
    (r"C:\Test\Fake.Dir.S01E01-Test\yrucreM-LN 1.5DD LD-BEW P0801 10E10S esaeleR dehsaH emoS.mkv", "Some Hashed Release", Quality.WEBDL1080p, "Mercury"),
    (r"C:\Test\Title.S01E10.DVDRip.XviD-SONARR\AHFMZXGHEWD660.mkv", "Title", Quality.DVD, "SONARR"),
    (r"C:\Test\Show Title.S02E12.1080p.BluRay.x264-SONARR\Backup_72023S02-12.mkv", "Show Title", Quality.Bluray1080p, "SONARR"),
    (r"C:\Test\Title S04E08 Chupacabra 720p WEB-DL DD5 1 H 264-ECI\123.mkv", "Title", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\Title S04E08 Chupacabra 720p WEB-DL DD5 1 H 264-ECI\abc.mkv", "Title", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\Title S04E08 Chupacabra 720p WEB-DL DD5 1 H 264-ECI\b00bs.mkv", "Title", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\The.Show.Title.S02E23.720p.HDTV.x264-NZBgeek/cgajsofuejsa501.mkv", "The Show Title", Quality.HDTV720p, "NZBgeek"),
    (r"C:\Test\Show.Title.S03E04.1080p.WEB-DL.DD5.1.H264-RARBG\170424_26.mkv", "Show Title", Quality.WEBDL1080p, "RARBG"),
    (r"C:\Test\XxQVHK4GJMP3n2dLpmhW\XxQVHK4GJMP3n2dLpmhW\MKV\010E70S.nuF.fo.snoS.mkv", "Sons of Fun", Quality.HDTV720p, None),
    (r"50E50S.denorD.mkv", "Droned", Quality.HDTV720p, None),
    (r"C:\Test\XxQVHK4GJMP3n2dLpmhW\XxQVHK4GJMP3n2dLpmhW\50E50S.denorD.mkv", "Droned", Quality.HDTV720p, None),
    (r"C:\Test\Series.Title.S02E24.720p.HDTV.H.264\abc.xyz.af6021c37f7852.mkv", "Series Title", Quality.HDTV720p, None),
    (r"C:\Test\tv\Series.Title.S04E03.Episode.Name.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb\cwnOJYks5E2WP7zGuzPkdkRK3JkWw0.mkv", "Series Title", Quality.WEBDL1080p, "NTb"),
    (r"C:\Test\tv\Series.Title.2017.S04E07.Episode.Name.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb/s2e2fYzx5xJhuBjHn5ZXE07Ebi.mkv", "Series Title 2017", Quality.WEBDL1080p, "NTb"),
    (r"C:\Test\tv\Series.Title.S04E03.Episode.Name.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb\zM0vnVU1SoV4uwTihfzTHkYmJPBemgN3MqXG1fY.mkv", "Series Title", Quality.WEBDL1080p, "NTb"),
    (r"C:\Test\tv\Series.Title.2019.S02E02.The.Episode.of.Names.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb/46XuzmawYQeUBwNdH2Hw2996.mkv", "Series Title 2019", Quality.WEBDL1080p, "NTb"),
    (r"C:\Test\Fake.Dir.S01E01-Test\11E-20S seires.mkv", "series", Quality.HDTV720p, None),
]


@pytest.mark.parametrize(("path", "title", "quality", "release_group"), HASHED_RELEASE_PARSER_CASES)
def test_should_properly_parse_hashed_releases(path: str, title: str, quality: Quality, release_group: str | None) -> None:
    result = P.parse_path(_os_agnostic(path))
    assert result.series_title == title
    assert result.quality.quality == quality
    assert result.release_group == release_group


# -- IsPossibleSpecialEpisodeFixture.cs / ParsedEpisodeInfoFixture.cs ------------------------------

def test_should_not_treat_files_without_a_series_title_as_a_special() -> None:
    info = P.ParsedEpisodeInfo(episode_numbers=[7], season_numbers=[1], series_title="")
    assert info.is_possible_special_episode is False


def test_should_return_true_when_episode_numbers_is_empty() -> None:
    info = P.ParsedEpisodeInfo(season_numbers=[1], series_title="")
    assert info.is_possible_special_episode is True


@pytest.mark.parametrize(
    "title",
    _c("IsPossibleSpecialEpisodeFixture", "IsPossibleSpecialEpisode_should_be_true")
    + _c("IsPossibleSpecialEpisodeFixture", "IsPossibleSpecialEpisode_should_be_true_if_e00_special"),
)
def test_is_possible_special_episode_true(title: str) -> None:
    assert P.parse_title(title).is_possible_special_episode is True


@pytest.mark.parametrize("title", _c("IsPossibleSpecialEpisodeFixture", "IsPossibleSpecialEpisode_should_be_false_for_Special_in_title"))
def test_is_possible_special_episode_false_for_special_in_title(title: str) -> None:
    assert P.parse_title(title).is_possible_special_episode is False


def test_parsed_episode_info_properties() -> None:
    assert P.ParsedEpisodeInfo(season_numbers=[2], episode_numbers=[0]).is_possible_scene_season_special is True
    assert P.ParsedEpisodeInfo(season_numbers=[0], episode_numbers=[0]).is_possible_scene_season_special is False
    assert P.ParsedEpisodeInfo(season_numbers=[], episode_numbers=[0]).is_possible_scene_season_special is False
    assert P.ParsedEpisodeInfo(series_title="", season_numbers=[], episode_numbers=[7]).is_possible_special_episode is False
    assert P.ParsedEpisodeInfo(series_title="", season_numbers=[0], episode_numbers=[7]).is_possible_special_episode is True
    info = P.ParsedEpisodeInfo(series_title="Series Title", season_numbers=[2], episode_numbers=[5, 6])
    assert "S02E05-06" in str(info)


@pytest.mark.parametrize(("season_numbers", "expected"), _c("ParsedEpisodeInfoFixture", "should_format_full_season"))
def test_should_format_full_season(season_numbers: list[int], expected: str) -> None:
    info = P.ParsedEpisodeInfo(series_title="Series Title", season_numbers=list(season_numbers), full_season=True)
    assert expected in str(info)


# -- MiniSeriesEpisodeParserFixture.cs -------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "title", "episode"), _c("MiniSeriesEpisodeParserFixture", "should_parse_mini_series_episode"))
def test_should_parse_mini_series_episode(post_title: str, title: str, episode: int) -> None:
    _assert_single(P.parse_title(post_title), title, 1, episode)


@pytest.mark.parametrize(("post_title", "title", "episode", "airdate"), _c("MiniSeriesEpisodeParserFixture", "should_parse_korean_series_episode"))
def test_should_parse_korean_series_episode(post_title: str, title: str, episode: int, airdate: str) -> None:
    _assert_single(P.parse_title(post_title), title, 1, episode)


# -- NormalizeEpisodeTitleFixture.cs / NormalizeSeriesTitleFixture.cs ------------------------------

@pytest.mark.parametrize(("value", "expected"), _c("NormalizeEpisodeTitleFixture", "should_normalize_episode_title"))
def test_should_normalize_episode_title(value: str, expected: str) -> None:
    assert P.normalize_episode_title(value) == expected


_NS = "NormalizeSeriesTitleFixture"


@pytest.mark.parametrize(
    ("dirty", "clean"),
    _c(_NS, "should_normalize_series_title")
    + _c(_NS, "should_remove_special_characters_and_casing")
    + _c(_NS, "should_not_remove_from_the_beginning_of_the_title")
    + _c(_NS, "should_replace_percent_sign_with_percent_following_numbers"),
)
def test_clean_series_title(dirty: str, clean: str) -> None:
    assert P.clean_series_title(dirty) == clean


@pytest.mark.parametrize("word", _c(_NS, "should_remove_common_words_from_middle_of_title"))
def test_should_remove_common_words_from_middle_of_title(word: str) -> None:
    for s in ["word.{0}.word", "word {0} word", "word-{0}-word"]:
        assert P.clean_series_title(s.format(word)) == "wordword"


@pytest.mark.parametrize("word", _c(_NS, "should_not_remove_common_words_from_end_of_title"))
def test_should_not_remove_common_words_from_end_of_title(word: str) -> None:
    for s in ["word.word.{0}", "word-word-{0}", "word-word {0}"]:
        assert P.clean_series_title(s.format(word)) == "wordword" + word.lower()


def test_should_remove_a_from_middle_of_title() -> None:
    for s in ["word.{0}.word", "word {0} word", "word-{0}-word"]:
        assert P.clean_series_title(s.format("a")) == "wordword"


@pytest.mark.parametrize("word", _c(_NS, "should_not_remove_common_words_in_the_middle_of_word"))
def test_should_not_remove_common_words_in_the_middle_of_word(word: str) -> None:
    for s in ["word.{0}word", "word {0}word", "word-{0}word", "word{0}.word", "word{0}-word", "word{0}-word"]:
        assert P.clean_series_title(s.format(word)) == "word" + word.lower() + "word"


@pytest.mark.parametrize("word", _c(_NS, "should_not_clean_word_from_beginning_of_string"))
def test_should_not_clean_word_from_beginning_of_string(word: str) -> None:
    for s in ["{0}.word.word", "{0}-word-word", "{0} word word"]:
        assert P.clean_series_title(s.format(word)) == word + "wordword"


def test_should_not_clean_trailing_a() -> None:
    assert P.clean_series_title("Series Title A") == "seriestitlea"


# -- PathParserFixture.cs ------------------------------------------------------------------------

@pytest.mark.parametrize(("path", "season", "episode"), _c("PathParserFixture", "should_parse_from_path"))
def test_should_parse_from_path(path: str, season: int, episode: int) -> None:
    result = P.parse_path(_os_agnostic(path))
    assert len(result.episode_numbers) == 1
    assert result.season_numbers == [season]
    assert result.episode_numbers[0] == episode
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


@pytest.mark.parametrize(("path", "title", "season", "episodes"), _c("PathParserFixture", "should_parse_multi_episode_from_path"))
def test_should_parse_multi_episode_from_path(path: str, title: str, season: int, episodes: list[int]) -> None:
    result = P.parse_path(_os_agnostic(path))
    assert result.series_title == title
    assert len(result.episode_numbers) == len(episodes)
    assert result.season_numbers == [season]
    assert _same_items(result.episode_numbers, episodes)
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


# -- ReleaseGroupParserFixture.cs / UrlFixture.cs -------------------------------------------------

_RG = "ReleaseGroupParserFixture"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        pytest.param(*p.values, id=f"{m}-{p.id}")
        for m in (
            "should_parse_release_group",
            "should_parse_exception_release_group",
            "should_not_include_language_in_release_group",
            "should_not_include_repost_in_release_group",
            "should_parse_anime_release_groups",
        )
        for p in _c(_RG, m)
    ]
    + [pytest.param(*p.values, id=f"url-{p.id}") for p in _c("UrlFixture", "should_not_parse_url_in_group")],
)
def test_release_group(title: str, expected: str | None) -> None:
    assert parse_release_group(title) == expected


def test_should_not_include_extension_in_release_group() -> None:
    path = r"C:\Test\Doctor.Series.2005.s01e01.internal.bdrip.x264-archivist.mkv"
    assert P.parse_path(path).release_group == "archivist"


@pytest.mark.parametrize(
    "title",
    _c(_RG, "should_not_parse_anime_hash_as_release_group") + _c(_RG, "should_not_parse_episode_title_as_release_group"),
)
def test_release_group_is_none(title: str) -> None:
    assert parse_release_group(title) is None


@pytest.mark.parametrize(("post_title", "title"), _c("UrlFixture", "should_not_parse_url_in_name"))
def test_should_not_parse_url_in_name(post_title: str, title: str) -> None:
    assert P.clean_series_title(P.parse_series_name(post_title)) == P.clean_series_title(title)


# -- SceneCheckerFixture.cs ----------------------------------------------------------------------

@pytest.mark.parametrize("title", _c("SceneCheckerFixture", "should_return_true_for_scene_names"))
def test_should_return_true_for_scene_names(title: str) -> None:
    assert P.is_scene_title(title) is True


@pytest.mark.parametrize("title", _c("SceneCheckerFixture", "should_return_false_for_non_scene_names"))
def test_should_return_false_for_non_scene_names(title: str) -> None:
    assert P.is_scene_title(title) is False


# -- SeasonTitleParserFixture.cs -----------------------------------------------------------------

_ST = "SeasonTitleParserFixture"


@pytest.mark.parametrize(("release_title", "expected_title"), _c(_ST, "should_return_the_title_when_there_is_no_season_or_episode"))
def test_should_return_the_title_when_there_is_no_season_or_episode(release_title: str, expected_title: str) -> None:
    result = P.parse_season_title(release_title)
    assert result is not None
    assert result.series_title == expected_title
    assert result.full_season is True
    assert result.is_season_title is True
    assert result.season_numbers == []
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []


@pytest.mark.parametrize("release_title", _c(_ST, "should_populate_the_fields_the_decision_engine_reads"))
def test_should_populate_the_fields_the_decision_engine_reads(release_title: str) -> None:
    result = P.parse_season_title(release_title)
    assert result.quality is not None and result.quality.quality is not None
    assert result.languages


@pytest.mark.parametrize(
    "release_title", _c(_ST, "should_not_return_a_title_when_stripping_leaves_metadata") + _c(_ST, "should_not_return_a_title_for_an_extra")
)
def test_parse_season_title_none(release_title: str) -> None:
    assert P.parse_season_title(release_title) is None


@pytest.mark.parametrize("release_title", _c(_ST, "should_not_flag_a_release_the_regexes_can_parse"))
def test_should_not_flag_a_release_the_regexes_can_parse(release_title: str) -> None:
    assert P.parse_title(release_title).is_season_title is False


@pytest.mark.parametrize("release_title", _c(_ST, "should_leave_parse_title_rejecting_what_it_rejects_today"))
def test_should_leave_parse_title_rejecting_what_it_rejects_today(release_title: str) -> None:
    assert P.parse_title(release_title) is None


# -- SubGroupParserFixture.cs ----------------------------------------------------------------------

@pytest.mark.parametrize(("title", "expected"), _c("SubGroupParserFixture", "should_parse_sub_group_from_title_as_release_group"))
def test_should_parse_sub_group_from_title_as_release_group(title: str, expected: str) -> None:
    result = P.parse_title(title)
    assert result is not None
    assert result.release_group == expected


# -- UnicodeReleaseParserFixture.cs ----------------------------------------------------------------

_UNI = "UnicodeReleaseParserFixture"


@pytest.mark.parametrize(
    ("post_title", "title", "subgroup", "absolute"),
    _c(_UNI, "should_parse_chinese_anime_releases")
    + _c(_UNI, "should_parse_chinese_anime_season_episode_releases")
    + _c(_UNI, "should_parse_unbracketed_chinese_anime_releases")
    + _c(_UNI, "should_parse_false_positive_chinese_anime_releases"),
)
def test_should_parse_chinese_anime_releases(post_title: str, title: str, subgroup: str, absolute: int) -> None:
    result = P.parse_title(xml_replace_unicode(post_title))
    assert result is not None
    assert result.release_group == subgroup
    assert result.absolute_episode_numbers == [absolute]
    assert result.series_title == title
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "subgroup", "absolutes"), _c(_UNI, "should_parse_chinese_multiepisode_releases"))
def test_should_parse_chinese_multiepisode_releases(post_title: str, title: str, subgroup: str, absolutes: list[int]) -> None:
    result = P.parse_title(xml_replace_unicode(post_title))
    assert result is not None
    assert result.release_group == subgroup
    assert _same_items(result.absolute_episode_numbers, absolutes)
    assert result.series_title == title
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "absolute"), _c(_UNI, "should_parse_gm_team_releases_and_files"))
def test_should_parse_gm_team_releases_and_files(post_title: str, title: str, absolute: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.absolute_episode_numbers == [absolute]
    assert result.series_title == title
    assert result.full_season is False
    assert result.release_group == "GM-Team"


@pytest.mark.parametrize(("post_title", "title", "absolute"), _c(_UNI, "should_parse_unicode_digits"))
def test_should_parse_unicode_digits(post_title: str, title: str, absolute: int) -> None:
    result = P.parse_title(post_title)
    assert result is not None
    assert result.series_title == title
    assert result.absolute_episode_numbers == [absolute]
    assert result.special_absolute_episode_numbers == []
    assert result.full_season is False


@pytest.mark.parametrize(("post_title", "title", "release_group", "season"), _c(_UNI, "should_parse_full_season_releases"))
def test_unicode_full_season_releases(post_title: str, title: str, release_group: str, season: int) -> None:
    result = P.parse_title(xml_replace_unicode(post_title))
    assert result is not None
    assert result.release_group == release_group
    assert result.episode_numbers == []
    assert result.absolute_episode_numbers == []
    assert result.series_title == title
    assert result.full_season is True
    assert result.season_numbers == [season]


@pytest.mark.parametrize(("post_title", "title", "release_group", "season", "episodes"), _c(_UNI, "should_parse_multi_episode_release"))
def test_unicode_multi_episode_release(post_title: str, title: str, release_group: str, season: int, episodes: list[int]) -> None:
    result = P.parse_title(xml_replace_unicode(post_title))
    assert result.season_numbers == [season]
    assert _same_items(result.episode_numbers, episodes)
    assert result.series_title == title
    assert result.absolute_episode_numbers == []
    assert result.full_season is False


# -- SeriesTitleInfoFixture.cs ---------------------------------------------------------------------

def test_series_title_info() -> None:
    no_year = P.parse_title("Series.Title.S01E01.pilot.720p.hdtv").series_title_info
    assert no_year.year == 0
    assert no_year.title == no_year.title_without_year
    with_year = P.parse_title("Series.Title.2004.S01E01.pilot.720p.hdtv").series_title_info
    assert with_year.year == 2004
    assert with_year.title == "Series Title 2004"
    assert with_year.title_without_year == "Series Title"
