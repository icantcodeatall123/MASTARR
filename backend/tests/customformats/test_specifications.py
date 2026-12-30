"""Radarr and Sonarr CustomFormats/Specifications/LanguageSpecification/{Single,Multi,Original}LanguageFixture (identical in
both apps, run against both ports), plus checks that TRaSH Guides JSON builds and matches.
"""

from __future__ import annotations

from typing import Any

import pytest

from mastarr.customformats import calculation
from mastarr.customformats import specifications as cf
from mastarr.decisions.core import megabytes
from mastarr.parser.movie.languages import Language as MovieLanguage
from mastarr.parser.tv.languages import Language as TvLanguage

LANGUAGE_SPECS = [(cf.MovieLanguageSpecification, MovieLanguage), (cf.TvLanguageSpecification, TvLanguage)]


def language_input(lang: Any, *languages: str) -> cf.CustomFormatInput:
    return cf.CustomFormatInput(
        release_title="Title1",
        filename="Movie.Title.2024",
        size=megabytes(100),
        original_language=lang.English,
        languages=[getattr(lang, name) for name in languages],
    )


def language_spec(spec_cls: type[cf.CustomFormatSpecification], value: Any, negate: bool, except_language: bool = False) -> cf.CustomFormatSpecification:
    return spec_cls(name="Language", negate=negate, value=value.id, exceptLanguage=except_language)


# (value, negate, except_language, expected) per fixture
SINGLE = [
    ("French", False, False, True),  # should_match_same_language
    ("Spanish", False, False, False),  # should_not_match_different_language
    ("French", True, False, False),  # should_not_match_negated_same_language
    ("Spanish", True, False, True),  # should_match_negated_different_language
    ("French", True, True, True),  # should_match_negated_except_language_if_language_is_only_present_language
]
MULTI = [
    ("French", False, False, True),  # should_match_one_language
    ("French", False, True, True),  # should_match_language_if_other_languages_are_present
    ("Original", False, True, True),  # should_match_language_if_not_original_language_is_present
    ("Spanish", False, False, False),  # should_not_match_different_language
    ("French", True, False, False),  # should_not_match_negated_when_one_language_matches
    ("Spanish", True, False, True),  # should_not_match_negated_when_all_languages_do_not_match
    ("Spanish", True, True, False),  # should_not_match_negate_language_if_other_languages_are_present
]
ORIGINAL = [
    (("English",), True, False),  # should_not_match_negated_same_single_language
    (("English",), False, True),  # should_match_same_single_language
    (("French",), False, False),  # should_not_match_different_single_language
    (("French",), True, True),  # should_match_negated_different_single_language
]


@pytest.mark.parametrize(("spec_cls", "lang"), LANGUAGE_SPECS)
@pytest.mark.parametrize(("value", "negate", "except_language", "expected"), SINGLE)
def test_single_language(spec_cls, lang, value: str, negate: bool, except_language: bool, expected: bool) -> None:  # type: ignore[no-untyped-def]
    spec = language_spec(spec_cls, getattr(lang, value), negate, except_language)
    assert spec.is_satisfied_by(language_input(lang, "French")) is expected


@pytest.mark.parametrize(("spec_cls", "lang"), LANGUAGE_SPECS)
@pytest.mark.parametrize(("value", "negate", "except_language", "expected"), MULTI)
def test_multi_language(spec_cls, lang, value: str, negate: bool, except_language: bool, expected: bool) -> None:  # type: ignore[no-untyped-def]
    spec = language_spec(spec_cls, getattr(lang, value), negate, except_language)
    assert spec.is_satisfied_by(language_input(lang, "English", "French")) is expected


@pytest.mark.parametrize(("spec_cls", "lang"), LANGUAGE_SPECS)
@pytest.mark.parametrize(("languages", "negate", "expected"), ORIGINAL)
def test_original_language(spec_cls, lang, languages: tuple[str, ...], negate: bool, expected: bool) -> None:  # type: ignore[no-untyped-def]
    spec = language_spec(spec_cls, lang.Original, negate)
    assert spec.is_satisfied_by(language_input(lang, *languages)) is expected


# -- TRaSH Guides JSON ---------------------------------------------------------------------------------------

# Shapes as published by TRaSH Guides (docs/json/radarr/cf/*.json), trimmed to the conditions under test.
TRASH_X265_HD = {
    "trash_id": "dc98083864ea246d05a42df0d05f81cc",
    "name": "x265 (HD)",
    "includeCustomFormatWhenRenaming": False,
    "specifications": [
        {"name": "x265/HEVC", "implementation": "ReleaseTitleSpecification", "negate": False, "required": True, "fields": {"value": "[xh][ ._-]?265|\\bHEVC(\\b|\\d)"}},
        {"name": "Not 2160p", "implementation": "ResolutionSpecification", "negate": True, "required": True, "fields": {"value": 2160}},
    ],
}
TRASH_REMUX_TIER = {
    "name": "Remux Tier 01",
    "includeCustomFormatWhenRenaming": False,
    "specifications": [
        {"name": "Remux", "implementation": "QualityModifierSpecification", "negate": False, "required": True, "fields": {"value": 5}},
        {"name": "3L", "implementation": "ReleaseGroupSpecification", "negate": False, "required": False, "fields": {"value": "^(3L)$"}},
        {"name": "BiZKiT", "implementation": "ReleaseGroupSpecification", "negate": False, "required": False, "fields": {"value": "^(BiZKiT)$"}},
    ],
}


def trash_format(format_id: int, data: dict[str, Any], media_type: str = "movie") -> calculation.CustomFormat:
    return calculation.CustomFormat(format_id, data["name"], [cf.build(media_type, s) for s in data["specifications"]])


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Movie.Title.2010.1080p.BluRay.x265-GROUP", ["x265 (HD)"]),
        ("Movie.Title.2010.2160p.UHD.BluRay.x265-GROUP", []),
        ("Movie.Title.2010.1080p.BluRay.x264-GROUP", []),
        ("Movie.Title.2010.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-BiZKiT", ["Remux Tier 01"]),
        ("Movie.Title.2010.1080p.BluRay.REMUX.AVC.DTS-HD.MA.5.1-OTHER", []),
    ],
)
def test_trash_formats_match_movie_releases(title: str, expected: list[str]) -> None:
    formats = [trash_format(1, TRASH_X265_HD), trash_format(2, TRASH_REMUX_TIER)]
    source = calculation.movie_input(calculation.movie_parse(title), 0, 0, [])
    assert [f.name for f in calculation.parse_custom_formats(source, formats)] == expected


def test_fields_may_be_a_list_like_the_radarr_api() -> None:
    spec = cf.build("movie", {"name": "x", "implementation": "SizeSpecification", "fields": [{"name": "min", "value": 1}, {"name": "max", "value": 9}]})
    assert (spec.min, spec.max) == (1, 9)


def test_unknown_condition_is_rejected() -> None:
    with pytest.raises(cf.UnknownConditionError):
        cf.build("movie", {"name": "x", "implementation": "NopeSpecification", "fields": {}})


def test_tv_has_no_movie_only_conditions() -> None:
    with pytest.raises(cf.UnknownConditionError):
        cf.build("tv", {"name": "x", "implementation": "EditionSpecification", "fields": {"value": "IMAX"}})
