"""Ported from Sonarr: src/NzbDrone.Core.Test/ParserTests/{QualityParserFixture,ExtendedQualityParserRegex,AnimeVersionFixture}.cs"""

from __future__ import annotations

import pytest

from mastarr.parser.tv.qualities import Quality, QualityDetectionSource, QualitySource
from mastarr.parser.tv.quality_parser import Resolution, parse_quality
from tests.parser.porting import cases

REFS = {"Quality": Quality, "QualitySource": QualitySource, "Resolution": Resolution}
APP, FX = "sonarr", "QualityParserFixture"


def _c(method: str, fixture: str = FX):  # noqa: ANN202
    return cases(APP, fixture, method, REFS)


def parse_and_verify_quality(title: str, quality: Quality, proper: bool) -> None:
    result = parse_quality(title)
    assert result.quality == quality
    assert result.revision.version == (2 if proper else 1)


_QUALITY_METHODS = {
    "should_parse_sdtv_quality": Quality.SDTV,
    "should_parse_dvd_quality": Quality.DVD,
    "should_parse_webdl480p_quality": Quality.WEBDL480p,
    "should_parse_bluray480p_quality": Quality.Bluray480p,
    "should_parse_webrip480p_quality": Quality.WEBRip480p,
    "should_parse_bluray576p_quality": Quality.Bluray576p,
    "should_parse_hdtv720p_quality": Quality.HDTV720p,
    "should_parse_hdtv1080p_quality": Quality.HDTV1080p,
    "should_parse_hdtv2160p_quality": Quality.HDTV2160p,
    "should_parse_webdl720p_quality": Quality.WEBDL720p,
    "should_parse_webrip720p_quality": Quality.WEBRip720p,
    "should_parse_webdl1080p_quality": Quality.WEBDL1080p,
    "should_parse_webrip1080p_quality": Quality.WEBRip1080p,
    "should_parse_webdl2160p_quality": Quality.WEBDL2160p,
    "should_parse_webrip2160p_quality": Quality.WEBRip2160p,
    "should_parse_bluray720p_quality": Quality.Bluray720p,
    "should_parse_bluray1080p_quality": Quality.Bluray1080p,
    "should_parse_bluray1080p_remux_quality": Quality.Bluray1080pRemux,
    "should_parse_bluray2160p_quality": Quality.Bluray2160p,
    "should_parse_bluray2160p_remux_quality": Quality.Bluray2160pRemux,
    "should_parse_raw_quality": Quality.RAWHD,
    "quality_parse": Quality.Unknown,
}


@pytest.mark.parametrize(
    ("title", "proper", "quality"),
    [pytest.param(*p.values, q, id=f"{m}-{p.id}") for m, q in _QUALITY_METHODS.items() for p in _c(m)],
)
def test_quality_methods(title: str, proper: bool, quality: Quality) -> None:
    parse_and_verify_quality(title, quality, proper)


SELF_QUALITY_PARSER_CASES = [
    Quality.SDTV, Quality.DVD, Quality.WEBDL480p, Quality.Bluray480p, Quality.Bluray576p, Quality.HDTV720p,
    Quality.HDTV1080p, Quality.HDTV2160p, Quality.WEBDL720p, Quality.WEBDL1080p, Quality.WEBDL2160p,
    Quality.Bluray720p, Quality.Bluray1080p, Quality.Bluray2160p, Quality.Bluray1080pRemux, Quality.Bluray2160pRemux,
]  # fmt: skip


@pytest.mark.parametrize("quality", SELF_QUALITY_PARSER_CASES, ids=str)
def test_parsing_our_own_quality_enum_name(quality: Quality) -> None:
    assert parse_quality(f"My series S01E01 [{quality.name}]").quality == quality


OTHER_SOURCE_QUALITY_PARSER_CASES = [
    ("SD TV", Quality.SDTV),
    ("SD DVD", Quality.DVD),
    ("480p WEB-DL", Quality.WEBDL480p),
    ("HD TV", Quality.HDTV720p),
    ("1080p HD TV", Quality.HDTV1080p),
    ("2160p HD TV", Quality.HDTV2160p),
    ("720p WEB-DL", Quality.WEBDL720p),
    ("1080p WEB-DL", Quality.WEBDL1080p),
    ("2160p WEB-DL", Quality.WEBDL2160p),
    ("720p BluRay", Quality.Bluray720p),
    ("1080p BluRay", Quality.Bluray1080p),
    ("2160p BluRay", Quality.Bluray2160p),
    ("1080p Remux", Quality.Bluray1080pRemux),
    ("2160p Remux", Quality.Bluray2160pRemux),
]


@pytest.mark.parametrize(("quality_string", "quality"), OTHER_SOURCE_QUALITY_PARSER_CASES)
def test_should_parse_quality_from_other_source(quality_string: str, quality: Quality) -> None:
    for c in ["-", ".", " ", "_"]:
        parse_and_verify_quality(f"My series S01E01 {quality_string.replace(' ', c)}", quality, False)


_DETECTION = {
    "should_parse_full_quality_from_name": (QualityDetectionSource.Name, QualityDetectionSource.Name),
    "should_parse_resolution_from_name": (QualityDetectionSource.Unknown, QualityDetectionSource.Name),
    "should_parse_source_from_name": (QualityDetectionSource.Name, QualityDetectionSource.Unknown),
    "should_parse_quality_from_extension": (QualityDetectionSource.Extension, QualityDetectionSource.Extension),
    "should_parse_resolution_from_name_and_source_from_extension": (QualityDetectionSource.Extension, QualityDetectionSource.Name),
}


@pytest.mark.parametrize(
    ("title", "source", "resolution"),
    [pytest.param(*p.values, s, r, id=f"{m}-{p.id}") for m, (s, r) in _DETECTION.items() for p in _c(m)],
)
def test_detection_source(title: str, source: QualityDetectionSource, resolution: QualityDetectionSource) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == source
    assert result.resolution_detection_source == resolution


@pytest.mark.parametrize(("title", "is_repack", "version"), _c("should_be_able_to_parse_repack"))
def test_should_be_able_to_parse_repack(title: str, is_repack: bool, version: int) -> None:
    result = parse_quality(title)
    assert result.revision.version == version
    assert result.revision.is_repack == is_repack


@pytest.mark.parametrize(("title", "version"), _c("should_be_able_to_parse_anime_version"))
def test_should_be_able_to_parse_anime_version(title: str, version: int) -> None:
    assert parse_quality(title).revision.version == version


@pytest.mark.parametrize(("title", "reality"), _c("should_parse_reality_from_title", "ExtendedQualityParserRegex"))
def test_should_parse_reality_from_title(title: str, reality: int) -> None:
    assert parse_quality(title).revision.real == reality


@pytest.mark.parametrize(("title", "version"), _c("should_parse_version_from_title", "ExtendedQualityParserRegex"))
def test_should_parse_version_from_title(title: str, version: int) -> None:
    assert parse_quality(title).revision.version == version


@pytest.mark.parametrize(("title", "version"), _c("should_be_able_to_parse_repack", "AnimeVersionFixture"))
def test_anime_version(title: str, version: int) -> None:
    assert parse_quality(title).revision.version == version
