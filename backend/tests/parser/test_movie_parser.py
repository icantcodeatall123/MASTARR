"""Ported from Radarr: src/NzbDrone.Core.Test/ParserTests/{ParserFixture,CrapParserFixture,EditionParserFixture,
HashedReleaseFixture,NormalizeTitleFixture,SceneCheckerFixture,SlugParserFixture,UrlFixture,
ReleaseGroupParserFixture}.cs"""

from __future__ import annotations

import hashlib
import random

import pytest

from mastarr.parser.movie import parser as P
from mastarr.parser.movie.languages import Language
from mastarr.parser.movie.qualities import Quality
from mastarr.parser.movie.release_group_parser import parse_release_group
from tests.parser.porting import cases

APP = "radarr"
REFS = {"Language": Language, "Quality": Quality}


def _c(fixture: str, method: str):  # noqa: ANN202
    return cases(APP, fixture, method, REFS)


# -- ParserFixture.cs -------------------------------------------------------------------------

def test_should_remove_accents_from_title() -> None:
    assert P.clean_movie_title("Carniv\u00e0le") == "carnivale"


@pytest.mark.parametrize(("post_title", "title"), _c("ParserFixture", "should_parse_movie_title"))
def test_should_parse_movie_title(post_title: str, title: str) -> None:
    assert P.parse_movie_title(post_title).primary_movie_title == title


@pytest.mark.parametrize(("post_title", "title", "release_group", "year"), _c("ParserFixture", "should_parse_anime_movie_title"))
def test_should_parse_anime_movie_title(post_title: str, title: str, release_group: str, year: int) -> None:
    movie = P.parse_movie_title(post_title)
    assert movie.primary_movie_title == title
    assert movie.release_group == release_group
    assert movie.year == year


@pytest.mark.parametrize(("post_title", "title", "release_group"), _c("ParserFixture", "should_parse_anime_movie_title_without_year"))
def test_should_parse_anime_movie_title_without_year(post_title: str, title: str, release_group: str) -> None:
    movie = P.parse_movie_title(post_title)
    assert movie.primary_movie_title == title
    assert movie.release_group == release_group


@pytest.mark.parametrize(("post_title", "title", "edition", "year"), _c("ParserFixture", "should_parse_german_movie"))
def test_should_parse_german_movie(post_title: str, title: str, edition: str, year: int) -> None:
    movie = P.parse_movie_title(post_title)
    assert movie.primary_movie_title == title
    assert movie.edition == edition
    assert movie.year == year


@pytest.mark.parametrize(("post_title", "parsed_titles"), _c("ParserFixture", "should_parse_movie_alternative_titles"))
def test_should_parse_movie_alternative_titles(post_title: str, parsed_titles: list[str]) -> None:
    movie_info = P.parse_movie_title(post_title, True)
    assert movie_info.movie_titles == parsed_titles


@pytest.mark.parametrize(("post_title", "title"), _c("ParserFixture", "should_parse_movie_folder_name"))
def test_should_parse_movie_folder_name(post_title: str, title: str) -> None:
    assert P.parse_movie_title(post_title, True).primary_movie_title == title


@pytest.mark.parametrize(("post_title", "year"), _c("ParserFixture", "should_parse_movie_year"))
def test_should_parse_movie_year(post_title: str, year: int) -> None:
    assert P.parse_movie_title(post_title).year == year


@pytest.mark.parametrize(("post_title", "tmdb_id"), _c("ParserFixture", "should_parse_tmdb_id"))
def test_should_parse_tmdb_id(post_title: str, tmdb_id: int) -> None:
    assert P.parse_movie_title(post_title).tmdb_id == tmdb_id


@pytest.mark.parametrize("post_title", _c("ParserFixture", "should_not_parse_wrong_language_in_title"))
def test_should_not_parse_wrong_language_in_title(post_title: str) -> None:
    parsed = P.parse_movie_title(post_title, True)
    assert parsed.languages == [Language.Unknown]


@pytest.mark.parametrize(("post_title", "sub"), _c("ParserFixture", "should_parse_hardcoded_subs"))
def test_should_parse_hardcoded_subs(post_title: str, sub: str | None) -> None:
    assert P.parse_movie_title(post_title).hardcoded_subs == sub


@pytest.mark.parametrize(("post_title", "imdb"), _c("ParserFixture", "should_parse_imdb_in_title"))
def test_should_parse_imdb_in_title(post_title: str, imdb: str) -> None:
    assert P.parse_movie_title(post_title, True).imdb_id == imdb


@pytest.mark.parametrize(("imdbid", "normalized"), _c("ParserFixture", "should_normalize_imdbid"))
def test_should_normalize_imdbid(imdbid: str, normalized: str | None) -> None:
    assert P.normalize_imdb_id(imdbid) == normalized


# -- CrapParserFixture.cs -----------------------------------------------------------------------

@pytest.mark.parametrize("title", _c("CrapParserFixture", "should_not_parse_crap"))
def test_should_not_parse_crap(title: str) -> None:
    assert P.parse_movie_title(title) is None


def test_should_not_parse_md5() -> None:
    hash_ = "CRAPPY TEST SEED"
    success = 0
    for _ in range(100):
        hash_ = hashlib.md5(hash_.encode("utf-8")).hexdigest().upper()  # noqa: S324
        if P.parse_movie_title(hash_) is None:
            success += 1
    assert success == 100


@pytest.mark.parametrize("length", _c("CrapParserFixture", "should_not_parse_random"))
def test_should_not_parse_random(length: int) -> None:
    charset = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
    rng = random.Random(length)  # deterministic stand-in for System.Random
    success = 0
    for _ in range(500):
        value = "".join(charset[rng.randrange(len(charset))] for _ in range(length))
        if P.parse_movie_title(value) is None:
            success += 1
    assert success == 500


@pytest.mark.parametrize("file_name", _c("CrapParserFixture", "should_not_parse_file_name_without_proper_spacing"))
def test_should_not_parse_file_name_without_proper_spacing(file_name: str) -> None:
    assert P.parse_movie_title(file_name) is None


@pytest.mark.parametrize("file_name", _c("CrapParserFixture", "should_not_parse_invalid_release_name"))
def test_should_not_parse_invalid_release_name(file_name: str) -> None:
    assert P.parse_movie_title(file_name) is None


# -- EditionParserFixture.cs --------------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "edition"), _c("EditionParserFixture", "should_parse_edition"))
def test_should_parse_edition(post_title: str, edition: str) -> None:
    assert P.parse_movie_title(post_title).edition == edition


@pytest.mark.parametrize("post_title", _c("EditionParserFixture", "should_not_parse_edition"))
def test_should_not_parse_edition(post_title: str) -> None:
    assert P.parse_movie_title(post_title).edition == ""


# -- HashedReleaseFixture.cs (TestCaseSource; AsOsAgnostic turns C:\Test\x into /C/Test/x) -------

def _os_agnostic(path: str) -> str:
    return "/C" + path[2:].replace("\\", "/") if path.startswith("C:\\") else path.replace("\\", "/")


HASHED_RELEASE_PARSER_CASES = [
    (r"C:\Test\Some.Hashed.Release.2018.720p.WEB-DL.AAC2.0.H.264-Mercury\0e895c37245186812cb08aab1529cf8ee389dd05.mkv", "Some Hashed Release", Quality.WEBDL720p, "Mercury"),
    (r"C:\Test\0e895c37245186812cb08aab1529cf8ee389dd05\Some.Hashed.Release.2018.720p.WEB-DL.AAC2.0.H.264-Mercury.mkv", "Some Hashed Release", Quality.WEBDL720p, "Mercury"),
    (r"C:\Test\Movie.2018.DVDRip.XviD-RADARR\AHFMZXGHEWD660.mkv", "Movie", Quality.DVD, "RADARR"),
    (r"C:\Test\Movie.2018.1080p.BluRay.x264-RADARR\Backup_72023S02-12.mkv", "Movie", Quality.Bluray1080p, "RADARR"),
    (r"C:\Test\Movie.2018.1080p.BluRay.x264\Backup_72023S02-12.mkv", "Movie", Quality.Bluray1080p, None),
    (r"C:\Test\Movie 2018 720p WEB-DL DD5 1 H 264-ECI\123.mkv", "Movie", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\Movie 2018 720p WEB-DL DD5 1 H 264-ECI\abc.mkv", "Movie", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\Movie 2018 720p WEB-DL DD5 1 H 264-ECI\b00bs.mkv", "Movie", Quality.WEBDL720p, "ECI"),
    (r"C:\Test\Movie.Title.2018.720p.HDTV.x264-NZBgeek/cgajsofuejsa501.mkv", "Movie Title", Quality.HDTV720p, "NZBgeek"),
    (r"C:\Test\Movie.2018.1080p.WEB-DL.DD5.1.H264-RARBG\170424_26.mkv", "Movie", Quality.WEBDL1080p, "RARBG"),
    (r"C:\Test\Movie.Title.2018.720p.HDTV.H.264\abc.xyz.af6021c37f7852.mkv", "Movie Title", Quality.HDTV720p, None),
]


@pytest.mark.parametrize(("path", "title", "quality", "release_group"), HASHED_RELEASE_PARSER_CASES)
def test_should_properly_parse_hashed_releases(path: str, title: str, quality: Quality, release_group: str | None) -> None:
    result = P.parse_movie_path(_os_agnostic(path))
    assert result.primary_movie_title == title
    assert result.quality.quality == quality
    assert result.release_group == release_group


# -- NormalizeTitleFixture.cs --------------------------------------------------------------------

@pytest.mark.parametrize(("parsed", "expected"), _c("NormalizeTitleFixture", "should_normalize_series_title"))
def test_should_normalize_series_title(parsed: str, expected: str) -> None:
    assert P.clean_movie_title(parsed) == expected


@pytest.mark.parametrize(("dirty", "clean"), _c("NormalizeTitleFixture", "should_remove_special_characters_and_casing"))
def test_should_remove_special_characters_and_casing(dirty: str, clean: str) -> None:
    assert P.clean_movie_title(dirty) == clean


@pytest.mark.parametrize("word", _c("NormalizeTitleFixture", "should_remove_common_words_from_middle_of_title"))
def test_should_remove_common_words_from_middle_of_title(word: str) -> None:
    for s in ["word.{0}.word", "word {0} word", "word-{0}-word"]:
        assert P.clean_movie_title(s.format(word)) == "wordword"


@pytest.mark.parametrize("word", _c("NormalizeTitleFixture", "should_not_remove_common_words_from_end_of_title"))
def test_should_not_remove_common_words_from_end_of_title(word: str) -> None:
    for s in ["word.word.{0}", "word-word-{0}", "word-word {0}"]:
        assert P.clean_movie_title(s.format(word)) == "wordword" + word.lower()


def test_should_remove_a_from_middle_of_title() -> None:
    for s in ["word.{0}.word", "word {0} word", "word-{0}-word"]:
        assert P.clean_movie_title(s.format("a")) == "wordword"


def test_should_not_remove_a_when_at_start_of_acronym() -> None:
    for s in ["word.{0}.N.K.L.E.word", "word {0} N K L E word", "word-{0}-N-K-L-E-word"]:
        assert P.clean_movie_title(s.format("a")) == "wordankleword"


def test_should_not_remove_a_when_at_end_of_acronym() -> None:
    for s in ["word.N.K.L.E.{0}.word", "word N K L E {0} word", "word-N-K-L-E-{0}-word"]:
        assert P.clean_movie_title(s.format("a")) == "wordnkleaword"


@pytest.mark.parametrize("word", _c("NormalizeTitleFixture", "should_not_remove_common_words_in_the_middle_of_word"))
def test_should_not_remove_common_words_in_the_middle_of_word(word: str) -> None:
    for s in ["word.{0}word", "word {0}word", "word-{0}word", "word{0}.word", "word{0}-word", "word{0}-word"]:
        assert P.clean_movie_title(s.format(word)) == "word" + word.lower() + "word"


@pytest.mark.parametrize(("parsed", "expected"), _c("NormalizeTitleFixture", "should_not_remove_from_the_beginning_of_the_title"))
def test_should_not_remove_from_the_beginning_of_the_title(parsed: str, expected: str) -> None:
    assert P.clean_movie_title(parsed) == expected


@pytest.mark.parametrize("word", _c("NormalizeTitleFixture", "should_not_clean_word_from_beginning_of_string"))
def test_should_not_clean_word_from_beginning_of_string(word: str) -> None:
    for s in ["{0}.word.word", "{0}-word-word", "{0} word word"]:
        assert P.clean_movie_title(s.format(word)) == word + "wordword"


def test_should_not_clean_trailing_a() -> None:
    assert P.clean_movie_title("Tokyo Ghoul A") == "tokyoghoula"


# -- SceneCheckerFixture.cs ----------------------------------------------------------------------

@pytest.mark.parametrize("title", _c("SceneCheckerFixture", "should_return_true_for_scene_names"))
def test_should_return_true_for_scene_names(title: str) -> None:
    assert P.is_scene_title(title) is True


@pytest.mark.parametrize("title", _c("SceneCheckerFixture", "should_return_false_for_non_scene_names"))
def test_should_return_false_for_non_scene_names(title: str) -> None:
    assert P.is_scene_title(title) is False


@pytest.mark.parametrize(("title", "result"), _c("SceneCheckerFixture", "should_correctly_parse_scene_names"))
def test_should_correctly_parse_scene_names(title: str, result: str | None) -> None:
    assert P.get_scene_title(title) == result


# -- SlugParserFixture.cs -----------------------------------------------------------------------

@pytest.mark.parametrize(("value", "result"), _c("SlugParserFixture", "should_replace_accents"))
def test_slug_should_replace_accents(value: str, result: str) -> None:
    assert P.to_url_slug(value) == result


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should_replace_special_characters"))
def test_slug_should_replace_special_characters(value: str) -> None:
    assert P.to_url_slug(value) == "testresult"


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should_lowercase_capitals"))
def test_slug_should_lowercase_capitals(value: str) -> None:
    assert P.to_url_slug(value) == "this-is-a-mixed-case-sensitive-value"


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should_trim_trailing_dashes_and_underscores"))
def test_slug_should_trim_trailing_dashes_and_underscores(value: str) -> None:
    assert P.to_url_slug(value) == "test"


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should_replace_spaces_with_dash"))
def test_slug_should_replace_spaces_with_dash(value: str) -> None:
    assert P.to_url_slug(value) == "test-result"


@pytest.mark.parametrize(("value", "result"), _c("SlugParserFixture", "should_replace_double_occurence"))
def test_slug_should_replace_double_occurence(value: str, result: str) -> None:
    assert P.to_url_slug(value) == result


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should_replace_special_characters_with_dash_when_enabled"))
def test_slug_should_replace_special_characters_with_dash_when_enabled(value: str) -> None:
    assert P.to_url_slug(value, True) == "test-result"


@pytest.mark.parametrize("value", _c("SlugParserFixture", "should__not_replace_special_characters_with_dash_when_disabled"))
def test_slug_should_not_replace_special_characters_with_dash_when_disabled(value: str) -> None:
    assert P.to_url_slug(value, False) == "testresult"


@pytest.mark.parametrize(("value", "trim_list", "result"), _c("SlugParserFixture", "should_trim_trailing_dashes_and_underscores_based_on_list"))
def test_slug_trim_based_on_list(value: str, trim_list: str, result: str) -> None:
    assert P.to_url_slug(value, False, trim_list, "") == result


@pytest.mark.parametrize(("value", "dedupe", "result"), _c("SlugParserFixture", "should_replace_duplicate_characters_based_on_list"))
def test_slug_dedupe_based_on_list(value: str, dedupe: str, result: str) -> None:
    assert P.to_url_slug(value, False, "", dedupe) == result


def test_slug_null_and_empty_parameters() -> None:
    assert P.to_url_slug("test", False, None, "-_") == "test"  # type: ignore[arg-type]
    assert P.to_url_slug("test", False, "-_", None) == "test"  # type: ignore[arg-type]
    assert P.to_url_slug("test", False, "", "-_") == "test"
    assert P.to_url_slug("test", False, "-_", "") == "test"


# -- UrlFixture.cs ----------------------------------------------------------------------------

@pytest.mark.parametrize(("post_title", "title"), _c("UrlFixture", "should_not_parse_url_in_name"))
def test_should_not_parse_url_in_name(post_title: str, title: str) -> None:
    assert P.clean_movie_title(P.parse_movie_title(post_title).movie_title) == P.clean_movie_title(title)


@pytest.mark.parametrize(("title", "expected"), _c("UrlFixture", "should_not_parse_url_in_group"))
def test_should_not_parse_url_in_group(title: str, expected: str | None) -> None:
    assert parse_release_group(title) == expected


# -- ReleaseGroupParserFixture.cs ---------------------------------------------------------------

_RG = "ReleaseGroupParserFixture"
_RG_METHODS = [
    "should_parse_release_group",
    "should_parse_exception_release_group",
    "should_not_include_extension_in_release_group",
    "should_not_include_language_in_release_group",
    "should_not_include_bad_suffix_in_release_group",
    "should_parse_anime_release_groups",
]


@pytest.mark.parametrize(
    ("title", "expected"),
    [pytest.param(*p.values, id=f"{m}-{p.id}") for m in _RG_METHODS for p in _c(_RG, m)],
)
def test_release_group(title: str, expected: str | None) -> None:
    assert parse_release_group(title) == expected


@pytest.mark.parametrize("title", _c(_RG, "should_not_parse_anime_hash_as_release_group"))
def test_should_not_parse_anime_hash_as_release_group(title: str) -> None:
    assert parse_release_group(title) is None
