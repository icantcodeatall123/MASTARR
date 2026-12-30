"""Media info: what a video file holds (codecs, resolution, HDR, audio channels and languages, subtitles).

Ported from Radarr src/NzbDrone.Core/MediaFiles/MediaInfo/{MediaInfoModel,HdrFormat,MediaInfoFormatter,
VideoFileInfoReader,UpdateMediaInfoService}.cs and the MediaInfoResource in Radarr.Api.V3/MovieFiles. Radarr reads files
with ffprobe; Mastarr reads them with MediaInfo (pymediainfo, whose wheels bundle the library on Windows, Linux and
macOS) and maps MediaInfo's names onto ffprobe's (`_video_format`, `_audio_format`, ...), so the model and the formatter
stay Radarr's. The model is stored as JSON on movie_files/episode_files.media_info; `resource()` is what the API shows.
TODO(ref): AggregateQuality's AugmentQualityFromMediaInfo (resolution from the video's width) and the sample check's
runtime from media info aren't used; files are read whole by MediaInfo, not with ffprobe's frame analysis for HDR.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from enum import IntEnum
from typing import Any

import regex

from mastarr.core import disk
from mastarr.core import languages as iso639
from mastarr.parser.movie.qualities import (
    DISK_EXTENSIONS,
    STREAMING_EXTENSIONS,
    remove_file_extension,
)

log = logging.getLogger(__name__)

# VideoFileInfoReader.CURRENT_MEDIA_INFO_SCHEMA_REVISION, counted from Mastarr's first reader: a file read with an
# older revision is read again by the background job
SCHEMA_REVISION = 1


class HdrFormat(IntEnum):
    NONE = 0
    PQ10 = 1
    HDR10 = 2
    HDR10_PLUS = 3
    HLG10 = 4
    DOLBY_VISION = 5
    DOLBY_VISION_HDR10 = 6
    DOLBY_VISION_SDR = 7
    DOLBY_VISION_HLG = 8
    DOLBY_VISION_HDR10_PLUS = 9


@dataclass
class MediaInfoModel:
    """MediaInfoModel, in ffprobe's vocabulary (codec names, colour names)."""

    schema_revision: int = SCHEMA_REVISION
    container_format: str | None = None
    video_format: str | None = None
    video_codec_id: str | None = None
    video_profile: str | None = None
    video_bitrate: int = 0
    video_bit_depth: int = 0
    video_multi_view_count: int = 0
    video_colour_primaries: str | None = None
    video_transfer_characteristics: str | None = None
    video_hdr_format: int = HdrFormat.NONE
    height: int = 0
    width: int = 0
    audio_format: str | None = None
    audio_codec_id: str | None = None
    audio_profile: str | None = None
    audio_bitrate: int = 0
    run_time: float = 0.0  # seconds
    audio_stream_count: int = 0
    audio_channels: int = 0
    audio_channel_positions: str | None = None
    video_fps: float = 0.0
    audio_languages: list[str] = field(default_factory=list)
    subtitles: list[str] = field(default_factory=list)
    scan_type: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any] | None) -> MediaInfoModel | None:
        """A stored model; None for nothing stored, a failed read, or Radarr's resource shape (arrimport)."""
        if not value or value.get("failed") or "schema_revision" not in value:
            return None
        known = {k: v for k, v in value.items() if k in cls.__dataclass_fields__}
        return cls(**known)


# -- MediaInfoFormatter ---------------------------------------------------------------------------------------------

VIDEO_DYNAMIC_RANGE_HDR = "HDR"
POSITION_REGEX = regex.compile(r"(?<position>^\d\.\d)")


def format_audio_channels(info: MediaInfoModel | None) -> float:
    channels = _channels_from_positions(info)
    if not channels:
        channels = info.audio_channels if info is not None else None
    return float(channels or 0)


def _channels_from_positions(info: MediaInfoModel | None) -> float:
    if info is None or info.audio_channel_positions is None:
        return 0
    match = POSITION_REGEX.match(info.audio_channel_positions)
    return float(match.group("position")) if match else 0


def format_audio_codec(info: MediaInfoModel | None, scene_name: str | None) -> str:  # noqa: PLR0911, PLR0912
    if info is None or info.audio_format is None:
        return ""
    audio_format = info.audio_format.strip()
    codec_id = info.audio_codec_id or ""
    profile = info.audio_profile or ""
    if not audio_format:
        return ""
    # see definitions here https://github.com/FFmpeg/FFmpeg/blob/master/libavcodec/codec_desc.c
    if codec_id == "thd+":
        return "TrueHD Atmos"
    if audio_format == "truehd":
        return "TrueHD Atmos" if profile == "Dolby TrueHD + Dolby Atmos" else "TrueHD"
    if audio_format == "flac":
        return "FLAC"
    if audio_format == "dts":
        return {
            "DTS:X": "DTS-X",
            "DTS-HD MA + DTS:X": "DTS-X",
            "DTS-HD MA + DTS:X IMAX": "DTS-X",
            "DTS-HD MA": "DTS-HD MA",
            "DTS-ES": "DTS-ES",
            "DTS-HD HRA": "DTS-HD HRA",
            "DTS Express": "DTS Express",
            "DTS 96/24": "DTS 96/24",
        }.get(profile, "DTS")
    if codec_id == "ec+3":
        return "EAC3 Atmos"
    if audio_format == "eac3":
        return "EAC3 Atmos" if profile == "Dolby Digital Plus + Dolby Atmos" else "EAC3"
    if audio_format == "ac3":
        return "AC3"
    if audio_format == "aac":
        if codec_id == "A_AAC/MPEG4/LC/SBR":
            return "HE-AAC"
        return {"HE-AAC": "HE-AAC", "xHE-AAC": "xHE-AAC"}.get(profile, "AAC")
    if audio_format == "mp3":
        return "MP3"
    if audio_format == "mp2":
        return "MP2"
    if audio_format == "opus":
        return "Opus"
    if audio_format.startswith(("pcm_", "adpcm_")):
        return "PCM"
    if audio_format == "vorbis":
        return "Vorbis"
    if audio_format in ("wmav1", "wmav2", "wmapro"):
        return "WMA"
    log.debug("Unknown audio format: '%s' in '%s'.", audio_format, scene_name)
    return audio_format


def format_video_codec(info: MediaInfoModel | None, scene_name: str | None) -> str:  # noqa: PLR0911, PLR0912
    if info is None or info.video_format is None:
        return ""
    video_format = info.video_format.strip()
    codec_id = info.video_codec_id or ""
    if not video_format:
        return ""
    # see definitions here: https://github.com/FFmpeg/FFmpeg/blob/master/libavcodec/codec_desc.c
    if codec_id == "x264":
        return "x264"
    if video_format == "h264":
        return _scene_name_match(scene_name, "AVC", "x264", "h264")
    if codec_id == "x265":
        return "x265"
    if video_format == "hevc":
        return _scene_name_match(scene_name, "HEVC", "x265", "h265")
    if video_format == "mpeg2video":
        return "MPEG2"
    if video_format == "mpeg1video":
        return "MPEG"
    if video_format == "mpeg4" or "msmpeg4" in video_format:
        if codec_id.upper() == "XVID":
            return "XviD"
        if codec_id in ("DIV3", "DX50") or codec_id.upper() == "DIVX":
            return "DivX"
        return ""
    if video_format == "vc1":
        return "VC1"
    if video_format == "av1":
        return "AV1"
    if "vp6" in video_format:
        return "VP6"
    if video_format in ("vp7", "vp8", "vp9"):
        return video_format.upper()
    if video_format in ("wmv1", "wmv2", "wmv3"):
        return "WMV"
    if video_format in ("qtrle", "rpza", "rv10", "rv20", "rv30", "rv40", "cinepak", "rawvideo", "msvideo1"):
        return ""
    log.debug("Unknown video format: '%s' in '%s'.", video_format, scene_name)
    return video_format


def _scene_name_match(scene_name: str | None, *tokens: str) -> str:
    name = remove_file_extension(scene_name) if scene_name and scene_name.strip() else ""
    for token in tokens:
        if token.lower() in name.lower():
            return token
    return tokens[-1]  # the last token is the default


def format_video_dynamic_range(info: MediaInfoModel) -> str:
    return VIDEO_DYNAMIC_RANGE_HDR if info.video_hdr_format != HdrFormat.NONE else ""


def format_video_dynamic_range_type(info: MediaInfoModel) -> str:
    return {
        HdrFormat.DOLBY_VISION: "DV",
        HdrFormat.DOLBY_VISION_HDR10: "DV HDR10",
        HdrFormat.DOLBY_VISION_HDR10_PLUS: "DV HDR10Plus",
        HdrFormat.DOLBY_VISION_HLG: "DV HLG",
        HdrFormat.DOLBY_VISION_SDR: "DV SDR",
        HdrFormat.HDR10: "HDR10",
        HdrFormat.HDR10_PLUS: "HDR10Plus",
        HdrFormat.HLG10: "HLG",
        HdrFormat.PQ10: "PQ",
    }.get(HdrFormat(info.video_hdr_format), "")


# -- the API's shape -----------------------------------------------------------------------------------------------


def resource(value: dict[str, Any] | None, scene_name: str | None) -> dict[str, Any] | None:
    """Radarr's MediaInfoResource (snake_case, languages as lists, run time in seconds), from a stored model or from
    the resource a Radarr or Sonarr import brought (camelCase, already formatted)."""
    if not value:
        return None
    if "videoCodec" in value or "audioCodec" in value:
        return _from_arr_resource(value)
    info = MediaInfoModel.from_dict(value)
    if info is None:
        return None
    return {
        "resolution": f"{info.width}x{info.height}" if info.width and info.height else None,
        "width": info.width,
        "height": info.height,
        "video_codec": format_video_codec(info, scene_name) or None,
        "video_bit_depth": info.video_bit_depth,
        "video_bitrate": info.video_bitrate,
        "video_fps": round(info.video_fps, 3),
        "video_dynamic_range": format_video_dynamic_range(info) or None,
        "video_dynamic_range_type": format_video_dynamic_range_type(info) or None,
        "audio_codec": format_audio_codec(info, scene_name) or None,
        "audio_channels": format_audio_channels(info),
        "audio_bitrate": info.audio_bitrate,
        "audio_stream_count": info.audio_stream_count,
        "audio_languages": two_letter(info.audio_languages),
        "subtitles": two_letter(info.subtitles),
        "run_time": info.run_time,
        "scan_type": info.scan_type,
    }


def two_letter(codes: list[str]) -> list[str]:
    """ISO 639-2 codes as ISO 639-1 where there is one ("eng" -> "en"), each once, for the API (Radarr's resource
    joins the three-letter codes)."""
    out: list[str] = []
    for code in codes:
        language = iso639.find(code)
        value = language.two if language else code
        if value not in out:
            out.append(value)
    return out


def _split(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(v) for v in value if v]
    return [v.strip() for v in str(value or "").split("/") if v.strip()]


def _from_arr_resource(value: dict[str, Any]) -> dict[str, Any]:
    resolution = value.get("resolution") or None
    width, height = 0, 0
    if resolution and "x" in str(resolution):
        try:
            width, height = (int(n) for n in str(resolution).split("x", 1))
        except ValueError:
            pass
    run_time = 0.0
    for part in str(value.get("runTime") or "").split(":"):
        try:
            run_time = run_time * 60 + float(part)
        except ValueError:
            run_time = 0.0
            break
    dynamic_range_type = value.get("videoDynamicRangeType") or None
    return {
        "resolution": resolution,
        "width": width,
        "height": height,
        "video_codec": value.get("videoCodec") or None,
        "video_bit_depth": int(value.get("videoBitDepth") or 0),
        "video_bitrate": int(value.get("videoBitrate") or 0),
        "video_fps": float(value.get("videoFps") or 0),
        "video_dynamic_range": value.get("videoDynamicRange") or ("HDR" if dynamic_range_type else None),
        "video_dynamic_range_type": dynamic_range_type,
        "audio_codec": value.get("audioCodec") or None,
        "audio_channels": float(value.get("audioChannels") or 0),
        "audio_bitrate": int(value.get("audioBitrate") or 0),
        "audio_stream_count": int(value.get("audioStreamCount") or 0),
        "audio_languages": two_letter(_split(value.get("audioLanguages"))),
        "subtitles": two_letter(_split(value.get("subtitles"))),
        "run_time": run_time,
        "scan_type": value.get("scanType") or None,
    }


# -- reading files (VideoFileInfoReader) --------------------------------------------------------------------------

_HLG = ("arib-std-b67",)
_PQ = ("smpte2084",)


def hdr_format(bit_depth: int, primaries: str | None, transfer: str | None, dolby_vision: str | None, hdr10_plus: bool, static_metadata: bool) -> HdrFormat:
    """VideoFileInfoReader.GetHdrFormat. `dolby_vision` is the base layer's compatibility ("HDR10", "SDR", "HLG",
    "" for none, None for no Dolby Vision); MediaInfo reports it where ffprobe's side data has the signal id."""
    if bit_depth < 10:
        return HdrFormat.NONE
    if dolby_vision is not None:
        if "HDR10" in dolby_vision:
            return HdrFormat.DOLBY_VISION_HDR10_PLUS if hdr10_plus else HdrFormat.DOLBY_VISION_HDR10
        if "SDR" in dolby_vision:
            return HdrFormat.DOLBY_VISION_SDR
        if "HLG" in dolby_vision:
            return HdrFormat.DOLBY_VISION_HLG
        return HdrFormat.DOLBY_VISION
    if primaries != "bt2020" or transfer not in (*_HLG, *_PQ):
        return HdrFormat.NONE
    if transfer in _HLG:
        return HdrFormat.HLG10
    if hdr10_plus:
        return HdrFormat.HDR10_PLUS
    if static_metadata:
        return HdrFormat.HDR10
    return HdrFormat.PQ10


# MediaInfo's format names -> ffprobe's codec names
_VIDEO_FORMATS = {
    "avc": "h264",
    "hevc": "hevc",
    "av1": "av1",
    "vc-1": "vc1",
    "vp6": "vp6",
    "vp7": "vp7",
    "vp8": "vp8",
    "vp9": "vp9",
    "mpeg-4 visual": "mpeg4",
    "ms-mpeg4 v1": "msmpeg4v1",
    "ms-mpeg4 v2": "msmpeg4v2",
    "ms-mpeg4 v3": "msmpeg4v3",
    "wmv1": "wmv1",
    "wmv2": "wmv2",
    "wmv3": "wmv3",
    "realvideo 4": "rv40",
    "realvideo 3": "rv30",
    "cinepak": "cinepak",
    "theora": "theora",
    "prores": "prores",
    "ffv1": "ffv1",
}
_AUDIO_FORMATS = {
    "ac-3": "ac3",
    "e-ac-3": "eac3",
    "dts": "dts",
    "mlp fba": "truehd",
    "truehd": "truehd",
    "aac": "aac",
    "usac": "aac",
    "flac": "flac",
    "opus": "opus",
    "vorbis": "vorbis",
    "pcm": "pcm_s16le",
    "adpcm": "adpcm_ms",
    "wma": "wmav2",
    "alac": "alac",
}
_PRIMARIES = {"bt.2020": "bt2020", "bt.709": "bt709", "bt.601 ntsc": "smpte170m", "bt.601 pal": "bt470bg"}
_TRANSFER = {"pq": "smpte2084", "smpte st 2084": "smpte2084", "hlg": "arib-std-b67", "arib std-b67": "arib-std-b67", "bt.709": "bt709"}


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _int(value: Any) -> int:
    try:
        return int(float(str(value).split("/")[0].strip()))
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(str(value).split("/")[0].strip())
    except (TypeError, ValueError):
        return 0.0


def _language(track: Any) -> str | None:
    """ffprobe's ISO 639-2 code ("eng") from MediaInfo's language ("en", "en-US")."""
    for candidate in [track.language, *(getattr(track, "other_language", None) or [])]:
        code = _text(candidate)
        if len(code) == 3 and code.isalpha() and code.islower():
            return code
    code = _text(track.language)
    if not code:
        return None
    iso = iso639.find(code)
    return iso.three if iso is not None else code.lower()


def _video_format(track: Any) -> str:
    name = _text(track.format).lower()
    if name == "mpeg video":
        return "mpeg1video" if "1" in _text(track.format_version) else "mpeg2video"
    return _VIDEO_FORMATS.get(name, name)


def _video_codec_id(track: Any) -> str:
    library = _text(getattr(track, "writing_library", None) or getattr(track, "encoded_library_name", None)).lower()
    if library.startswith("x264"):
        return "x264"
    if library.startswith("x265"):
        return "x265"
    return _text(track.codec_id)


def _audio_format(track: Any) -> str:
    name = _text(track.format).lower()
    if name == "mpeg audio":
        profile = _text(track.format_profile).lower()
        return "mp2" if "layer 2" in profile else "mp3"
    return _AUDIO_FORMATS.get(name, name)


def _audio_codec_and_profile(track: Any, audio_format: str) -> tuple[str, str]:  # noqa: PLR0911
    """ffprobe's codec tag and profile, which the formatter reads Atmos, DTS-HD and HE-AAC from."""
    features = _text(getattr(track, "format_additionalfeatures", None))
    commercial = _text(getattr(track, "format_commercial_ifany", None)) + " " + _text(getattr(track, "format_commercial", None))
    codec_id = _text(track.codec_id)
    if audio_format == "eac3":
        return ("ec+3", "Dolby Digital Plus + Dolby Atmos") if "JOC" in features or "Atmos" in commercial else (codec_id, "")
    if audio_format == "truehd":
        return ("thd+", "Dolby TrueHD + Dolby Atmos") if "16-ch" in features or "Atmos" in commercial else (codec_id, "")
    if audio_format == "dts":
        words = features.split()
        if "X" in words or "DTS:X" in commercial:
            return codec_id, "DTS-HD MA + DTS:X"
        if "XLL" in words or "Master Audio" in commercial:
            return codec_id, "DTS-HD MA"
        if "XBR" in words or "High Resolution" in commercial:
            return codec_id, "DTS-HD HRA"
        if "LBR" in words or "Express" in commercial:
            return codec_id, "DTS Express"
        if "ES" in words or "XCh" in words or "DTS-ES" in commercial:
            return codec_id, "DTS-ES"
        if "X96" in words or "96/24" in commercial:
            return codec_id, "DTS 96/24"
        return codec_id, "DTS"
    if audio_format == "aac":
        if _text(track.format).lower() == "usac":
            return codec_id, "xHE-AAC"
        if "SBR" in features or "HE-AAC" in _text(track.format_profile):
            return codec_id, "HE-AAC"
    return codec_id, _text(track.format_profile)


# ffprobe's default layout for a channel count, when MediaInfo doesn't say where the channels are
_DEFAULT_LAYOUTS = {1: "1.0", 2: "2.0", 3: "2.1", 4: "4.0", 5: "5.0", 6: "5.1", 7: "6.1", 8: "7.1"}


def _channel_positions(track: Any) -> str | None:
    """ffprobe's layout ("5.1", "2.0") from MediaInfo's "3/2/0.1" (front/side/back.LFE)."""
    for value in [*(getattr(track, "other_channel_positions", None) or []), getattr(track, "channel_positions", None)]:
        text = _text(value)
        match = regex.fullmatch(r"(\d+)/(\d+)(?:/(\d+))?(?:\.(\d+))?", text)
        if match:
            main = sum(int(n) for n in match.groups()[:3] if n)
            return f"{main}.{match.group(4) or 0}"
    return _DEFAULT_LAYOUTS.get(_int(getattr(track, "channel_s", None)))


def parse(tracks: list[Any]) -> MediaInfoModel:
    """A MediaInfoModel from MediaInfo's tracks (pymediainfo Track objects or anything with the same attributes)."""
    general = next((t for t in tracks if t.track_type == "General"), None)
    videos = [t for t in tracks if t.track_type == "Video"]
    audios = [t for t in tracks if t.track_type == "Audio"]
    texts = [t for t in tracks if t.track_type == "Text"]
    # GetPrimaryVideoStream: cover art and motion images come before the main stream
    video = next((t for t in videos if _text(t.format).lower() not in ("jpeg", "png", "mjpeg")), videos[0] if videos else None)
    audio = next((t for t in audios if _text(getattr(t, "default", "")).lower() == "yes"), audios[0] if audios else None)
    info = MediaInfoModel(container_format=_text(general.format) or None if general is not None else None)
    if video is not None:
        info.video_format = _video_format(video)
        info.video_codec_id = _video_codec_id(video)
        info.video_profile = _text(video.format_profile) or None
        info.video_bitrate = _int(video.bit_rate)
        info.video_bit_depth = _int(video.bit_depth) or 8
        info.video_multi_view_count = 2 if _int(getattr(video, "multiview_count", 0)) > 1 else 1
        info.video_colour_primaries = _PRIMARIES.get(_text(video.colour_primaries).lower(), _text(video.colour_primaries).lower() or None)
        info.video_transfer_characteristics = _TRANSFER.get(_text(video.transfer_characteristics).lower(), _text(video.transfer_characteristics).lower() or None)
        info.width = _int(video.width)
        info.height = _int(video.height)
        info.video_fps = _float(video.frame_rate)
        info.scan_type = "Interlaced" if _text(video.scan_type).lower() in ("interlaced", "mbaff", "paff") else "Progressive"
        hdr = _text(getattr(video, "hdr_format", None)) + " " + _text(getattr(video, "hdr_format_profile", None))
        compatibility = _text(getattr(video, "hdr_format_compatibility", None))
        info.video_hdr_format = hdr_format(
            info.video_bit_depth,
            info.video_colour_primaries,
            info.video_transfer_characteristics,
            compatibility if "Dolby Vision" in hdr else None,
            "2094" in hdr or "HDR10+" in compatibility,
            "2086" in hdr or bool(_text(getattr(video, "mastering_display_color_primaries", None))) or bool(_text(getattr(video, "maximum_content_light_level", None))),
        )
    if audio is not None:
        info.audio_format = _audio_format(audio)
        info.audio_codec_id, info.audio_profile = _audio_codec_and_profile(audio, info.audio_format)
        info.audio_bitrate = _int(audio.bit_rate)
        info.audio_channels = _int(getattr(audio, "channel_s", None))
        info.audio_channel_positions = _channel_positions(audio)
    info.audio_stream_count = len(audios)
    info.audio_languages = [code for code in (_language(t) for t in audios) if code]
    info.subtitles = [code for code in (_language(t) for t in texts) if code]
    # GetBestRuntime: the video's, then the audio's, then the container's (ms)
    durations = [_float(t.duration) for t in (video, audio, general) if t is not None]
    info.run_time = next((d for d in durations if d > 0), 0.0) / 1000
    return info


def available() -> bool:
    """Whether the MediaInfo library can be loaded on this machine."""
    try:
        from pymediainfo import MediaInfo
    except ImportError:
        return False
    try:
        return bool(MediaInfo.can_parse())
    except Exception:  # noqa: BLE001
        return False


# Mastarr: what recent reads found, by path, kept while the file's size and modified time stay the same. A disk scan
# reads every video the library doesn't hold (a second copy, an episode TMDB doesn't list) and finds the same thing
# twice a day: MediaInfo reads tens of megabytes of each over the network.
CACHE_SIZE = 1000
_cache: OrderedDict[str, tuple[tuple[int, int], str]] = OrderedDict()  # as JSON: a kilobyte each
_cache_lock = threading.Lock()


def forget() -> None:
    with _cache_lock:
        _cache.clear()


def read(path: str) -> dict[str, Any] | None:
    """VideoFileInfoReader.GetMediaInfo: the stored model for a video file; None when it can't be read (disc images and
    streams aren't read, as in Radarr)."""
    if os.path.splitext(path)[1].lower() in DISK_EXTENSIONS | STREAMING_EXTENSIONS:
        return None
    try:
        st = os.stat(path)
    except OSError:
        log.debug("Media file does not exist: %s", path)
        return None
    key = (st.st_size, st.st_mtime_ns)
    with _cache_lock:
        kept = _cache.get(path)
        if kept is not None and kept[0] == key:
            _cache.move_to_end(path)
            return json.loads(kept[1])
    info = _read(path)
    if info is not None:
        with _cache_lock:
            _cache[path] = (key, json.dumps(info, separators=(",", ":")))
            _cache.move_to_end(path)
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return info


def _read(path: str) -> dict[str, Any] | None:
    try:
        from pymediainfo import MediaInfo

        parsed = MediaInfo.parse(path)
    except FileNotFoundError:
        log.debug("Media file does not exist: %s", path)
        return None
    except Exception as e:  # noqa: BLE001 - a broken file must not break an import
        log.error("Unable to parse media info from file: %s (%s)", path, e)
        return None
    finally:
        disk.drop_cache(path)  # read once: don't leave it in the page cache
    try:
        return parse(list(parsed.tracks)).to_dict()
    except Exception:  # noqa: BLE001
        log.exception("Unable to parse media info from file: %s", path)
        return None
