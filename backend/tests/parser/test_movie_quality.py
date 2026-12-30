"""Ported from Radarr: src/NzbDrone.Core.Test/ParserTests/{QualityParserFixture,ExtendedQualityParserRegex,AnimeVersionFixture}.cs"""

from __future__ import annotations

import pytest

from mastarr.parser.movie.qualities import Modifier, Quality, QualityDetectionSource, QualitySource
from mastarr.parser.movie.quality_parser import Resolution, parse_quality
from tests.parser.porting import cases

REFS = {"Quality": Quality, "QualitySource": QualitySource, "Resolution": Resolution, "Modifier": Modifier}
APP, FX = "radarr", "QualityParserFixture"


def _c(method: str, fixture: str = FX):  # noqa: ANN202
    return cases(APP, fixture, method, REFS)


def parse_and_verify_quality(title: str, source: QualitySource, proper: bool, resolution: Resolution, modifier: Modifier = Modifier.NONE) -> None:
    result = parse_quality(title)
    if resolution != Resolution.Unknown:
        assert result.quality.resolution == int(resolution)
    assert result.quality.source == source
    if modifier != Modifier.NONE:
        assert result.quality.modifier == modifier
    version = 2 if proper else 1
    assert result.revision.version == version


# (method, source, resolution, modifier, has_proper_arg)
_QUALITY_METHODS = [
    ("should_parse_ts", QualitySource.TELESYNC, Resolution.R720p, Modifier.NONE, True),
    ("should_parse_cam", QualitySource.CAM, Resolution.Unknown, Modifier.NONE, True),
    ("should_parse_sdtv_quality", QualitySource.TV, Resolution.R480p, Modifier.NONE, True),
    ("should_parse_dvd_quality", QualitySource.DVD, Resolution.Unknown, Modifier.NONE, True),
    ("should_parse_dvdr_quality", QualitySource.DVD, Resolution.R480p, Modifier.REMUX, True),
    ("should_parse_webdl480p_quality", QualitySource.WEBDL, Resolution.R480p, Modifier.NONE, True),
    ("should_parse_webrip480p_quality", QualitySource.WEBRIP, Resolution.R480p, Modifier.NONE, True),
    ("should_parse_bluray480p_quality", QualitySource.BLURAY, Resolution.R480p, Modifier.NONE, True),
    ("should_parse_hdtv720p_quality", QualitySource.TV, Resolution.R720p, Modifier.NONE, True),
    ("should_parse_hdtv1080p_quality", QualitySource.TV, Resolution.R1080p, Modifier.NONE, True),
    ("should_parse_hdtv2160p_quality", QualitySource.TV, Resolution.R2160p, Modifier.NONE, True),
    ("should_parse_webdl720p_quality", QualitySource.WEBDL, Resolution.R720p, Modifier.NONE, True),
    ("should_parse_webrip720p_quality", QualitySource.WEBRIP, Resolution.R720p, Modifier.NONE, True),
    ("should_parse_webdl1080p_quality", QualitySource.WEBDL, Resolution.R1080p, Modifier.NONE, True),
    ("should_parse_webrip1080p_quality", QualitySource.WEBRIP, Resolution.R1080p, Modifier.NONE, True),
    ("should_parse_webdl2160p_quality", QualitySource.WEBDL, Resolution.R2160p, Modifier.NONE, True),
    ("should_parse_webrip2160p_quality", QualitySource.WEBRIP, Resolution.R2160p, Modifier.NONE, True),
    ("should_parse_bluray720p_quality", QualitySource.BLURAY, Resolution.R720p, Modifier.NONE, True),
    ("should_parse_bluray1080p_quality", QualitySource.BLURAY, Resolution.R1080p, Modifier.NONE, True),
    ("should_parse_bluray2160p_quality", QualitySource.BLURAY, Resolution.R2160p, Modifier.NONE, True),
    ("should_parse_bluray576p_quality", QualitySource.BLURAY, Resolution.R576p, Modifier.NONE, False),
    ("should_parse_remux720p_as_bluray720p_quality", QualitySource.BLURAY, Resolution.R720p, Modifier.NONE, False),
    ("should_parse_remux1080p_quality", QualitySource.BLURAY, Resolution.R1080p, Modifier.REMUX, False),
    ("should_parse_remux2160p_quality", QualitySource.BLURAY, Resolution.R2160p, Modifier.REMUX, False),
    ("should_parse_brdisk_1080p_quality", QualitySource.BLURAY, Resolution.R1080p, Modifier.BRDISK, False),
    ("should_parse_raw_quality", QualitySource.TV, Resolution.R1080p, Modifier.RAWHD, True),
    ("quality_parse", QualitySource.UNKNOWN, Resolution.Unknown, Modifier.NONE, True),
]


def _quality_params():  # noqa: ANN202
    out = []
    for method, source, resolution, modifier, has_proper in _QUALITY_METHODS:
        for p in _c(method):
            title = p.values[0]
            proper = p.values[1] if has_proper else False
            out.append(pytest.param(title, source, proper, resolution, modifier, id=f"{method}-{p.id}", marks=p.marks))
    return out


@pytest.mark.parametrize(("title", "source", "proper", "resolution", "modifier"), _quality_params())
def test_quality_methods(title: str, source: QualitySource, proper: bool, resolution: Resolution, modifier: Modifier) -> None:
    parse_and_verify_quality(title, source, proper, resolution, modifier)


OTHER_SOURCE_QUALITY_PARSER_CASES = [
    ("SD TV", QualitySource.TV, Resolution.R480p, Modifier.NONE),
    ("SD DVD", QualitySource.DVD, Resolution.Unknown, Modifier.NONE),
    ("480p WEB-DL", QualitySource.WEBDL, Resolution.R480p, Modifier.NONE),
    ("HD TV", QualitySource.TV, Resolution.R720p, Modifier.NONE),
    ("1080p HD TV", QualitySource.TV, Resolution.R1080p, Modifier.NONE),
    ("2160p HD TV", QualitySource.TV, Resolution.R2160p, Modifier.NONE),
    ("720p WEB-DL", QualitySource.WEBDL, Resolution.R720p, Modifier.NONE),
    ("1080p WEB-DL", QualitySource.WEBDL, Resolution.R1080p, Modifier.NONE),
    ("2160p WEB-DL", QualitySource.WEBDL, Resolution.R2160p, Modifier.NONE),
    ("720p BluRay", QualitySource.BLURAY, Resolution.R720p, Modifier.NONE),
    ("1080p BluRay", QualitySource.BLURAY, Resolution.R1080p, Modifier.NONE),
    ("2160p BluRay", QualitySource.BLURAY, Resolution.R2160p, Modifier.NONE),
    ("1080p Remux", QualitySource.BLURAY, Resolution.R1080p, Modifier.REMUX),
    ("2160p Remux", QualitySource.BLURAY, Resolution.R2160p, Modifier.REMUX),
]


@pytest.mark.parametrize(("quality_string", "source", "resolution", "modifier"), OTHER_SOURCE_QUALITY_PARSER_CASES)
def test_should_parse_quality_from_other_source(quality_string: str, source: QualitySource, resolution: Resolution, modifier: Modifier) -> None:
    for c in ["-", ".", " ", "_"]:
        title = f"My series S01E01 {quality_string.replace(' ', c)}"
        parse_and_verify_quality(title, source, False, resolution, modifier)


@pytest.mark.parametrize("title", _c("should_parse_full_quality_from_name"))
def test_should_parse_full_quality_from_name(title: str) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == QualityDetectionSource.Name
    assert result.resolution_detection_source == QualityDetectionSource.Name


@pytest.mark.parametrize("title", _c("should_parse_resolution_from_name"))
def test_should_parse_resolution_from_name(title: str) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == QualityDetectionSource.Unknown
    assert result.resolution_detection_source == QualityDetectionSource.Name


@pytest.mark.parametrize("title", _c("should_parse_source_from_name"))
def test_should_parse_source_from_name(title: str) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == QualityDetectionSource.Name
    assert result.resolution_detection_source == QualityDetectionSource.Unknown


@pytest.mark.parametrize("title", _c("should_parse_quality_from_extension"))
def test_should_parse_quality_from_extension(title: str) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == QualityDetectionSource.Extension
    assert result.resolution_detection_source == QualityDetectionSource.Extension


@pytest.mark.parametrize("title", _c("should_parse_resolution_from_name_and_source_from_extension"))
def test_should_parse_resolution_from_name_and_source_from_extension(title: str) -> None:
    result = parse_quality(title)
    assert result.source_detection_source == QualityDetectionSource.Extension
    assert result.resolution_detection_source == QualityDetectionSource.Name


@pytest.mark.parametrize(("title", "is_repack", "version"), _c("should_be_able_to_parse_repack"))
def test_should_be_able_to_parse_repack(title: str, is_repack: bool, version: int) -> None:
    result = parse_quality(title)
    assert result.revision.version == version
    assert result.revision.is_repack == is_repack


# -- ExtendedQualityParserRegex.cs ------------------------------------------------------------

@pytest.mark.parametrize(("title", "reality"), _c("should_parse_reality_from_title", "ExtendedQualityParserRegex"))
def test_should_parse_reality_from_title(title: str, reality: int) -> None:
    assert parse_quality(title).revision.real == reality


@pytest.mark.parametrize(("title", "version"), _c("should_parse_version_from_title", "ExtendedQualityParserRegex"))
def test_should_parse_version_from_title(title: str, version: int) -> None:
    assert parse_quality(title).revision.version == version


@pytest.mark.parametrize(("title", "version"), _c("should_parse_ultrahd_from_title", "ExtendedQualityParserRegex"))
def test_should_parse_ultrahd_from_title(title: str, version: int) -> None:
    assert parse_quality(title).quality.resolution == int(Resolution.R2160p)


# -- AnimeVersionFixture.cs ---------------------------------------------------------------------

@pytest.mark.parametrize(("title", "version"), _c("should_be_able_to_parse_repack", "AnimeVersionFixture"))
def test_anime_version(title: str, version: int) -> None:
    assert parse_quality(title).revision.version == version
