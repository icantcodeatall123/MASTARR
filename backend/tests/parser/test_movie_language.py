"""Ported from Radarr: src/NzbDrone.Core.Test/ParserTests/{LanguageParserFixture,IsoLanguagesFixture}.cs"""

from __future__ import annotations

import pytest

from mastarr.parser.movie import language_parser as LP
from mastarr.parser.movie.languages import IsoLanguages, Language
from mastarr.parser.movie.parser import parse_movie_title
from tests.parser.porting import cases

APP, FX = "radarr", "LanguageParserFixture"
REFS = {"Language": Language}

# method -> (how the title is parsed, expected language attr). Mirrors each C# method body:
#   "dir": ParseMovieTitle(postTitle, true).Languages contains
#   "title": ParseMovieTitle(postTitle).Languages contains
#   "languages": LanguageParser.ParseLanguages(postTitle) contains
_CONTAINS = {
    "should_parse_language_english": ("dir", ["English"]),
    "should_parse_language_unknown": ("dir", ["Unknown"]),
    "should_parse_language_french": ("dir", ["French"]),
    "should_parse_language_french_english": ("dir", ["French", "English"]),
    "should_parse_language_spanish": ("dir", ["Spanish"]),
    "should_parse_language_german": ("dir", ["German"]),
    "should_parse_language_italian": ("dir", ["Italian"]),
    "should_parse_language_danish": ("dir", ["Danish"]),
    "should_parse_language_dutch": ("dir", ["Dutch"]),
    "should_parse_language_japanese": ("dir", ["Japanese"]),
    "should_parse_language_icelandic": ("dir", ["Icelandic"]),
    "should_parse_language_chinese": ("dir", ["Chinese"]),
    "should_parse_language_russian": ("dir", ["Russian"]),
    "should_parse_language_romanian": ("dir", ["Romanian"]),
    "should_parse_language_hindi": ("dir", ["Hindi"]),
    "should_parse_language_thai": ("dir", ["Thai"]),
    "should_parse_language_bulgarian": ("dir", ["Bulgarian"]),
    "should_parse_language_brazilian_portuguese": ("dir", ["PortugueseBR"]),
    "should_parse_language_polish": ("dir", ["Polish"]),
    "should_parse_language_polish_subbed": ("dir", ["Unknown"]),
    "should_parse_language_vietnamese": ("dir", ["Vietnamese"]),
    "should_parse_language_swedish": ("dir", ["Swedish"]),
    "should_parse_language_norwegian": ("dir", ["Norwegian"]),
    "should_parse_language_finnish": ("dir", ["Finnish"]),
    "should_parse_language_turkish": ("dir", ["Turkish"]),
    "should_parse_language_portuguese": ("dir", ["Portuguese"]),
    "should_parse_language_flemish": ("dir", ["Flemish"]),
    "should_parse_language_greek": ("dir", ["Greek"]),
    "should_parse_language_korean": ("dir", ["Korean"]),
    "should_parse_language_hungarian": ("dir", ["Hungarian"]),
    "should_parse_language_hebrew": ("dir", ["Hebrew"]),
    "should_parse_language_lithuanian": ("dir", ["Lithuanian"]),
    "should_parse_language_czech": ("dir", ["Czech"]),
    "should_parse_language_arabic": ("title", ["Arabic"]),
    "should_parse_language_ukrainian": ("dir", ["Ukrainian"]),
    "should_parse_language_ukrainian_multi": ("dir", ["Ukrainian"]),
    "should_parse_language_persian": ("title", ["Persian"]),
    "should_parse_language_bengali": ("title", ["Bengali"]),
    "should_parse_language_telugu": ("title", ["Telugu"]),
    "should_parse_language_slovak": ("title", ["Slovak"]),
    "should_parse_language_latvian": ("title", ["Latvian"]),
    "should_parse_language_catalan": ("dir", ["Catalan"]),
    "should_parse_language_malayalam": ("languages", ["Malayalam"]),
    "should_parse_language_kannada": ("languages", ["Kannada"]),
    "should_parse_language_albanian": ("languages", ["Albanian"]),
    "should_parse_language_afrikaans": ("languages", ["Afrikaans"]),
    "should_parse_language_marathi": ("languages", ["Marathi"]),
    "should_parse_language_tagalog": ("languages", ["Tagalog"]),
    "should_parse_language_urdu": ("languages", ["Urdu"]),
    "should_parse_language_romansh": ("languages", ["Romansh"]),
    "should_parse_language_mongolian": ("languages", ["Mongolian"]),
    "should_parse_language_georgian": ("languages", ["Georgian"]),
}


def _languages(mode: str, title: str) -> list[Language]:
    if mode == "languages":
        return LP.parse_languages(title)
    return parse_movie_title(title, mode == "dir").languages


@pytest.mark.parametrize(
    ("mode", "post_title", "expected"),
    [
        pytest.param(mode, *p.values, expected, id=f"{m}-{p.id}")
        for m, (mode, expected) in _CONTAINS.items()
        for p in cases(APP, FX, m, REFS)
    ],
)
def test_language_contains(mode: str, post_title: str, expected: list[str]) -> None:
    result = _languages(mode, post_title)
    for name in expected:
        assert getattr(Language, name) in result


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_parse_language_spanish_latino", REFS))
def test_should_parse_language_spanish_latino(post_title: str) -> None:
    assert LP.parse_languages(post_title)[0].id == Language.SpanishLatino.id


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [pytest.param(*p.values, Language.English, id=p.id) for p in cases(APP, FX, "should_parse_subtitle_language_english")]
    + [pytest.param(*p.values, Language.English, id=p.id) for p in cases(APP, FX, "should_parse_subtitle_language")]
    + [pytest.param(*p.values, Language.Unknown, id=p.id) for p in cases(APP, FX, "should_parse_subtitle_language_unknown")],
)
def test_subtitle_language(file_name: str, expected: Language) -> None:
    assert LP.parse_subtitle_language(file_name) == expected


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_add_original_language_to_german_release_with_dl_tag"))
def test_should_add_original_language_to_german_release_with_dl_tag(post_title: str) -> None:
    langs = parse_movie_title(post_title).languages
    assert len(langs) == 2
    assert Language.German in langs and Language.Original in langs


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_not_add_original_language_to_german_release_when_title_contains_web_dl"))
def test_should_not_add_original_language_when_web_dl(post_title: str) -> None:
    langs = parse_movie_title(post_title).languages
    assert langs == [Language.German]


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_parse_original_title_from_release_name"))
def test_should_parse_original_title_from_release_name(post_title: str) -> None:
    langs = parse_movie_title(post_title).languages
    assert langs == [Language.Original]


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_add_original_language_and_english_to_german_release_with_ml_tag"))
def test_should_add_original_and_english_with_ml_tag(post_title: str) -> None:
    langs = parse_movie_title(post_title).languages
    assert len(langs) == 3
    assert Language.German in langs and Language.Original in langs and Language.English in langs


@pytest.mark.parametrize(("post_title", "expected_tags", "expected_title", "expected_language"), cases(APP, FX, "should_parse_title_and_tags"))
def test_should_parse_title_and_tags(post_title: str, expected_tags: list[str], expected_title: str | None, expected_language: str) -> None:
    info = LP.parse_subtitle_language_information(post_title)
    assert sorted(info.language_tags) == sorted(expected_tags)  # BeEquivalentTo ignores order
    assert info.title == expected_title
    assert info.language == Language.find_by_name(expected_language)


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_not_parse_false_title"))
def test_should_not_parse_false_title(post_title: str) -> None:
    info = LP.parse_subtitle_language_information(post_title)
    assert info.language == Language.Unknown
    assert info.language_tags == []
    assert info.raw_title is None


# -- IsoLanguagesFixture.cs ---------------------------------------------------------------------

_ISO = {
    "should_return_iso_language_for_English": "English",
    "should_return_portuguese": "Portuguese",
    "should_return_telugu": "Telugu",
    "should_return_afrikaans": "Afrikaans",
    "should_return_marathi": "Marathi",
    "should_return_tagalog": "Tagalog",
    "should_return_urdu": "Urdu",
    "should_return_romansh": "Romansh",
    "should_return_mongolian": "Mongolian",
    "should_return_bengali": "Bengali",
    "should_return_georgian": "Georgian",
}


@pytest.mark.parametrize(
    ("iso_code", "expected"),
    [pytest.param(*p.values, lang, id=f"{m}-{p.id}") for m, lang in _ISO.items() for p in cases(APP, "IsoLanguagesFixture", m)],
)
def test_iso_language_find(iso_code: str, expected: str) -> None:
    assert IsoLanguages.find(iso_code).language == getattr(Language, expected)


@pytest.mark.parametrize(
    "iso_code",
    cases(APP, "IsoLanguagesFixture", "unknown_or_invalid_code_should_return_null")
    + cases(APP, "IsoLanguagesFixture", "should_not_return_portuguese"),
)
def test_iso_language_returns_null(iso_code: str) -> None:
    assert IsoLanguages.find(iso_code) is None
