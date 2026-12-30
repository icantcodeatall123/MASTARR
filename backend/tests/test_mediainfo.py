"""Media info: Radarr's MediaInfoTests (FormatAudioCodecFixture, FormatVideoCodecFixture,
FormatVideoDynamicRange(Type)Fixture), the MediaInfo cases of FileNameBuilderFixture, and Mastarr's own: MediaInfo's
fields mapped onto ffprobe's, the API's shape and the background job."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from mastarr.mediafiles import mediainfo, mediainfo_job
from mastarr.mediafiles.mediainfo import HdrFormat, MediaInfoModel
from tests.organizer.test_naming import build, movie_file

SCENE_NAME = "My.Series.S01E01-Sonarr"


# -- FormatAudioCodecFixture ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("audio", "scene_name", "expected"),
    [
        (("mp2", "", ""), "droned.s01e03.swedish.720p.hdtv.x264-prince", "MP2"),
        (("vorbis", "", ""), "DB Super HDTV", "Vorbis"),
        (("pcm_s16le", "", ""), "DW DVDRip XviD-idTV, ", "PCM"),
        (("truehd", "", ""), "", "TrueHD"),
        (("truehd", "", ""), "TrueHD", "TrueHD"),
        (("truehd", "thd+", ""), "Atmos", "TrueHD Atmos"),
        (("truehd", "thd+", ""), "TrueHD.Atmos.7.1", "TrueHD Atmos"),
        (("truehd", "thd+", ""), "", "TrueHD Atmos"),
        (("truehd", "", "Dolby TrueHD + Dolby Atmos"), "Atmos", "TrueHD Atmos"),
        (("truehd", "", "Dolby TrueHD + Dolby Atmos"), "TrueHD.Atmos.7.1", "TrueHD Atmos"),
        (("truehd", "", "Dolby TrueHD + Dolby Atmos"), "", "TrueHD Atmos"),
        (("wmav1", "", ""), "Droned.wmv", "WMA"),
        (("wmav2", "", ""), "B.N.S04E18.720p.WEB-DL", "WMA"),
        (("opus", "", ""), "Roadkill Ep3x11 - YouTube.webm", "Opus"),
        (("mp3", "", ""), "climbing.mp4", "MP3"),
        (("dts", "", "DTS-HD MA"), "DTS-HD.MA", "DTS-HD MA"),
        (("dts", "", "DTS:X"), "DTS-X", "DTS-X"),
        (("dts", "", "DTS-HD MA + DTS:X"), "DTS-X", "DTS-X"),
        (("dts", "", "DTS-HD MA + DTS:X IMAX"), "DTS-X", "DTS-X"),
        (("dts", "", "DTS-ES"), "DTS-ES", "DTS-ES"),
        (("dts", "", "DTS-ES"), "DTS", "DTS-ES"),
        (("dts", "", "DTS-HD HRA"), "DTSHD-HRA", "DTS-HD HRA"),
        (("dts", "", "DTS"), "DTS", "DTS"),
        (("eac3", "ec+3", ""), "EAC3.Atmos", "EAC3 Atmos"),
        (("eac3", "", "Dolby Digital Plus + Dolby Atmos"), "EAC3.Atmos", "EAC3 Atmos"),
        (("eac3", "", ""), "DDP5.1", "EAC3"),
        (("ac3", "", ""), "DD5.1", "AC3"),
        (("aac", "", ""), "AAC2.0", "AAC"),
        (("aac", "", "HE-AAC"), "AAC2.0", "HE-AAC"),
        (("aac", "", "xHE-AAC"), "AAC2.0", "xHE-AAC"),
        (("adpcm_ima_qt", "", ""), "Custom?", "PCM"),
        (("adpcm_ms", "", ""), "Custom", "PCM"),
    ],
)
def test_should_format_audio_format(audio: tuple[str, str, str], scene_name: str, expected: str) -> None:
    info = MediaInfoModel(audio_format=audio[0], audio_codec_id=audio[1], audio_profile=audio[2])
    assert mediainfo.format_audio_codec(info, scene_name) == expected


def test_should_return_audio_format_by_default() -> None:
    info = MediaInfoModel(audio_format="Other Audio Format", audio_codec_id="Other Audio Codec")
    assert mediainfo.format_audio_codec(info, SCENE_NAME) == "Other Audio Format"


def test_should_return_null_if_audio_stream_is_null() -> None:
    assert mediainfo.format_audio_codec(None, SCENE_NAME) == ""


# -- FormatVideoCodecFixture --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("video", "scene_name", "expected"),
    [
        ("mpeg2video, ", "Droned.S01E02.1080i.HDTV.DD5.1.MPEG2-NTb", "MPEG2"),
        ("mpeg2video, ", "", "MPEG2"),
        ("mpeg1video, ", "The.Series.S13E04.INTERNAL-ANiVCD.mpg", "MPEG"),
        ("vc1, WVC1", "T.N.S04E18.720p.WEB-DL", "VC1"),
        ("vc1, V_MS/VFW/FOURCC/WVC1", "", "VC1"),
        ("vc1, WMV3", "Series Title S09E13 The Radarr's RevengeHDTV.XviD-2HD.avi", "VC1"),
        ("h264, V.MPEG4/ISO/AVC", "Series.2015.S03E08.720p.iP.WEBRip.AAC2.0.H264-BTW", "h264"),
        ("h264, V_MPEG4/ISO/AVC", "Serie.2019.S01E03.1080p.RTE.WEB-DL.AAC2.0.x264-RTN", "x264"),
        ("wmv1, WMV1", "Droned.wmv", "WMV"),
        ("wmv2, WMV2", "Droned.wmv", "WMV"),
        ("mpeg4, XVID", "", "XviD"),
        ("mpeg4, DIVX", "", "DivX"),
        ("mpeg4, divx", "", "DivX"),
        ("mpeg4, DIV3", "spsm.dvdrip.divx.avi'.", "DivX"),
        ("msmpeg4, DIV3", "Movie the Title (1976) 360p MPEG Audio.avi", "DivX"),
        ("msmpeg4v2, DIV3", "Movie the Title (1976) 360p MPEG Audio.avi", "DivX"),
        ("msmpeg4v3, DIV3", "Movie the Title (1976) 360p MPEG Audio.avi", "DivX"),
        ("vp6f, 4", "Movie the Title (1976) 360p MPEG Audio.flv", "VP6"),
        ("vp6, 4", "Top Gear - S12E01 - Lorries - SD TV.flv", "VP6"),
        ("vp7, VP70", "Movie the Title.avi", "VP7"),
        ("vp8, V_VP8", "Movie the Title.mkv", "VP8"),
        ("vp9, V_VP9", "Series the Title Ep3x11 - YouTube.webm", "VP9"),
        ("h264, x264", "Series the Title - S04E05 - Stanley Hotel SDTV.avi", "x264"),
        ("hevc, V_MPEGH/ISO/HEVC", "Series the Title S11E12 The Radarr Metric 1080p 10bit AMZN WEB-DL", "h265"),
        ("mpeg4, mp4v-20", "", ""),
        ("mpeg4, XVID", "Series the Title.S06E07.Mountain.Radarr.DSR.XviD-KRS", "XviD"),
        ("rpza, V_QUICKTIME", "Custom", ""),
        ("mpeg4, FMP4", "", ""),
        ("mpeg4, MP42", "", ""),
        ("mpeg4, mp43", "Series the Title.S01E13.480p.WEB-DL.H.264-BTN-Custom", ""),
        ("h264, x264", "Some.Video.S01E01.h264", "x264"),
        ("hevc, x265", "Some.Video.S01E01.h265", "x265"),
        ("h264, ", "Some.Video.S01E01.x264", "x264"),
        ("hevc, ", "Some.Video.S01E01.x265", "x265"),
        ("h264, ", "Some.Video.S01E01", "h264"),
        ("hevc, ", "Some.Video.S01E01", "h265"),
    ],
)
def test_should_format_video_codec(video: str, scene_name: str, expected: str) -> None:
    video_format, codec_id = (part.strip() for part in video.split(","))
    info = MediaInfoModel(video_format=video_format, video_codec_id=codec_id)
    assert mediainfo.format_video_codec(info, scene_name) == expected


# -- FormatVideoDynamicRange(Type)Fixture ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("hdr", "range_type"),
    [
        (HdrFormat.NONE, ""),
        (HdrFormat.HLG10, "HLG"),
        (HdrFormat.PQ10, "PQ"),
        (HdrFormat.HDR10, "HDR10"),
        (HdrFormat.HDR10_PLUS, "HDR10Plus"),
        (HdrFormat.DOLBY_VISION, "DV"),
        (HdrFormat.DOLBY_VISION_HDR10, "DV HDR10"),
        (HdrFormat.DOLBY_VISION_HDR10_PLUS, "DV HDR10Plus"),
        (HdrFormat.DOLBY_VISION_HLG, "DV HLG"),
        (HdrFormat.DOLBY_VISION_SDR, "DV SDR"),
    ],
)
def test_should_format_video_dynamic_range(hdr: HdrFormat, range_type: str) -> None:
    info = MediaInfoModel(video_hdr_format=hdr)
    assert mediainfo.format_video_dynamic_range_type(info) == range_type
    assert mediainfo.format_video_dynamic_range(info) == ("" if hdr == HdrFormat.NONE else "HDR")


# -- FileNameBuilderFixture: MediaInfo tokens ---------------------------------------------------------------------


def given(**kwargs: Any) -> dict[str, Any]:
    """GivenMediaInfoModel's defaults."""
    values: dict[str, Any] = {"video_format": "h264", "audio_format": "dts", "audio_channels": 6, "video_bit_depth": 8, "audio_languages": ["eng"], "subtitles": ["eng", "spa", "ita"]}
    values.update(kwargs)
    return MediaInfoModel(**values).to_dict()


def test_should_format_mediainfo_properly() -> None:
    info = MediaInfoModel(video_format="h264", audio_format="dts", audio_languages=["eng", "spa"], subtitles=["eng", "spa", "ita"]).to_dict()
    assert build("{Movie.Title}.{MEDIAINFO.FULL}", f=movie_file(media_info=info)) == "South.Park.H264.DTS[EN+ES].[EN+ES+IT]"


@pytest.mark.parametrize(
    ("language", "code"),
    [("nob", "NB"), ("swe", "SV"), ("zho", "ZH"), ("chi", "ZH"), ("fre", "FR"), ("rum", "RO"), ("per", "FA"), ("ger", "DE"), ("gsw", "DE"),
     ("cze", "CS"), ("ice", "IS"), ("dut", "NL"), ("nor", "NO"), ("khk", "MN"), ("mvf", "MN"), ("geo", "KA"), ("kat", "KA")],
)  # fmt: skip
def test_should_format_languagecodes_properly(language: str, code: str) -> None:
    info = MediaInfoModel(video_format="h264", audio_format="dts", audio_channels=6, audio_languages=["eng"], subtitles=[language]).to_dict()
    assert build("{Movie.Title}.{MEDIAINFO.FULL}", f=movie_file(media_info=info)) == f"South.Park.H264.DTS.[{code}]"


def test_should_exclude_english_in_mediainfo_audio_language() -> None:
    info = MediaInfoModel(video_format="h264", audio_format="dts", audio_languages=["eng"], subtitles=["eng", "spa", "ita"]).to_dict()
    assert build("{Movie.Title}.{MEDIAINFO.FULL}", f=movie_file(media_info=info)) == "South.Park.H264.DTS.[EN+ES+IT]"


def test_should_format_mediainfo_3d_properly() -> None:
    info = MediaInfoModel(video_format="h264", video_multi_view_count=2, audio_format="dts", audio_languages=["eng"], subtitles=["eng", "spa", "ita"]).to_dict()
    assert build("{Movie.Title}.{MEDIAINFO.3D}.{MediaInfo.Simple}", f=movie_file(media_info=info)) == "South.Park.3D.h264.DTS"


def test_should_replace_all_tokens_with_audio_codec() -> None:
    from tests.organizer.test_naming import movie

    m = movie(year=2020)
    m.metadata.tmdb_id = 124578
    fmt = "{Movie CleanTitle} ({Release Year}) [{Quality Title}] [tmdb-{TmdbId}] [{MediaInfo AudioCodec}]"
    assert build(fmt, m=m, f=movie_file(media_info=given())) == "South Park (2020) [HDTV-720p] [tmdb-124578] [DTS]"


@pytest.mark.parametrize(("languages", "expected"), [(["eng"], ""), (["eng", "deu"], "[EN+DE]")])
def test_should_format_audio_languages(languages: list[str], expected: str) -> None:
    assert build("{MediaInfo AudioLanguages}", f=movie_file(release_group=None, media_info=given(audio_languages=languages))) == expected


@pytest.mark.parametrize(("languages", "expected"), [(["eng"], "[EN]"), (["eng", "deu"], "[EN+DE]")])
def test_should_format_audio_languages_all(languages: list[str], expected: str) -> None:
    assert build("{MediaInfo AudioLanguagesAll}", f=movie_file(release_group=None, media_info=given(audio_languages=languages))) == expected


@pytest.mark.parametrize(
    ("subtitles", "fmt", "expected"),
    [
        ("eng/deu", "", "[EN+DE]"),
        ("eng/nld/deu", "", "[EN+NL+DE]"),
        ("eng/deu", ":DE", "[DE]"),
        ("eng/nld/deu", ":EN+NL", "[EN+NL]"),
        ("eng/nld/deu", ":NL+EN", "[NL+EN]"),
        ("eng/nld/deu", ":-NL", "[EN+DE]"),
        ("eng/nld/deu", ":DE+", "[DE+-]"),
        ("eng/nld/deu", ":DE+NO.", "[DE]."),
        ("eng/nld/deu", ":-EN-", "[NL+DE]-"),
    ],
)
def test_should_format_subtitle_languages_all(subtitles: str, fmt: str, expected: str) -> None:
    f = movie_file(release_group=None, media_info=given(subtitles=subtitles.split("/")))
    assert build("{MediaInfo SubtitleLanguages" + fmt + "}End", f=f) == expected + "End"


@pytest.mark.parametrize(("hdr", "expected"), [(HdrFormat.NONE, "South.Park"), (HdrFormat.HLG10, "South.Park.HDR"), (HdrFormat.HDR10, "South.Park.HDR")])
def test_should_include_hdr_for_mediainfo_videodynamicrange(hdr: HdrFormat, expected: str) -> None:
    assert build("{Movie.Title}.{MediaInfo VideoDynamicRange}", f=movie_file(media_info=given(video_hdr_format=hdr))) == expected


def test_media_info_tokens_are_empty_until_the_file_is_read() -> None:
    assert build("{Movie.Title}.{MediaInfo VideoCodec}.{MediaInfo AudioCodec}") == "South.Park"


def test_the_episode_name_has_the_media_info_tokens() -> None:
    from dataclasses import replace

    from mastarr.organizer.tv_naming import EpisodeFileNameBuilder, TvNamingConfig
    from tests.organizer.test_tv_naming import E1, FILE, SERIES

    fmt = "{Series Title} - S{season:00}E{episode:00} [{MediaInfo VideoDynamicRangeType}][{MediaInfo AudioCodec} {MediaInfo AudioChannels}]"
    info = given(video_hdr_format=HdrFormat.DOLBY_VISION_HDR10, video_bit_depth=10, audio_format="eac3", audio_codec_id="ec+3", audio_channel_positions="5.1")
    builder = EpisodeFileNameBuilder(TvNamingConfig(rename_episodes=True, standard_episode_format=fmt))
    assert builder.build_file_name([E1], SERIES, replace(FILE, media_info=info)) == "South Park - S15E06 [DV HDR10][EAC3 Atmos 5.1]"


# -- MediaInfo's fields mapped onto ffprobe's -----------------------------------------------------------------------------


def track(track_type: str, **values: Any) -> SimpleNamespace:
    """A pymediainfo Track: attributes it doesn't have are None."""

    class Track(SimpleNamespace):
        def __getattr__(self, name: str) -> Any:
            return None

    return Track(track_type=track_type, **values)


def test_a_dolby_vision_remux_reads_as_radarr_names_it() -> None:
    """Kill Bill ... [Remux-2160p][DTS-HD MA 5.1][DV HDR10Plus][HEVC]: MediaInfo's fields for such a file."""
    tracks = [
        track("General", format="Matroska", duration=15185379),
        track("Video", format="HEVC", codec_id="V_MPEGH/ISO/HEVC", bit_depth=10, width=3840, height=2160, frame_rate="23.976",
              colour_primaries="BT.2020", transfer_characteristics="PQ", hdr_format="Dolby Vision / SMPTE ST 2094 App 4",
              hdr_format_compatibility="HDR10+ Profile A / HDR10", scan_type="Progressive", duration=15185379),
        track("Audio", format="DTS", format_additionalfeatures="XLL", channel_s=6, other_channel_positions=["3/2/0.1"], language="en", default="Yes"),
        track("Audio", format="AC-3", channel_s=2, language="en", default="No"),
        track("Text", format="PGS", language="en"),
        track("Text", format="PGS", language="zh"),
    ]  # fmt: skip
    info = mediainfo.parse(tracks)
    resource = mediainfo.resource(info.to_dict(), "Kill.Bill.2160p.Remux.HEVC.DTS-HD.MA.5.1-CiNEPHiLES")
    assert resource is not None
    assert (resource["resolution"], resource["video_codec"], resource["video_dynamic_range_type"]) == ("3840x2160", "HEVC", "DV HDR10Plus")
    assert (resource["audio_codec"], resource["audio_channels"]) == ("DTS-HD MA", 5.1)
    assert resource["audio_languages"] == ["en"] and resource["subtitles"] == ["en", "zh"]
    assert round(resource["run_time"]) == 15185


@pytest.mark.parametrize(
    ("audio", "codec", "channels"),
    [
        ({"format": "E-AC-3", "format_additionalfeatures": "JOC", "channel_s": 6}, "EAC3 Atmos", 5.1),
        ({"format": "MLP FBA", "format_additionalfeatures": "16-ch", "channel_s": 8}, "TrueHD Atmos", 7.1),
        ({"format": "AC-3", "channel_s": 6}, "AC3", 5.1),
        ({"format": "AAC", "format_additionalfeatures": "SBR", "channel_s": 2}, "HE-AAC", 2.0),
        ({"format": "MPEG Audio", "format_profile": "Layer 3", "channel_s": 2}, "MP3", 2.0),
        ({"format": "DTS", "format_additionalfeatures": "XLL X", "channel_s": 8}, "DTS-X", 7.1),
    ],
)
def test_audio_read_from_media_info(audio: dict[str, Any], codec: str, channels: float) -> None:
    info = mediainfo.parse([track("General"), track("Audio", **audio)])
    assert mediainfo.format_audio_codec(info, "") == codec
    assert mediainfo.format_audio_channels(info) == channels


def test_x264_comes_from_the_writing_library() -> None:
    info = mediainfo.parse([track("General"), track("Video", format="AVC", codec_id="V_MPEG4/ISO/AVC", writing_library="x264 core 164 r3095", bit_depth=8)])
    assert mediainfo.format_video_codec(info, "Some.Movie.1080p.BluRay") == "x264"


@pytest.mark.parametrize(
    ("video", "expected"),
    [
        ({"bit_depth": 8, "colour_primaries": "BT.709"}, HdrFormat.NONE),
        ({"bit_depth": 10, "colour_primaries": "BT.2020", "transfer_characteristics": "HLG"}, HdrFormat.HLG10),
        ({"bit_depth": 10, "colour_primaries": "BT.2020", "transfer_characteristics": "PQ", "hdr_format": "SMPTE ST 2086"}, HdrFormat.HDR10),
        ({"bit_depth": 10, "colour_primaries": "BT.2020", "transfer_characteristics": "PQ"}, HdrFormat.PQ10),
        ({"bit_depth": 10, "colour_primaries": "BT.2020", "transfer_characteristics": "PQ", "hdr_format": "SMPTE ST 2094 App 4"}, HdrFormat.HDR10_PLUS),
        ({"bit_depth": 10, "hdr_format": "Dolby Vision", "hdr_format_compatibility": ""}, HdrFormat.DOLBY_VISION),
        ({"bit_depth": 10, "hdr_format": "Dolby Vision / SMPTE ST 2086", "hdr_format_compatibility": "HDR10"}, HdrFormat.DOLBY_VISION_HDR10),
        ({"bit_depth": 10, "hdr_format": "Dolby Vision", "hdr_format_compatibility": "SDR"}, HdrFormat.DOLBY_VISION_SDR),
    ],
)
def test_hdr_read_from_media_info(video: dict[str, Any], expected: HdrFormat) -> None:
    info = mediainfo.parse([track("General"), track("Video", format="HEVC", **video)])
    assert info.video_hdr_format == expected


def test_resource_from_a_radarr_import() -> None:
    """Radarr's own MediaInfoResource, stored by a Radarr import, shows as it is."""
    resource = mediainfo.resource({"videoCodec": "x265", "audioCodec": "EAC3 Atmos", "audioChannels": 5.1, "resolution": "1920x800", "audioLanguages": "eng/fra", "subtitles": "eng", "runTime": "1:52:11", "videoDynamicRangeType": "HDR10"}, None)
    assert resource is not None
    assert (resource["width"], resource["height"], resource["audio_languages"], resource["run_time"]) == (1920, 800, ["en", "fr"], 6731.0)
    assert mediainfo.resource({"failed": True, "schema_revision": 1}, None) is None


# -- the background job ---------------------------------------------------------------------------------------------


def test_the_job_reads_files_not_read_yet(client: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from mastarr.db import session_scope
    from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow

    folder = tmp_path / "movies" / "Alien (1979)"
    folder.mkdir(parents=True)
    for name in ("Alien.mkv", "Broken.mkv"):
        (folder / name).write_bytes(b"x")  # Gone.mkv isn't there: a drive that's away, read once it's back
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=1, title="Alien", year=1979, status="released")
        db.add(meta)
        db.flush()
        movie = MovieRow(movie_metadata_id=meta.id, path=str(folder), root_folder_path=str(folder.parent), monitored=True, quality_profile_id=None)
        db.add(movie)
        db.flush()
        db.add_all([
            MovieFileRow(movie_id=movie.id, relative_path="Alien.mkv", size=1, quality={}),
            MovieFileRow(movie_id=movie.id, relative_path="Broken.mkv", size=1, quality={}),
            MovieFileRow(movie_id=movie.id, relative_path="Gone.mkv", size=1, quality={}),
            MovieFileRow(movie_id=movie.id, relative_path="Read.mkv", size=1, quality={}, media_info=given()),
        ])  # fmt: skip
    seen: list[str] = []

    def read(path: str) -> dict[str, Any] | None:
        seen.append(path.replace("\\", "/"))
        return None if "Broken" in path else given(width=1920, height=1080)

    monkeypatch.setattr(mediainfo, "read", read)
    monkeypatch.setattr(mediainfo, "available", lambda: True)
    message = asyncio.run(mediainfo_job.run())
    assert message.startswith("Read 1 file, 1 couldn't be read")
    assert sorted(Path(p).name for p in seen) == ["Alien.mkv", "Broken.mkv"]
    with session_scope() as db:
        rows = {r.relative_path: r.media_info for r in db.query(MovieFileRow)}
        assert rows["Alien.mkv"]["width"] == 1920
        assert rows["Broken.mkv"] == {"failed": True, "schema_revision": mediainfo.SCHEMA_REVISION}
        assert rows["Gone.mkv"] is None  # not marked: read once its drive is back
        assert mediainfo_job.remaining(db) == {"movie": 1, "episode": 0}  # Gone.mkv, still to read
    seen.clear()
    asyncio.run(mediainfo_job.run())
    assert seen == []  # nothing is read twice
