"""The {MediaInfo ...} naming tokens, shared by movie and episode names.

Ported from Radarr src/NzbDrone.Core/Organizer/FileNameBuilder.cs (AddMediaInfoTokens, GetLanguagesToken); Sonarr's
FileNameBuilder has the same tokens.
TODO(ref): UpdateMediaInfoIfNeeded (reading a file again when a token needs a newer schema revision) isn't needed yet:
Mastarr's first schema has every field.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from mastarr.core import languages as iso639
from mastarr.mediafiles import mediainfo


def languages_token(languages: list[str], filter_: str | None, skip_english_only: bool, quoted: bool) -> str:
    """GetLanguagesToken: two-letter codes joined by "+", filtered by the token's format (":DE", ":-NL", ":EN+")."""
    tokens = [item.strip() for item in languages if item and item.strip() and item != "und"]
    for i, token in enumerate(tokens):
        # CultureInfo(token).TwoLetterISOLanguageName; a code it doesn't know stays as it is
        iso = iso639.find(token) if len(token) <= 3 else None
        if iso is not None:
            tokens[i] = iso.two.upper()
    tokens = list(dict.fromkeys(tokens))
    filtered = tokens
    if filter_ and filter_.strip():
        if filter_.startswith("-"):
            excluded = filter_.split("-")
            filtered = [t for t in tokens if t not in excluded]
        else:
            filtered = [t for t in dict.fromkeys(filter_.split("+")) if t in tokens]
    if filter_ and filter_.strip() and filter_.endswith("+") and len(filtered) != len(tokens):
        filtered.append("--")
    if skip_english_only and filtered == ["EN"]:
        return ""
    response = "+".join(filtered)
    return f"[{response}]" if quoted and response.strip() else response


def add_media_info_tokens(handlers: Any, value: dict[str, Any] | None, scene_name: str) -> None:
    """AddMediaInfoTokens: nothing when the file hasn't been read (the tokens come out empty)."""
    info = mediainfo.MediaInfoModel.from_dict(value)
    if info is None:
        return
    video_codec = mediainfo.format_video_codec(info, scene_name) or ""
    audio_codec = mediainfo.format_audio_codec(info, scene_name) or ""
    audio_channels = mediainfo.format_audio_channels(info)
    audio_languages = list(info.audio_languages or [])
    subtitles = list(info.subtitles or [])
    video_bit_depth = str(info.video_bit_depth) if info.video_bit_depth > 0 else "8"
    channels = f"{audio_channels:.1f}" if audio_channels > 0 else ""
    three_d = "3D" if info.video_multi_view_count > 1 else ""

    def fixed(text: str) -> Callable[[Any], str]:
        return lambda m: text

    handlers["{MediaInfo Video}"] = fixed(video_codec)
    handlers["{MediaInfo VideoCodec}"] = fixed(video_codec)
    handlers["{MediaInfo VideoBitDepth}"] = fixed(video_bit_depth)
    handlers["{MediaInfo Audio}"] = fixed(audio_codec)
    handlers["{MediaInfo AudioCodec}"] = fixed(audio_codec)
    handlers["{MediaInfo AudioChannels}"] = fixed(channels)
    handlers["{MediaInfo AudioLanguages}"] = lambda m: languages_token(audio_languages, m.custom_format, True, True)
    handlers["{MediaInfo AudioLanguagesAll}"] = lambda m: languages_token(audio_languages, m.custom_format, False, True)
    handlers["{MediaInfo SubtitleLanguages}"] = lambda m: languages_token(subtitles, m.custom_format, False, True)
    handlers["{MediaInfo SubtitleLanguagesAll}"] = lambda m: languages_token(subtitles, m.custom_format, False, True)
    handlers["{MediaInfo 3D}"] = fixed(three_d)
    handlers["{MediaInfo Simple}"] = fixed(f"{video_codec} {audio_codec}")
    handlers["{MediaInfo Full}"] = lambda m: f"{video_codec} {audio_codec}{languages_token(audio_languages, m.custom_format, True, True)} {languages_token(subtitles, m.custom_format, False, True)}"
    handlers["{MediaInfo VideoDynamicRange}"] = fixed(mediainfo.format_video_dynamic_range(info))
    handlers["{MediaInfo VideoDynamicRangeType}"] = fixed(mediainfo.format_video_dynamic_range_type(info))
