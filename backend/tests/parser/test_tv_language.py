"""Ported from Sonarr: src/NzbDrone.Core.Test/ParserTests/{LanguageParserFixture,IsoLanguagesFixture}.cs"""

from __future__ import annotations

from collections import Counter

import pytest

from mastarr.parser.tv import language_parser as LP
from mastarr.parser.tv.languages import IsoLanguages, Language
from mastarr.parser.tv.parser import parse_title
from tests.parser.porting import cases

APP, FX = "sonarr", "LanguageParserFixture"

# LanguageParser.ParseLanguages(postTitle).Should().Contain(Language.X)
_CONTAINS = {
    "should_parse_language_unknown": "Unknown",
    "should_parse_language_english": "English",
    "should_parse_language_french": "French",
    "should_parse_language_spanish": "Spanish",
    "should_parse_language_german": "German",
    "should_parse_language_italian": "Italian",
    "should_parse_language_danish": "Danish",
    "should_parse_language_dutch": "Dutch",
    "should_parse_language_japanese": "Japanese",
    "should_parse_language_icelandic": "Icelandic",
    "should_parse_language_chinese": "Chinese",
    "should_parse_language_korean": "Korean",
    "should_parse_language_latvian": "Latvian",
    "should_parse_language_russian": "Russian",
    "should_parse_language_polish": "Polish",
    "should_parse_language_vietnamese": "Vietnamese",
    "should_parse_language_swedish": "Swedish",
    "should_parse_language_norwegian": "Norwegian",
    "should_parse_language_finnish": "Finnish",
    "should_parse_language_turkish": "Turkish",
    "should_parse_language_portuguese": "Portuguese",
    "should_parse_language_flemish": "Flemish",
    "should_parse_language_greek": "Greek",
    "should_parse_language_hungarian": "Hungarian",
    "should_parse_language_hebrew": "Hebrew",
    "should_parse_language_lithuanian": "Lithuanian",
    "should_parse_language_czech": "Czech",
    "should_parse_language_arabic": "Arabic",
    "should_parse_language_hindi": "Hindi",
    "should_parse_language_bulgarian": "Bulgarian",
    "should_parse_language_malayalam": "Malayalam",
    "should_parse_language_ukrainian": "Ukrainian",
    "should_parse_language_slovak": "Slovak",
    "should_parse_language_thai": "Thai",
    "should_parse_language_portuguese_brazil": "PortugueseBrazil",
    "should_parse_language_spanish_latino": "SpanishLatino",
    "should_parse_language_romanian": "Romanian",
    "should_parse_language_catalan": "Catalan",
    "should_parse_language_urdu": "Urdu",
    "should_parse_language_romansh": "Romansh",
    "should_parse_language_georgian": "Georgian",
    "should_parse_language_irish": "Irish",
}

# LanguageParser.ParseLanguages(postTitle).Should().BeEquivalentTo(...)
_EQUIVALENT = {
    "should_parse_language_french_english": None,  # Contain(French) and Contain(English)
    "should_parse_hindi_and_english": ["Hindi", "English"],
    "should_parse_spanish_and_catalan": ["Spanish", "Catalan"],
    "should_parse_english_spanish_and_catalan": ["English", "Spanish", "Catalan"],
    "should_parse_language_russian_and_georgian": ["Russian", "Georgian"],
    "should_parse_language_english_french_german_italian_portuguese_spanish": ["English", "French", "German", "Italian", "Portuguese", "Spanish"],
}

# Parser.ParseTitle(postTitle).Languages: exact count + contains
_TITLE_LANGS = {
    "should_add_original_language_to_german_release_with_dl_tag": ["German", "Original"],
    "should_not_add_original_language_to_german_release_when_title_contains_web_dl": ["German"],
    "should_add_original_language_and_english_to_german_release_with_ml_tag": ["German", "Original", "English"],
    "should_parse_original_title_from_release_name": ["Original"],
    "should_parse_english_and_ukranian": ["Ukrainian", "English"],
    "should_parse_turkish_and_ukranian": ["Ukrainian", "Turkish"],
    "should_parse_azerbaijani": ["Azerbaijani"],
    "should_parse_uzbek": ["Uzbek"],
}


@pytest.mark.parametrize(
    ("post_title", "expected"),
    [pytest.param(*p.values, lang, id=f"{m}-{p.id}") for m, lang in _CONTAINS.items() for p in cases(APP, FX, m)],
)
def test_language_contains(post_title: str, expected: str) -> None:
    assert getattr(Language, expected) in LP.parse_languages(post_title)


@pytest.mark.parametrize("post_title", cases(APP, FX, "should_parse_language_french_english"))
def test_should_parse_language_french_english(post_title: str) -> None:
    result = LP.parse_languages(post_title)
    assert Language.French in result and Language.English in result


@pytest.mark.parametrize(
    ("post_title", "expected"),
    [pytest.param(*p.values, langs, id=f"{m}-{p.id}") for m, langs in _EQUIVALENT.items() if langs for p in cases(APP, FX, m)],
)
def test_language_equivalent(post_title: str, expected: list[str]) -> None:
    result = LP.parse_languages(post_title)
    assert Counter(result) == Counter(getattr(Language, n) for n in expected)


@pytest.mark.parametrize(
    ("post_title", "expected"),
    [pytest.param(*p.values, langs, id=f"{m}-{p.id}") for m, langs in _TITLE_LANGS.items() for p in cases(APP, FX, m)],
)
def test_title_languages(post_title: str, expected: list[str]) -> None:
    langs = parse_title(post_title).languages
    assert len(langs) == len(expected)
    for name in expected:
        assert getattr(Language, name) in langs


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [pytest.param(*p.values, Language.Unknown, id=p.id) for p in cases(APP, FX, "should_parse_subtitle_language_unknown")]
    + [pytest.param(*p.values, Language.English, id=p.id) for p in cases(APP, FX, "should_parse_subtitle_language_english")],
)
def test_subtitle_language(file_name: str, expected: Language) -> None:
    assert LP.parse_subtitle_language(file_name) == expected


@pytest.mark.parametrize(("post_title", "expected_tags", "expected_title", "expected_language"), cases(APP, FX, "should_parse_title_and_tags"))
def test_should_parse_title_and_tags(post_title: str, expected_tags: list[str], expected_title: str | None, expected_language: str) -> None:
    info = LP.parse_subtitle_language_information(post_title)
    assert sorted(info.language_tags) == sorted(expected_tags)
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
    "should_lookup_cze_via_alternate_iso_code_mapping": "Czech",
    "should_return_urdu": "Urdu",
    "should_return_romansh": "Romansh",
    "should_return_georgian": "Georgian",
    "should_return_irish": "Irish",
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
