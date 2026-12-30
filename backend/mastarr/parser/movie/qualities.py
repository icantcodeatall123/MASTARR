"""Movie qualities.

Ported from Radarr: src/NzbDrone.Core/Qualities/{Quality,QualitySource,Modifier,Revision,
QualityModel,QualityDetectionSource,QualityDefinition,QualityDefinitionLimits,QualityFinder}.cs
and MediaFiles/{MediaFileExtensions,FileExtensions}.cs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import Any, ClassVar

from mastarr.parser.common import IGNORE_CASE, net_regex

log = logging.getLogger(__name__)


class QualitySource(IntEnum):
    UNKNOWN = 0
    CAM = 1
    TELESYNC = 2
    TELECINE = 3
    WORKPRINT = 4
    DVD = 5
    TV = 6
    WEBDL = 7
    WEBRIP = 8
    BLURAY = 9


class Modifier(IntEnum):
    NONE = 0
    REGIONAL = 1
    SCREENER = 2
    RAWHD = 3
    BRDISK = 4
    REMUX = 5


class QualityDetectionSource(IntEnum):
    Unknown = 0
    Name = 1
    Extension = 2
    MediaInfo = 3


@dataclass(frozen=True, eq=False)
class Quality:
    id: int
    name: str
    source: QualitySource
    resolution: int
    modifier: Modifier = Modifier.NONE

    Unknown: ClassVar[Quality]
    WORKPRINT: ClassVar[Quality]
    CAM: ClassVar[Quality]
    TELESYNC: ClassVar[Quality]
    TELECINE: ClassVar[Quality]
    DVDSCR: ClassVar[Quality]
    REGIONAL: ClassVar[Quality]
    SDTV: ClassVar[Quality]
    DVD: ClassVar[Quality]
    DVDR: ClassVar[Quality]
    HDTV720p: ClassVar[Quality]
    HDTV1080p: ClassVar[Quality]
    HDTV2160p: ClassVar[Quality]
    WEBDL480p: ClassVar[Quality]
    WEBDL720p: ClassVar[Quality]
    WEBDL1080p: ClassVar[Quality]
    WEBDL2160p: ClassVar[Quality]
    Bluray480p: ClassVar[Quality]
    Bluray576p: ClassVar[Quality]
    Bluray720p: ClassVar[Quality]
    Bluray1080p: ClassVar[Quality]
    Bluray2160p: ClassVar[Quality]
    Remux1080p: ClassVar[Quality]
    Remux2160p: ClassVar[Quality]
    BRDISK: ClassVar[Quality]
    RAWHD: ClassVar[Quality]
    WEBRip480p: ClassVar[Quality]
    WEBRip720p: ClassVar[Quality]
    WEBRip1080p: ClassVar[Quality]
    WEBRip2160p: ClassVar[Quality]
    All: ClassVar[list[Quality]]

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Quality) and other.id == self.id

    def __hash__(self) -> int:
        return hash(self.id)

    def __str__(self) -> str:
        return self.name

    def __int__(self) -> int:
        return self.id

    @classmethod
    def find_by_id(cls, id: int) -> Quality:  # noqa: A002
        if id == 0:
            return cls.Unknown
        try:
            return _LOOKUP[id]
        except KeyError as exc:
            raise ValueError("ID does not match a known quality") from exc


_S, _M = QualitySource, Modifier
_QUALITIES = [
    # Unable to determine
    ("Unknown", 0, "Unknown", _S.UNKNOWN, 0, _M.NONE),
    # Pre-release
    ("WORKPRINT", 24, "WORKPRINT", _S.WORKPRINT, 0, _M.NONE),
    ("CAM", 25, "CAM", _S.CAM, 0, _M.NONE),
    ("TELESYNC", 26, "TELESYNC", _S.TELESYNC, 0, _M.NONE),
    ("TELECINE", 27, "TELECINE", _S.TELECINE, 0, _M.NONE),
    ("DVDSCR", 28, "DVDSCR", _S.DVD, 480, _M.SCREENER),
    ("REGIONAL", 29, "REGIONAL", _S.DVD, 480, _M.REGIONAL),
    # SD
    ("SDTV", 1, "SDTV", _S.TV, 480, _M.NONE),
    ("DVD", 2, "DVD", _S.DVD, 0, _M.NONE),
    ("DVDR", 23, "DVD-R", _S.DVD, 480, _M.REMUX),
    # HDTV
    ("HDTV720p", 4, "HDTV-720p", _S.TV, 720, _M.NONE),
    ("HDTV1080p", 9, "HDTV-1080p", _S.TV, 1080, _M.NONE),
    ("HDTV2160p", 16, "HDTV-2160p", _S.TV, 2160, _M.NONE),
    # Web-DL
    ("WEBDL480p", 8, "WEBDL-480p", _S.WEBDL, 480, _M.NONE),
    ("WEBDL720p", 5, "WEBDL-720p", _S.WEBDL, 720, _M.NONE),
    ("WEBDL1080p", 3, "WEBDL-1080p", _S.WEBDL, 1080, _M.NONE),
    ("WEBDL2160p", 18, "WEBDL-2160p", _S.WEBDL, 2160, _M.NONE),
    # Bluray
    ("Bluray480p", 20, "Bluray-480p", _S.BLURAY, 480, _M.NONE),
    ("Bluray576p", 21, "Bluray-576p", _S.BLURAY, 576, _M.NONE),
    ("Bluray720p", 6, "Bluray-720p", _S.BLURAY, 720, _M.NONE),
    ("Bluray1080p", 7, "Bluray-1080p", _S.BLURAY, 1080, _M.NONE),
    ("Bluray2160p", 19, "Bluray-2160p", _S.BLURAY, 2160, _M.NONE),
    ("Remux1080p", 30, "Remux-1080p", _S.BLURAY, 1080, _M.REMUX),
    ("Remux2160p", 31, "Remux-2160p", _S.BLURAY, 2160, _M.REMUX),
    ("BRDISK", 22, "BR-DISK", _S.BLURAY, 1080, _M.BRDISK),
    # Others
    ("RAWHD", 10, "Raw-HD", _S.TV, 1080, _M.RAWHD),
    ("WEBRip480p", 12, "WEBRip-480p", _S.WEBRIP, 480, _M.NONE),
    ("WEBRip720p", 14, "WEBRip-720p", _S.WEBRIP, 720, _M.NONE),
    ("WEBRip1080p", 15, "WEBRip-1080p", _S.WEBRIP, 1080, _M.NONE),
    ("WEBRip2160p", 17, "WEBRip-2160p", _S.WEBRIP, 2160, _M.NONE),
]
for _attr, _id, _name, _src, _res, _mod in _QUALITIES:
    setattr(Quality, _attr, Quality(_id, _name, _src, _res, _mod))

Quality.All = [
    getattr(Quality, a)
    for a in (
        "Unknown WORKPRINT CAM TELESYNC TELECINE DVDSCR REGIONAL SDTV DVD DVDR HDTV720p HDTV1080p HDTV2160p "
        "WEBDL480p WEBDL720p WEBDL1080p WEBDL2160p WEBRip480p WEBRip720p WEBRip1080p WEBRip2160p Bluray480p "
        "Bluray576p Bluray720p Bluray1080p Bluray2160p Remux1080p Remux2160p BRDISK RAWHD"
    ).split()
]
_LOOKUP = {q.id: q for q in Quality.All}


@dataclass(eq=False)
class Revision:
    version: int = 1
    real: int = 0
    is_repack: bool = False

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Revision) and other.version == self.version and other.real == self.real

    def __hash__(self) -> int:
        return self.version ^ (self.real << 8)

    def compare_to(self, other: Revision) -> int:
        if self.real > other.real:
            return 1
        if self.real < other.real:
            return -1
        if self.version > other.version:
            return 1
        if self.version < other.version:
            return -1
        return 0

    def __gt__(self, other: Revision | None) -> bool:
        return True if other is None else self.compare_to(other) > 0

    def __lt__(self, other: Revision | None) -> bool:
        return False if other is None else self.compare_to(other) < 0

    def __ge__(self, other: Revision | None) -> bool:
        return True if other is None else self.compare_to(other) >= 0

    def __le__(self, other: Revision | None) -> bool:
        return False if other is None else self.compare_to(other) <= 0

    def __str__(self) -> str:
        return f"v{self.version}" + (f" Real:{self.real}" if self.real > 0 else "")


@dataclass(eq=False)
class QualityModel:
    quality: Quality = field(default_factory=lambda: Quality.Unknown)
    revision: Revision = field(default_factory=Revision)
    source_detection_source: QualityDetectionSource = QualityDetectionSource.Unknown
    resolution_detection_source: QualityDetectionSource = QualityDetectionSource.Unknown
    modifier_detection_source: QualityDetectionSource = QualityDetectionSource.Unknown
    revision_detection_source: QualityDetectionSource = QualityDetectionSource.Unknown

    def __eq__(self, other: object) -> bool:
        return isinstance(other, QualityModel) and other.quality.id == self.quality.id and other.revision == self.revision

    def __hash__(self) -> int:
        return hash((self.quality.id, hash(self.revision)))

    def __str__(self) -> str:
        return f"{self.quality} {self.revision}"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> QualityModel:
        """The inverse of to_dict (stored quality JSON: grabs, history, files, blocklist)."""
        quality = data.get("quality") or {}
        revision = data.get("revision") or {}
        return cls(
            Quality.find_by_id(int(quality.get("id", 0))),
            Revision(version=int(revision.get("version", 1)), real=int(revision.get("real", 0)), is_repack=bool(revision.get("is_repack", False))),
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "quality": {"id": self.quality.id, "name": self.quality.name, "source": self.quality.source.name.lower(),
                        "resolution": self.quality.resolution, "modifier": self.quality.modifier.name.lower()},
            "revision": {"version": self.revision.version, "real": self.revision.real, "is_repack": self.revision.is_repack},
        }  # fmt: skip


# -- QualityDefinition defaults (Quality.DefaultQualityDefinitions) ---------------------------

QUALITY_DEFINITION_MIN = 0  # QualityDefinitionLimits.Min
QUALITY_DEFINITION_MAX = 2000  # QualityDefinitionLimits.Max


@dataclass
class QualityDefinition:
    quality: Quality
    weight: int
    min_size: float | None
    max_size: float | None
    preferred_size: float | None
    group_name: str | None = None

    @property
    def title(self) -> str:
        return self.quality.name


_Q = Quality
DEFAULT_QUALITY_DEFINITIONS: list[QualityDefinition] = [
    QualityDefinition(_Q.Unknown, 1, 0, 100, 95),
    QualityDefinition(_Q.WORKPRINT, 2, 0, 100, 95),
    QualityDefinition(_Q.CAM, 3, 0, 100, 95),
    QualityDefinition(_Q.TELESYNC, 4, 0, 100, 95),
    QualityDefinition(_Q.TELECINE, 5, 0, 100, 95),
    QualityDefinition(_Q.REGIONAL, 6, 0, 100, 95),
    QualityDefinition(_Q.DVDSCR, 7, 0, 100, 95),
    QualityDefinition(_Q.SDTV, 8, 0, 100, 95),
    QualityDefinition(_Q.DVD, 9, 0, 100, 95),
    QualityDefinition(_Q.DVDR, 10, 0, 100, 95),
    QualityDefinition(_Q.WEBDL480p, 11, 0, 100, 95, "WEB 480p"),
    QualityDefinition(_Q.WEBRip480p, 11, 0, 100, 95, "WEB 480p"),
    QualityDefinition(_Q.Bluray480p, 12, 0, 100, 95),
    QualityDefinition(_Q.Bluray576p, 13, 0, 100, 95),
    QualityDefinition(_Q.HDTV720p, 14, 0, 100, 95),
    QualityDefinition(_Q.WEBDL720p, 15, 0, 100, 95, "WEB 720p"),
    QualityDefinition(_Q.WEBRip720p, 15, 0, 100, 95, "WEB 720p"),
    QualityDefinition(_Q.Bluray720p, 16, 0, 100, 95),
    QualityDefinition(_Q.HDTV1080p, 17, 0, 100, 95),
    QualityDefinition(_Q.WEBDL1080p, 18, 0, 100, 95, "WEB 1080p"),
    QualityDefinition(_Q.WEBRip1080p, 18, 0, 100, 95, "WEB 1080p"),
    QualityDefinition(_Q.Bluray1080p, 19, 0, None, None),
    QualityDefinition(_Q.Remux1080p, 20, 0, None, None),
    QualityDefinition(_Q.HDTV2160p, 21, 0, None, None),
    QualityDefinition(_Q.WEBDL2160p, 22, 0, None, None, "WEB 2160p"),
    QualityDefinition(_Q.WEBRip2160p, 22, 0, None, None, "WEB 2160p"),
    QualityDefinition(_Q.Bluray2160p, 23, 0, None, None),
    QualityDefinition(_Q.Remux2160p, 24, 0, None, None),
    QualityDefinition(_Q.BRDISK, 25, 0, None, None),
    QualityDefinition(_Q.RAWHD, 26, 0, None, None),
]


def find_by_source_and_resolution(source: QualitySource, resolution: int, modifier: Modifier) -> Quality:
    """QualityFinder.FindBySourceAndResolution."""
    # Check for a perfect 3-way match
    matching = [q for q in Quality.All if q.source == source and q.resolution == resolution and q.modifier == modifier]
    if len(matching) > 1:
        raise ValueError("Sequence contains more than one matching element")  # SingleOrDefault
    if matching:
        return matching[0]

    # Check for Source and Modifier Match for Qualities with Unknown Resolution
    unknown_res = [
        q for q in Quality.All
        if q.source == source and q.resolution == 0 and q.modifier == modifier and q != Quality.Unknown
    ]  # fmt: skip
    if unknown_res:
        if len(unknown_res) == 1:
            return unknown_res[0]
        for quality in unknown_res:
            if quality.source >= source:
                log.warning("Unable to find exact quality for %s, %s, and %s. Using %s as fallback", source.name, resolution, modifier.name, quality)
                return quality

    # Check for Modifier match
    matching_resolution = sorted(
        (q for q in Quality.All if q.modifier == modifier and q.resolution == resolution), key=lambda q: q.source
    )
    nearest = Quality.Unknown
    for quality in matching_resolution:
        if quality.source >= source:
            nearest = quality
            break
    log.warning("Unable to find exact quality for %s, %s, and %s. Using %s as fallback", source.name, resolution, modifier.name, nearest)
    return nearest


def with_resolution(quality: Quality, resolution: int) -> Quality:
    """C# mutates the fresh Quality instance returned by the static property; we copy instead."""
    return replace(quality, resolution=resolution)


# -- MediaFiles/MediaFileExtensions.cs ---------------------------------------------------------

_SD = [
    ".m4v", ".3gp", ".nsv", ".ty", ".strm", ".rm", ".rmvb", ".m3u", ".ifo", ".mov", ".qt", ".divx", ".xvid",
    ".bivx", ".nrg", ".pva", ".wmv", ".asf", ".asx", ".ogm", ".ogv", ".m2v", ".avi", ".bin", ".dat",
    ".dvr-ms", ".mpg", ".mpeg", ".mp4", ".avc", ".vp3", ".svq3", ".nuv", ".viv", ".dv", ".fli", ".flv", ".wpl",
]  # fmt: skip
MEDIA_FILE_EXTENSIONS: dict[str, Quality] = {
    ".webm": _Q.Unknown,
    **{ext: _Q.SDTV for ext in _SD},
    # DVD
    ".img": _Q.DVD,
    ".iso": _Q.DVD,
    ".vob": _Q.DVD,
    # HD
    ".mkv": _Q.WEBDL720p,
    ".mk3d": _Q.WEBDL720p,
    ".ts": _Q.SDTV,
    ".wtv": _Q.SDTV,
    # Bluray
    ".m2ts": _Q.Bluray720p,
}
DISK_EXTENSIONS = {".img", ".iso", ".vob"}
STREAMING_EXTENSIONS = {".m3u", ".strm"}


def get_quality_for_extension(extension: str) -> Quality:
    return MEDIA_FILE_EXTENSIONS.get(extension.lower(), Quality.Unknown)


# -- MediaFiles/FileExtensions.cs ---------------------------------------------------------------

_FILE_EXTENSION_REGEX = net_regex(r"\.[a-z0-9]{2,4}$", IGNORE_CASE)
_USENET_EXTENSIONS = {".par2", ".nzb"}


def remove_file_extension(title: str) -> str:
    def _strip(m):  # noqa: ANN001, ANN202
        extension = m.group(0).lower()
        if extension in MEDIA_FILE_EXTENSIONS or extension in _USENET_EXTENSIONS:
            return ""
        return m.group(0)

    return _FILE_EXTENSION_REGEX.sub(_strip, title)
