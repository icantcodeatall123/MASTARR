"""How well a subtitle fits a video: what's known about each, their matches, and the score.

Ported from Bazarr's subliminal_patch (score.py: DEFAULT_SCORES and ComputeScore) and subliminal (score.py's
equivalent matches, utils.hash_opensubtitles). Bazarr guesses release details with guessit; Mastarr reads them with a
few regexes for what the score uses (source, resolution, codecs, release group).
TODO(ref): Bazarr's edition and streaming-service matches, hash validation by other matches, and frame-rate checks.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Any

import regex

# Bazarr's subliminal_patch DEFAULT_SCORES: a hash match is worth one less than every other match together
SCORES: dict[str, dict[str, int]] = {
    "episode": {"hash": 359, "series": 160, "year": 90, "season": 30, "episode": 30, "source": 25, "release_group": 20, "audio_codec": 1, "resolution": 1, "video_codec": 1, "hearing_impaired": 1, "streaming_service": 1},
    "movie": {"hash": 179, "title": 60, "year": 40, "source": 30, "edition": 30, "release_group": 15, "audio_codec": 1, "resolution": 1, "video_codec": 1, "hearing_impaired": 1, "streaming_service": 1},
}  # fmt: skip

# subliminal's equivalent release groups
EQUIVALENT_GROUPS = ({"FRAMESTOR", "W4NK3R", "BHDSTUDIO"}, {"LOL", "DIMENSION"}, {"ASAP", "IMMERSE", "FLEET"}, {"AVS", "SVA"})

_SOURCES = (
    ("Blu-ray", regex.compile(r"\b(?:blu-?ray|bd-?rip|br-?rip|bd(?:remux|25|50)?|remux)\b", regex.I)),
    ("Web", regex.compile(r"\b(?:web-?dl|web-?rip|web|amzn|nf|dsnp|hmax|atvp)\b", regex.I)),
    ("HDTV", regex.compile(r"\b(?:hdtv|pdtv|sdtv|dsr|tvrip)\b", regex.I)),
    ("DVD", regex.compile(r"\b(?:dvd-?rip|dvd(?:r|5|9)?|ntsc|pal)\b", regex.I)),
)
_RESOLUTION = regex.compile(r"\b(2160|1080|720|576|480)[pi]\b|\b(4k|uhd)\b", regex.I)
_VIDEO = (
    ("H.265", regex.compile(r"\b(?:x[ .]?265|h[ .]?265|hevc)\b", regex.I)),
    ("H.264", regex.compile(r"\b(?:x[ .]?264|h[ .]?264|avc)\b", regex.I)),
    ("AV1", regex.compile(r"\bav1\b", regex.I)),
    ("Xvid", regex.compile(r"\bxvid\b", regex.I)),
)
_AUDIO = (
    ("Dolby Atmos", regex.compile(r"\batmos\b", regex.I)),
    ("DTS-HD", regex.compile(r"\bdts-?hd(?:[ .-]?ma)?\b|\bdts-?x\b", regex.I)),
    ("Dolby TrueHD", regex.compile(r"\btrue-?hd\b", regex.I)),
    ("DTS", regex.compile(r"\bdts\b", regex.I)),
    ("Dolby Digital Plus", regex.compile(r"\b(?:ddp|dd\+|e-?ac-?3)", regex.I)),
    ("Dolby Digital", regex.compile(r"\b(?:dd|ac-?3)(?:[ .]?[25]\.[01])?\b", regex.I)),
    ("AAC", regex.compile(r"\baac", regex.I)),
    ("FLAC", regex.compile(r"\bflac\b", regex.I)),
)
_GROUP = regex.compile(r"-(?<group>[a-z0-9]+)(?:\[[^\]]*\])?$", regex.I)
_NOT_GROUP = regex.compile(r"\d{3,4}[pi]|x26[45]|h26[45]|hevc|avc|web|webrip|web-?dl|hdtv|bluray|bdrip|dvdrip|dvd|remux|proper|repack|internal|hd|sd|\d+", regex.I)
_EXTENSION = regex.compile(r"\.(?:mkv|mp4|avi|m4v|ts|wmv|mov|srt|ass|ssa|sub|vtt)$", regex.I)


@dataclass
class ReleaseInfo:
    source: str | None = None
    resolution: str | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    release_group: str | None = None


def release_info(name: str | None) -> ReleaseInfo:
    """The parts of a release name the score uses."""
    if not name:
        return ReleaseInfo()
    name = _EXTENSION.sub("", name.strip())
    spaced = regex.sub(r"[._]", " ", name)
    info = ReleaseInfo()
    info.source = next((s for s, pattern in _SOURCES if pattern.search(spaced)), None)
    resolution = _RESOLUTION.search(spaced)
    if resolution:
        info.resolution = "2160p" if resolution.group(2) else f"{resolution.group(1)}p"
    info.video_codec = next((c for c, pattern in _VIDEO if pattern.search(spaced)), None)
    info.audio_codec = next((c for c, pattern in _AUDIO if pattern.search(spaced)), None)
    group = _GROUP.search(name)
    if group and not regex.fullmatch(r"\d{3,4}p|x26[45]|h26[45]|dl|web|hevc", group.group("group"), regex.I):
        info.release_group = group.group("group")
    return info


@dataclass
class Video:
    """What's known about the file a subtitle is wanted for."""

    kind: str  # movie | episode
    path: str
    size: int
    title: str  # the movie's or the series' title
    year: int
    release_name: str
    info: ReleaseInfo
    imdb_id: str | None = None  # the movie's
    tmdb_id: int | None = None
    series_imdb_id: str | None = None
    series_tvdb_id: int | None = None
    season: int | None = None
    episode: int | None = None
    original_language: str | None = None  # ISO 639-1
    audio_languages: list[str] = field(default_factory=list)  # ISO 639-2, from media info
    embedded_subtitles: list[str] = field(default_factory=list)
    _hash: str | None = None

    def opensubtitles_hash(self) -> str | None:
        if self._hash is None:
            self._hash = hash_opensubtitles(self.path) or ""
        return self._hash or None


@dataclass
class Candidate:
    """A subtitle a provider offered."""

    provider: str
    key: str  # the provider's id for it
    language: str  # ISO 639-1
    releases: list[str]
    hearing_impaired: bool = False
    forced: bool = False
    matches: set[str] = field(default_factory=set)  # what the provider knows matches: imdb_id, hash, series_imdb_id, ...
    season: int | None = None
    episode: int | None = None
    downloads: int = 0
    page_link: str | None = None
    data: dict[str, Any] = field(default_factory=dict)  # what the provider needs to download it
    score: int = 0
    percent: float = 0.0

    @property
    def id(self) -> str:
        return f"{self.provider}:{self.key}"


def _groups_equal(a: str, b: str) -> bool:
    a, b = a.upper(), b.upper()
    if a == b:
        return True
    return any(a in group and b in group for group in EQUIVALENT_GROUPS)


def matches(candidate: Candidate, video: Video) -> set[str]:
    """Subtitle.get_matches: what the provider knows, and what its release names share with the video's."""
    found = set(candidate.matches)
    if video.kind == "episode":
        if candidate.season is not None and video.season is not None and candidate.season == video.season:
            found.add("season")
        if candidate.episode is not None and video.episode is not None and candidate.episode == video.episode:
            found.add("episode")
    for release in candidate.releases:
        info = release_info(release)
        if not info.release_group:
            # Addic7ed names versions by group, alone or after the source ("LOL", "DVDRip ORPHEUS")
            last = regex.split(r"[ .]+", release.strip())[-1]
            if regex.fullmatch(r"[A-Za-z0-9]{2,}", last) and not _NOT_GROUP.fullmatch(last):
                info.release_group = last
        if info.release_group and video.info.release_group and _groups_equal(info.release_group, video.info.release_group):
            found.add("release_group")
        if info.source and info.source == video.info.source:
            found.add("source")
        if info.resolution and info.resolution == video.info.resolution:
            found.add("resolution")
        if info.video_codec and info.video_codec == video.info.video_codec:
            found.add("video_codec")
        if info.audio_codec and info.audio_codec == video.info.audio_codec:
            found.add("audio_codec")
    return found


def score(candidate: Candidate, video: Video, hearing_impaired: bool | None) -> int:
    """ComputeScore: a hash match counts alone; ids stand for the title, year, season and episode; the hearing-impaired
    preference adds one."""
    scores = SCORES[video.kind]
    found = matches(candidate, video)
    if "hash" in found:
        found &= {"hash"}
    equivalents: set[str] = set()
    if video.kind == "episode":
        if "title" in found:
            equivalents.add("episode")
        if "series_imdb_id" in found:
            equivalents |= {"series", "year"}
        if "imdb_id" in found:
            equivalents |= {"series", "year", "season", "episode"}
        if "tvdb_id" in found:
            equivalents |= {"series", "year", "season", "episode", "title"}
        if "series_tvdb_id" in found:
            equivalents |= {"series", "year"}
    elif "imdb_id" in found:
        equivalents |= {"title", "year"}
    found |= equivalents
    if hearing_impaired is not None and candidate.hearing_impaired == hearing_impaired:
        found.add("hearing_impaired")
    return sum(scores.get(m, 0) for m in found)


def percent(points: int, kind: str) -> float:
    """A score as a share of a hash match's (Bazarr's minimum scores are set as these)."""
    return round(min(100.0, points * 100 / SCORES[kind]["hash"]), 1)


def hash_opensubtitles(path: str) -> str | None:
    """subliminal utils.hash_opensubtitles: the file size plus the first and last 64 KiB as little-endian 64-bit
    numbers, modulo 2^64. None for files under 128 KiB or that can't be read."""
    size_of = struct.calcsize("<q")
    try:
        size = os.path.getsize(path)
        if size < 65536 * 2:
            return None
        value = size
        with open(path, "rb") as f:
            for offset in (0, max(0, size - 65536)):
                f.seek(offset)
                chunk = f.read(65536)
                for (number,) in struct.iter_unpack("<q", chunk[: len(chunk) - len(chunk) % size_of]):
                    value = (value + number) & 0xFFFFFFFFFFFFFFFF
    except OSError:
        return None
    return f"{value:016x}"
