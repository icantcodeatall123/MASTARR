"""Builders shared by the decision engine tests (Radarr NzbDrone.Core.Test helpers).

`default_qualities` is Qualities/QualityFixture.GetDefaultQualities, `sample_format_items` is
CustomFormats/CustomFormatsTestHelpers.GetSampleFormatItems; the rest stand in for Builder<T>.CreateNew().
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from mastarr.customformats import specifications as cf
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.profile import FormatItem, ProfileItem, QualityProfile
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.movie.parser import ParsedMovieInfo
from mastarr.parser.movie.qualities import Quality, QualityModel, Revision

Q = Quality

DEFAULT_QUALITY_ORDER = [
    Q.Unknown, Q.CAM, Q.TELECINE, Q.DVDSCR, Q.REGIONAL, Q.SDTV, Q.DVD, Q.DVDR, Q.HDTV720p, Q.HDTV1080p, Q.HDTV2160p,
    Q.WEBDL480p, Q.WEBDL720p, Q.WEBDL1080p, Q.WEBDL2160p, Q.Bluray480p, Q.Bluray576p, Q.Bluray720p, Q.Bluray1080p,
    Q.Bluray2160p, Q.BRDISK, Q.RAWHD,
]  # fmt: skip


def default_qualities(*allowed: Quality) -> list[ProfileItem]:
    """GetDefaultQualities: the disallowed qualities first, then the allowed ones in the order given."""
    allowed_list = list(allowed) or list(DEFAULT_QUALITY_ORDER)
    ordered = [q for q in DEFAULT_QUALITY_ORDER if q not in allowed_list] + allowed_list
    return [ProfileItem(allowed=q in allowed_list, quality=q) for q in ordered]


class FormatHelper:
    """CustomFormatsTestHelpers (GivenCustomFormats / GetSampleFormatItems)."""

    def __init__(self, *formats: CustomFormat) -> None:
        self.formats = list(formats)

    def sample_format_items(self, *allowed: str) -> list[FormatItem]:
        allowed_items = [FormatItem(f, 2**i) for i, f in enumerate(f for f in self.formats if f.name in allowed)]
        disallowed = [FormatItem(f, -1 * 2 ** len(allowed_items)) for f in self.formats if f.name not in allowed]
        return disallowed + allowed_items


def resolution_format(format_id: int, name: str, resolution: cf.Resolution) -> CustomFormat:
    """new CustomFormat(name, new ResolutionSpecification { Value = (int)resolution }) { Id = id }."""
    return CustomFormat(format_id, name, [cf.ResolutionSpecification(value=int(resolution))])


def profile(**kwargs: Any) -> QualityProfile:
    kwargs.setdefault("items", default_qualities())
    return QualityProfile(**kwargs)


def qm(quality: Quality, version: int = 1, real: int = 0, is_repack: bool = False) -> QualityModel:
    return QualityModel(quality, Revision(version=version, real=real, is_repack=is_repack))


def release(**kwargs: Any) -> ReleaseInfo:
    kwargs.setdefault("title", "A.Movie.1998.720p.BluRay.x264-GRP")
    kwargs.setdefault("publish_date", datetime.now(UTC))
    return ReleaseInfo(**kwargs)


def parsed(quality: QualityModel | None = None, **kwargs: Any) -> ParsedMovieInfo:
    kwargs.setdefault("movie_titles", ["A Movie"])
    kwargs.setdefault("year", 1998)
    return ParsedMovieInfo(quality=quality or qm(Q.SDTV), **kwargs)
