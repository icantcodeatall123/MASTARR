"""TV qualities.

Ported from Sonarr: src/NzbDrone.Core/Qualities/{Quality,QualitySource,Revision,QualityModel,
QualityDetectionSource,QualityDefinition,QualityDefinitionLimits,QualityFinder}.cs and
MediaFiles/{MediaFileExtensions,FileExtensions}.cs. Sonarr has no Modifier; remux is its own source.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, ClassVar

from mastarr.parser.common import IGNORE_CASE, net_regex

log = logging.getLogger(__name__)


class QualitySource(IntEnum):
    Unknown = 0
    Television = 1
    TelevisionRaw = 2
    Web = 3
    WebRip = 4
    DVD = 5
    Bluray = 6
    BlurayRaw = 7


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

    Unknown: ClassVar[Quality]
    SDTV: ClassVar[Quality]
    DVD: ClassVar[Quality]
    WEBDL1080p: ClassVar[Quality]
    HDTV720p: ClassVar[Quality]
    WEBDL720p: ClassVar[Quality]
    Bluray720p: ClassVar[Quality]
    Bluray1080p: ClassVar[Quality]
    WEBDL480p: ClassVar[Quality]
    HDTV1080p: ClassVar[Quality]
    RAWHD: ClassVar[Quality]
    WEBRip480p: ClassVar[Quality]
    Bluray480p: ClassVar[Quality]
    Bluray576p: ClassVar[Quality]
    WEBRip720p: ClassVar[Quality]
    WEBRip1080p: ClassVar[Quality]
    HDTV2160p: ClassVar[Quality]
    WEBRip2160p: ClassVar[Quality]
    WEBDL2160p: ClassVar[Quality]
    Bluray2160p: ClassVar[Quality]
    Bluray1080pRemux: ClassVar[Quality]
    Bluray2160pRemux: ClassVar[Quality]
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


_S = QualitySource
_QUALITIES = [
    ("Unknown", 0, "Unknown", _S.Unknown, 0),
    ("SDTV", 1, "SDTV", _S.Television, 480),
    ("DVD", 2, "DVD", _S.DVD, 480),
    ("WEBDL1080p", 3, "WEBDL-1080p", _S.Web, 1080),
    ("HDTV720p", 4, "HDTV-720p", _S.Television, 720),
    ("WEBDL720p", 5, "WEBDL-720p", _S.Web, 720),
    ("Bluray720p", 6, "Bluray-720p", _S.Bluray, 720),
    ("Bluray1080p", 7, "Bluray-1080p", _S.Bluray, 1080),
    ("WEBDL480p", 8, "WEBDL-480p", _S.Web, 480),
    ("HDTV1080p", 9, "HDTV-1080p", _S.Television, 1080),
    ("RAWHD", 10, "Raw-HD", _S.TelevisionRaw, 1080),
    # 11: HDTV-480p is commented out in Sonarr
    ("WEBRip480p", 12, "WEBRip-480p", _S.WebRip, 480),
    ("Bluray480p", 13, "Bluray-480p", _S.Bluray, 480),
    ("Bluray576p", 22, "Bluray-576p", _S.Bluray, 576),
    ("WEBRip720p", 14, "WEBRip-720p", _S.WebRip, 720),
    ("WEBRip1080p", 15, "WEBRip-1080p", _S.WebRip, 1080),
    ("HDTV2160p", 16, "HDTV-2160p", _S.Television, 2160),
    ("WEBRip2160p", 17, "WEBRip-2160p", _S.WebRip, 2160),
    ("WEBDL2160p", 18, "WEBDL-2160p", _S.Web, 2160),
    ("Bluray2160p", 19, "Bluray-2160p", _S.Bluray, 2160),
    ("Bluray1080pRemux", 20, "Bluray-1080p Remux", _S.BlurayRaw, 1080),
    ("Bluray2160pRemux", 21, "Bluray-2160p Remux", _S.BlurayRaw, 2160),
]
for _attr, _id, _name, _src, _res in _QUALITIES:
    setattr(Quality, _attr, Quality(_id, _name, _src, _res))

Quality.All = [
    getattr(Quality, a)
    for a in (
        "Unknown SDTV DVD WEBRip480p WEBDL480p Bluray480p Bluray576p HDTV720p WEBRip720p WEBDL720p Bluray720p "
        "Bluray1080p HDTV1080p WEBRip1080p WEBDL1080p RAWHD HDTV2160p WEBRip2160p WEBDL2160p Bluray2160p "
        "Bluray1080pRemux Bluray2160pRemux"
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
    revision_detection_source: QualityDetectionSource = QualityDetectionSource.Unknown

    def __eq__(self, other: object) -> bool:
        return isinstance(other, QualityModel) and other.quality.id == self.quality.id and other.revision == self.revision

    def __hash__(self) -> int:
        return hash((self.quality.id, hash(self.revision)))

    def __str__(self) -> str:
        return f"{self.quality} {self.revision}"

    def compare_to(self, other: QualityModel) -> int:
        """Sonarr's QualityModel.CompareTo: by default definition weight, then real, then version."""
        weight = _WEIGHTS[self.quality.id]
        other_weight = _WEIGHTS[other.quality.id]
        if weight != other_weight:
            return 1 if weight > other_weight else -1
        return self.revision.compare_to(other.revision)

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
                        "resolution": self.quality.resolution, "modifier": "none"},
            "revision": {"version": self.revision.version, "real": self.revision.real, "is_repack": self.revision.is_repack},
        }  # fmt: skip


QUALITY_DEFINITION_MIN = 0  # QualityDefinitionLimits.Min
QUALITY_DEFINITION_MAX = 1000  # QualityDefinitionLimits.Max (Sonarr)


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
    QualityDefinition(_Q.Unknown, 1, 1, 199.9, 95),
    QualityDefinition(_Q.SDTV, 2, 2, 100, 95),
    QualityDefinition(_Q.WEBRip480p, 3, 2, 100, 95, "WEB 480p"),
    QualityDefinition(_Q.WEBDL480p, 3, 2, 100, 95, "WEB 480p"),
    QualityDefinition(_Q.DVD, 4, 2, 100, 95),
    QualityDefinition(_Q.Bluray480p, 5, 2, 100, 95),
    QualityDefinition(_Q.Bluray576p, 6, 2, 100, 95),
    QualityDefinition(_Q.HDTV720p, 7, 3, 125, 95),
    QualityDefinition(_Q.HDTV1080p, 8, 4, 125, 95),
    QualityDefinition(_Q.RAWHD, 9, 4, None, 95),
    QualityDefinition(_Q.WEBRip720p, 10, 3, 130, 95, "WEB 720p"),
    QualityDefinition(_Q.WEBDL720p, 10, 3, 130, 95, "WEB 720p"),
    QualityDefinition(_Q.Bluray720p, 11, 4, 130, 95),
    QualityDefinition(_Q.WEBRip1080p, 12, 4, 130, 95, "WEB 1080p"),
    QualityDefinition(_Q.WEBDL1080p, 12, 4, 130, 95, "WEB 1080p"),
    QualityDefinition(_Q.Bluray1080p, 13, 4, 155, 95),
    QualityDefinition(_Q.Bluray1080pRemux, 14, 35, None, 95),
    QualityDefinition(_Q.HDTV2160p, 15, 35, 199.9, 95),
    QualityDefinition(_Q.WEBRip2160p, 16, 35, None, 95, "WEB 2160p"),
    QualityDefinition(_Q.WEBDL2160p, 16, 35, None, 95, "WEB 2160p"),
    QualityDefinition(_Q.Bluray2160p, 17, 35, None, 95),
    QualityDefinition(_Q.Bluray2160pRemux, 18, 35, None, 95),
]
_WEIGHTS = {d.quality.id: d.weight for d in DEFAULT_QUALITY_DEFINITIONS}


def find_by_source_and_resolution(source: QualitySource, resolution: int) -> Quality:
    """QualityFinder.FindBySourceAndResolution (Sonarr)."""
    matching = [q for q in Quality.All if q.source == source and q.resolution == resolution]
    if len(matching) > 1:
        raise ValueError("Sequence contains more than one matching element")  # SingleOrDefault
    if matching:
        return matching[0]

    # Handle 576p releases that have a Television or Web source, so they don't get rolled up to Bluray 576p
    if resolution < 720:
        if source == QualitySource.Television:
            return Quality.SDTV
        if source == QualitySource.Web:
            return Quality.WEBDL480p
        if source == QualitySource.WebRip:
            return Quality.WEBRip480p

    matching_resolution = sorted((q for q in Quality.All if q.resolution == resolution), key=lambda q: q.source)
    nearest = Quality.Unknown
    for quality in matching_resolution:
        if quality.source >= source:
            nearest = quality
            break
    log.warning("Unable to find exact quality for %s and %s. Using %s as fallback", source.name, resolution, nearest)
    return nearest


# -- MediaFiles/MediaFileExtensions.cs (Sonarr) --------------------------------------------------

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
    ".mkv": _Q.HDTV720p,
    ".ts": _Q.HDTV720p,
    ".wtv": _Q.HDTV720p,
    # Bluray
    ".m2ts": _Q.Bluray720p,
}
DISK_EXTENSIONS = {".img", ".iso", ".vob"}
STREAMING_EXTENSIONS = {".m3u", ".strm"}


def get_quality_for_extension(extension: str) -> Quality:
    return MEDIA_FILE_EXTENSIONS.get(extension.lower(), Quality.Unknown)


_FILE_EXTENSION_REGEX = net_regex(r"\.[a-z0-9]{2,4}$", IGNORE_CASE)
_USENET_EXTENSIONS = {".par2", ".nzb"}


def remove_file_extension(title: str) -> str:
    def _strip(m):  # noqa: ANN001, ANN202
        extension = m.group(0).lower()
        if extension in MEDIA_FILE_EXTENSIONS or extension in _USENET_EXTENSIONS:
            return ""
        return m.group(0)

    return _FILE_EXTENSION_REGEX.sub(_strip, title)
