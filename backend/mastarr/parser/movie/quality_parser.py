"""Ported from Radarr: src/NzbDrone.Core/Parser/QualityParser.cs (check order kept identical)."""

from __future__ import annotations

import logging
from enum import IntEnum

from mastarr.parser.common import (
    IGNORE_CASE,
    IGNORE_PATTERN_WHITESPACE,
    contains_invalid_path_chars,
    get_path_extension,
    group_success,
    group_value,
    is_null_or_whitespace,
    last_match,
    net_regex,
    parse_int,
    path_get_extension,
)
from mastarr.parser.movie.qualities import (
    Modifier,
    Quality,
    QualityDetectionSource,
    QualityModel,
    QualitySource,
    find_by_source_and_resolution,
    get_quality_for_extension,
    with_resolution,
)

log = logging.getLogger(__name__)
_DS = QualityDetectionSource


class Resolution(IntEnum):
    Unknown = 0
    R360p = 360
    R480p = 480
    R540p = 540
    R576p = 576
    R720p = 720
    R1080p = 1080
    R2160p = 2160


SOURCE_REGEX = net_regex(
    r"""\b(?:
        (?<bluray>M?Blu[-_. ]?Ray|HD[-_. ]?DVD|BD(?!$)|UHD2?BD|BDISO|BDMux|BD25|BD50|BR[-_. ]?DISK)|
        (?<webdl>WEB[-_. ]?DL(?:mux)?|AmazonHD|AmazonSD|iTunesHD|MaxdomeHD|NetflixU?HD|WebHD|HBOMaxHD|DisneyHD|[. ]WEB[. ](?:[xh][ .]?26[45]|AVC|HEVC|DDP?5[. ]1)|[. ](?-i:WEB)$|(?:\d{3,4}0p)[-. ](?:Hybrid[-_. ]?)?WEB[-. ]|[-. ]WEB[-. ]\d{3,4}0p|\b\s\/\sWEB\s\/\s\b|(?:AMZN|NF|DP)[. -]WEB[. -](?!Rip))|
        (?<webrip>WebRip|Web-Rip|WEBMux)|
        (?<hdtv>HDTV)|
        (?<bdrip>BDRip|BDLight|HD[-_. ]?DVDRip|UHDBDRip)|
        (?<brrip>BRRip)|
        (?<dvdr>\d?x?M?DVD-?[R59])|
        (?<dvd>DVD(?!-R)|DVDRip|xvidvd)|
        (?<dsr>WS[-_. ]DSR|DSR)|
        (?<regional>R[0-9]{1}|REGIONAL)|
        (?<scr>SCR|SCREENER|DVDSCR|DVDSCREENER)|
        (?<ts>TS[-_. ]|TELESYNCH?|HD-TS|HDTS|PDVD|TSRip|HDTSRip)|
        (?<tc>TC|TELECINE|HD-TC|HDTC)|
        (?<cam>CAMRIP|(?:NEW)?CAM|HD-?CAM(?:Rip)?|HQCAM)|
        (?<wp>WORKPRINT|WP)|
        (?<pdtv>PDTV)|
        (?<sdtv>SDTV)|
        (?<tvrip>TVRip)
        )(?:\b|$|[ .])""",
    IGNORE_CASE | IGNORE_PATTERN_WHITESPACE,
)

RAW_HD_REGEX = net_regex(r"\b(?<rawhd>RawHD|Raw[-_. ]HD)\b", IGNORE_CASE)

MPEG2_REGEX = net_regex(r"\b(?<mpeg2>MPEG[-_. ]?2)\b")

BRDISK_REGEX = net_regex(
    r"^(?!.*\b((?<!HD[._ -]|HD)DVD|BDRip|720p|MKV|XviD|WMV|d3g|(BD)?REMUX|^(?=.*1080p)(?=.*HEVC)|[xh][-_. ]?26[45]|German.*[DM]L|((?<=\d{4}).*German.*([DM]L)?)(?=.*\b(AVC|HEVC|VC[-_. ]?1|MVC|MPEG[-_. ]?2)\b))\b)(((?=.*\b(Blu[-_. ]?ray|BD|HD[-_. ]?DVD)\b)(?=.*\b(AVC|HEVC|VC[-_. ]?1|MVC|MPEG[-_. ]?2|BDMV|ISO)\b))|^((?=.*\b(((?=.*\b((.*_)?COMPLETE.*|Dis[ck])\b)(?=.*(Blu[-_. ]?ray|HD[-_. ]?DVD)))|3D[-_. ]?BD|BR[-_. ]?DISK|Full[-_. ]?Blu[-_. ]?ray|^((?=.*((BD|UHD)[-_. ]?(25|50|66|100|ISO)))))))).*",
    IGNORE_CASE,
)

PROPER_REGEX = net_regex(r"\b(?<proper>proper)\b", IGNORE_CASE)

REPACK_REGEX = net_regex(r"\b(?<repack>repack\d?|rerip\d?)\b", IGNORE_CASE)

VERSION_REGEX = net_regex(
    r"\d[-._ ]?v(?<version>\d)[-._ ]|\[v(?<version>\d)\]|repack(?<version>\d)|rerip(?<version>\d)", IGNORE_CASE
)

REAL_REGEX = net_regex(r"\b(?<real>REAL)\b")

RESOLUTION_REGEX = net_regex(
    r"\b(?:(?<R360p>360p)|(?<R480p>480p|480i|640x480|848x480)|(?<R540p>540p)|(?<R576p>576p)|(?<R720p>720p|1280x720|960p)|(?<R1080p>1080p|1920x1080|1440p|FHD|1080i|4kto1080p)|(?<R2160p>2160p|3840x2160|4k[-_. ](?:UHD|HEVC|BD|H\.?265)|(?:UHD|HEVC|BD|H\.?265)[-_. ]4k))\b",
    IGNORE_CASE,
)

# Handle cases where no resolution is in the release name (assume if UHD then 4k) or resolution is non-standard
ALTERNATIVE_RESOLUTION_REGEX = net_regex(r"\b(?<R2160p>UHD)\b|(?<R2160p>\[4K\])", IGNORE_CASE)

CODEC_REGEX = net_regex(r"\b(?:(?<x264>x264)|(?<h264>h264)|(?<xvidhd>XvidHD)|(?<xvid>X-?vid)|(?<divx>divx))\b", IGNORE_CASE)

OTHER_SOURCE_REGEX = net_regex(r"(?<hdtv>HD[-_. ]TV)|(?<sdtv>SD[-_. ]TV)", IGNORE_CASE)

ANIME_BLURAY_REGEX = net_regex(r"bd(?:720|1080|2160)|(?<=[-_. (\[])bd(?=[-_. )\]])", IGNORE_CASE)
ANIME_WEBDL_REGEX = net_regex(r"\[WEB\]|[\[\(]WEB[ .]", IGNORE_CASE)

HIGH_DEF_PDTV_REGEX = net_regex(r"hr[-_. ]ws", IGNORE_CASE)

REMUX_REGEX = net_regex(
    r"(?:[_. \[]|\d{4}p-|\bHybrid-)(?<remux>(?:(BD|UHD)[-_. ]?)?Remux)\b|(?<remux>(?:(BD|UHD)[-_. ]?)?Remux[_. ]\d{4}p)",
    IGNORE_CASE,
)
GERMAN_REMUX_REGEX = net_regex(
    r"((?<=\d{4}).*German.*([DM]L)?)(?=.*\b(AVC|HEVC|VC[_. -]?1|MVC|MPEG[_. -]?2))(?=.*Blu-?ray)", IGNORE_CASE
)


def _ci(haystack: str, needle: str) -> bool:
    return needle.lower() in haystack.lower()


def parse_quality(name: str | None) -> QualityModel:
    log.debug("Trying to parse quality for '%s'", name)

    if is_null_or_whitespace(name):
        return QualityModel(quality=Quality.Unknown)

    assert name is not None
    name = name.strip()

    result = parse_quality_name(name)

    # Based on extension
    if result.quality == Quality.Unknown and not contains_invalid_path_chars(name):
        result.quality = get_quality_for_extension(path_get_extension(name))
        result.source_detection_source = _DS.Extension
        result.resolution_detection_source = _DS.Extension
        result.modifier_detection_source = _DS.Extension

    return result


def parse_quality_name(name: str) -> QualityModel:  # noqa: C901, PLR0911, PLR0912, PLR0915
    normalized_name = name.replace("_", " ").strip()
    result = _parse_quality_modifiers(name, normalized_name)

    source_match = last_match(SOURCE_REGEX, normalized_name)
    resolution = _parse_resolution(normalized_name)
    codec_regex = CODEC_REGEX.search(normalized_name)
    remux_match = REMUX_REGEX.search(normalized_name) is not None or GERMAN_REMUX_REGEX.search(normalized_name) is not None
    br_disk_match = BRDISK_REGEX.search(normalized_name) is not None

    if RAW_HD_REGEX.search(normalized_name) and not br_disk_match:
        result.source_detection_source = _DS.Name
        result.resolution_detection_source = _DS.Name
        result.quality = Quality.RAWHD
        return result

    if resolution != Resolution.Unknown:
        result.resolution_detection_source = _DS.Name

    if source_match is not None:
        result.source_detection_source = _DS.Name

        if group_success(source_match, "bluray"):
            if br_disk_match:
                result.quality = Quality.BRDISK
                return result

            if group_success(codec_regex, "xvid") or group_success(codec_regex, "divx"):
                result.quality = Quality.Bluray480p
                return result

            if resolution == Resolution.R2160p:
                result.quality = Quality.Remux2160p if remux_match else Quality.Bluray2160p
                return result

            if resolution == Resolution.R1080p:
                result.quality = Quality.Remux1080p if remux_match else Quality.Bluray1080p
                return result

            if resolution == Resolution.R720p:
                result.quality = Quality.Bluray720p
                return result

            if resolution == Resolution.R576p:
                result.quality = Quality.Bluray576p
                return result

            if resolution in (Resolution.R360p, Resolution.R480p, Resolution.R540p):
                result.quality = Quality.Bluray480p
                return result

            # Treat a remux without a source as 1080p, not 720p.
            # 720p remux should fallback as 720p BluRay
            if remux_match and resolution != Resolution.R720p:
                result.quality = Quality.Remux1080p
                return result

            result.quality = Quality.Bluray720p
            return result

        if group_success(source_match, "webdl"):
            if resolution == Resolution.R2160p:
                result.quality = Quality.WEBDL2160p
                return result
            if resolution == Resolution.R1080p:
                result.quality = Quality.WEBDL1080p
                return result
            if resolution == Resolution.R720p:
                result.quality = Quality.WEBDL720p
                return result
            if "[WEBDL]" in name:
                result.quality = Quality.WEBDL720p
                return result
            result.quality = Quality.WEBDL480p
            return result

        if group_success(source_match, "webrip"):
            if resolution == Resolution.R2160p:
                result.quality = Quality.WEBRip2160p
                return result
            if resolution == Resolution.R1080p:
                result.quality = Quality.WEBRip1080p
                return result
            if resolution == Resolution.R720p:
                result.quality = Quality.WEBRip720p
                return result
            result.quality = Quality.WEBRip480p
            return result

        if group_success(source_match, "scr"):
            result.quality = Quality.DVDSCR
            return result

        if group_success(source_match, "cam"):
            result.quality = Quality.CAM
            return result

        if group_success(source_match, "ts"):
            result.quality = with_resolution(Quality.TELESYNC, int(resolution))
            return result

        if group_success(source_match, "tc"):
            result.quality = Quality.TELECINE
            return result

        if group_success(source_match, "wp"):
            result.quality = Quality.WORKPRINT
            return result

        if group_success(source_match, "regional"):
            result.quality = Quality.REGIONAL
            return result

        if group_success(source_match, "hdtv"):
            if MPEG2_REGEX.search(normalized_name):
                result.quality = Quality.RAWHD
                return result
            if resolution == Resolution.R2160p:
                result.quality = Quality.HDTV2160p
                return result
            if resolution == Resolution.R1080p:
                result.quality = Quality.HDTV1080p
                return result
            if resolution == Resolution.R720p:
                result.quality = Quality.HDTV720p
                return result
            if "[HDTV]" in name:
                result.quality = Quality.HDTV720p
                return result
            result.quality = Quality.SDTV
            return result

        if group_success(source_match, "bdrip") or group_success(source_match, "brrip"):
            result.quality = {
                Resolution.R720p: Quality.Bluray720p,
                Resolution.R1080p: Quality.Bluray1080p,
                Resolution.R2160p: Quality.Bluray2160p,
                Resolution.R576p: Quality.Bluray576p,
            }.get(resolution, Quality.Bluray480p)
            return result

        if group_success(source_match, "dvdr"):
            result.quality = Quality.DVDR
            return result

        if group_success(source_match, "dvd"):
            result.quality = Quality.DVD
            return result

        if (
            group_success(source_match, "pdtv")
            or group_success(source_match, "sdtv")
            or group_success(source_match, "dsr")
            or group_success(source_match, "tvrip")
        ):
            if resolution == Resolution.R1080p or _ci(normalized_name, "1080p"):
                result.quality = Quality.HDTV1080p
                return result
            if resolution == Resolution.R720p or _ci(normalized_name, "720p"):
                result.quality = Quality.HDTV720p
                return result
            if HIGH_DEF_PDTV_REGEX.search(normalized_name):
                result.resolution_detection_source = _DS.Name
                result.quality = Quality.HDTV720p
                return result
            result.quality = Quality.SDTV
            return result

    if source_match is None and remux_match and resolution != Resolution.Unknown:
        result.source_detection_source = _DS.Unknown
        if resolution == Resolution.R480p:
            result.quality = Quality.Bluray480p
            return result
        if resolution == Resolution.R720p:
            result.quality = Quality.Bluray720p
            return result
        if resolution == Resolution.R2160p:
            result.quality = Quality.Remux2160p
            return result
        if resolution == Resolution.R1080p:
            result.quality = Quality.Remux1080p
            return result

    # Anime Bluray matching
    if ANIME_BLURAY_REGEX.search(normalized_name):
        result.source_detection_source = _DS.Name

        if resolution in (Resolution.R360p, Resolution.R480p, Resolution.R540p, Resolution.R576p) or _ci(normalized_name, "480p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.DVD
            return result

        if resolution == Resolution.R1080p or _ci(normalized_name, "1080p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.Remux1080p if remux_match else Quality.Bluray1080p
            return result

        if resolution == Resolution.R2160p or _ci(normalized_name, "2160p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.Remux2160p if remux_match else Quality.Bluray2160p
            return result

        # Treat a remux without a source as 1080p, not 720p.
        # 720p remux should fallback as 720p BluRay
        if remux_match and resolution != Resolution.R720p:
            result.quality = Quality.Remux1080p
            return result

        result.quality = Quality.Bluray720p
        return result

    if ANIME_WEBDL_REGEX.search(normalized_name):
        result.source_detection_source = _DS.Name

        if resolution in (Resolution.R360p, Resolution.R480p, Resolution.R540p, Resolution.R576p) or _ci(normalized_name, "480p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.WEBDL480p
            return result

        if resolution == Resolution.R1080p or _ci(normalized_name, "1080p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.WEBDL1080p
            return result

        if resolution == Resolution.R2160p or _ci(normalized_name, "2160p"):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.WEBDL2160p
            return result

        result.quality = Quality.WEBDL720p
        return result

    if resolution != Resolution.Unknown:
        source = QualitySource.UNKNOWN
        modifier = Modifier.NONE

        if remux_match:
            result.source_detection_source = _DS.Name
            source = QualitySource.BLURAY
            modifier = Modifier.REMUX
        else:
            quality = get_quality_for_extension(get_path_extension(name))
            if quality != Quality.Unknown:
                result.source_detection_source = _DS.Extension
                source = quality.source

        if resolution == Resolution.R2160p:
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.HDTV2160p if source == QualitySource.UNKNOWN else find_by_source_and_resolution(source, 2160, modifier)
            return result

        if resolution == Resolution.R1080p:
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.HDTV1080p if source == QualitySource.UNKNOWN else find_by_source_and_resolution(source, 1080, modifier)
            return result

        if resolution == Resolution.R720p:
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.HDTV720p if source == QualitySource.UNKNOWN else find_by_source_and_resolution(source, 720, modifier)
            return result

        if resolution in (Resolution.R360p, Resolution.R480p, Resolution.R540p, Resolution.R576p):
            result.resolution_detection_source = _DS.Name
            result.quality = Quality.SDTV if source == QualitySource.UNKNOWN else find_by_source_and_resolution(source, 480, modifier)
            return result

    if group_success(codec_regex, "x264"):
        result.quality = Quality.SDTV
        return result

    if _ci(normalized_name, "848x480"):
        result.resolution_detection_source = _DS.Name
        if "dvd" in normalized_name:
            result.source_detection_source = _DS.Name
            result.quality = Quality.DVD
        elif _ci(normalized_name, "bluray"):
            result.source_detection_source = _DS.Name
            result.quality = Quality.Bluray480p
        else:
            result.quality = Quality.SDTV
        return result

    if _ci(normalized_name, "1280x720"):
        result.resolution_detection_source = _DS.Name
        if _ci(normalized_name, "bluray"):
            result.source_detection_source = _DS.Name
            result.quality = Quality.Bluray720p
        else:
            result.quality = Quality.HDTV720p
        return result

    if _ci(normalized_name, "1920x1080"):
        result.resolution_detection_source = _DS.Name
        if _ci(normalized_name, "bluray"):
            result.source_detection_source = _DS.Name
            result.quality = Quality.Bluray1080p
        else:
            result.quality = Quality.HDTV1080p
        return result

    if _ci(normalized_name, "bluray720p"):
        result.source_detection_source = _DS.Name
        result.resolution_detection_source = _DS.Name
        result.quality = Quality.Bluray720p
        return result

    if _ci(normalized_name, "bluray1080p"):
        result.source_detection_source = _DS.Name
        result.resolution_detection_source = _DS.Name
        result.quality = Quality.Bluray1080p
        return result

    if _ci(normalized_name, "bluray2160p"):
        result.source_detection_source = _DS.Name
        result.resolution_detection_source = _DS.Name
        result.quality = Quality.Bluray2160p
        return result

    other_source_match = _other_source_match(normalized_name)
    if other_source_match != Quality.Unknown:
        result.source_detection_source = _DS.Name
        result.quality = other_source_match

    return result


def _parse_resolution(name: str) -> Resolution:
    match = RESOLUTION_REGEX.search(name)
    alternative_match = ALTERNATIVE_RESOLUTION_REGEX.search(name)

    if match is None and alternative_match is None:
        return Resolution.Unknown
    if group_success(match, "R360p"):
        return Resolution.R360p
    if group_success(match, "R480p"):
        return Resolution.R480p
    if group_success(match, "R540p"):
        return Resolution.R540p
    if group_success(match, "R576p"):
        return Resolution.R576p
    if group_success(match, "R720p"):
        return Resolution.R720p
    if group_success(match, "R1080p"):
        return Resolution.R1080p
    if group_success(match, "R2160p") or group_success(alternative_match, "R2160p"):
        return Resolution.R2160p
    return Resolution.Unknown


def _other_source_match(name: str) -> Quality:
    match = OTHER_SOURCE_REGEX.search(name)
    if match is None:
        return Quality.Unknown
    if group_success(match, "sdtv"):
        return Quality.SDTV
    if group_success(match, "hdtv"):
        return Quality.HDTV720p
    return Quality.Unknown


def _parse_quality_modifiers(name: str, normalized_name: str) -> QualityModel:
    result = QualityModel(quality=Quality.Unknown)

    version_regex_result = VERSION_REGEX.search(normalized_name)

    if version_regex_result is not None:
        result.revision.version = parse_int(group_value(version_regex_result, "version"))
        result.revision_detection_source = _DS.Name

    if PROPER_REGEX.search(normalized_name):
        result.revision.version = parse_int(group_value(version_regex_result, "version")) + 1 if version_regex_result else 2
        result.revision_detection_source = _DS.Name

    if REPACK_REGEX.search(normalized_name):
        result.revision.version = parse_int(group_value(version_regex_result, "version")) + 1 if version_regex_result else 2
        result.revision.is_repack = True
        result.revision_detection_source = _DS.Name

    # TODO: re-enable this when we have a reliable way to determine real
    # TODO: Only treat it as a real if it comes AFTER the season/episode number
    real_count = len(REAL_REGEX.findall(name))
    if real_count > 0:
        result.revision.real = real_count
        result.revision_detection_source = _DS.Name

    return result
