"""Builders for the Sonarr decision engine tests (Sonarr NzbDrone.Core.Test helpers).

`default_qualities` is Sonarr's Qualities/QualityFixture.GetDefaultQualities; the rest stand in for Builder<T>.CreateNew().
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from mastarr.decisions.core import DecisionConfig, ProperDownloadTypes
from mastarr.decisions.profile import ProfileItem, QualityProfile
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import Episode, RemoteEpisode, Series
from mastarr.parser.tv.parser import ParsedEpisodeInfo
from mastarr.parser.tv.qualities import Quality, QualityModel, Revision

from .helpers import release

TQ = Quality

DEFAULT_QUALITY_ORDER = [
    TQ.Unknown, TQ.SDTV, TQ.WEBDL480p, TQ.DVD, TQ.HDTV720p, TQ.HDTV1080p, TQ.HDTV2160p, TQ.RAWHD, TQ.WEBDL720p,
    TQ.WEBDL1080p, TQ.WEBDL2160p, TQ.Bluray720p, TQ.Bluray1080p, TQ.Bluray2160p,
]  # fmt: skip


def default_qualities(*allowed: Quality) -> list[ProfileItem]:
    allowed_list = list(allowed) or list(DEFAULT_QUALITY_ORDER)
    ordered = [q for q in DEFAULT_QUALITY_ORDER if q not in allowed_list] + allowed_list
    return [ProfileItem(allowed=q in allowed_list, quality=q) for q in ordered]


def tqm(quality: Quality, version: int = 1, real: int = 0, is_repack: bool = False) -> QualityModel:
    return QualityModel(quality, Revision(version=version, real=real, is_repack=is_repack))


def tv_context(propers: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade, **kwargs: Any) -> SeriesDecisionContext:
    return SeriesDecisionContext(config=DecisionConfig(download_propers_and_repacks=propers), **kwargs)


def series(**kwargs: Any) -> Series:
    kwargs.setdefault("id", 1)
    kwargs.setdefault("title", "Series Title")
    kwargs.setdefault("quality_profile", QualityProfile(items=default_qualities()))
    return Series(**kwargs)


def episodes(count: int, start_id: int = 1, **kwargs: Any) -> list[Episode]:
    """Builder<Episode>.CreateListOfSize(n): ids and episode numbers 1..n, air dates a day apart from today."""
    today = datetime.now(UTC).date()
    out = []
    for i in range(count):
        values: dict[str, Any] = {"id": start_id + i, "episode_number": start_id + i, "season_number": 1, "air_date": today + timedelta(days=i), **kwargs}
        out.append(Episode(**values))
    return out


def remote(show: Series, eps: list[Episode], quality: QualityModel | None = None, **parsed: Any) -> RemoteEpisode:
    info = ParsedEpisodeInfo(quality=quality or tqm(TQ.SDTV), **parsed)
    return RemoteEpisode(release=release(title="Series.Title.S01E01.720p.HDTV.x264-RlsGrp"), parsed=info, series=show, episodes=list(eps))


def days_from_today(days: int) -> date:
    return datetime.now(UTC).date() + timedelta(days=days)
