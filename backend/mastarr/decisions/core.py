"""Decision engine core types.

Ported from Radarr src/NzbDrone.Core/DecisionEngine/{DownloadDecision,DownloadRejection,DownloadSpecDecision,
Rejection,RejectionType,ReleaseDecisionInformation,SpecificationPriority,UpgradeableRejectReason}.cs,
Configuration/ProperDownloadTypes.cs and NzbDrone.Common NumberExtensions.SizeSuffix.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum, IntEnum
from typing import Any, Generic, TypeVar


class RejectionType(IntEnum):
    Permanent = 0
    Temporary = 1


class SpecificationPriority(IntEnum):
    Default = 0
    Parsing = 0
    Database = 0
    Disk = 1


class UpgradeableRejectReason(Enum):
    None_ = "None"
    BetterQuality = "BetterQuality"
    BetterRevision = "BetterRevision"
    QualityCutoff = "QualityCutoff"
    CustomFormatScore = "CustomFormatScore"
    CustomFormatCutoff = "CustomFormatCutoff"
    MinCustomFormatScore = "MinCustomFormatScore"
    UpgradesNotAllowed = "UpgradesNotAllowed"


class ProperDownloadTypes(Enum):
    PreferAndUpgrade = "preferAndUpgrade"
    DoNotUpgrade = "doNotUpgrade"
    DoNotPrefer = "doNotPrefer"


R = TypeVar("R")


@dataclass
class Rejection(Generic[R]):
    reason: R
    message: str
    type: RejectionType = RejectionType.Permanent

    def __str__(self) -> str:
        return f"[{self.type.name}] {self.message}"

    def to_dict(self) -> dict[str, Any]:
        return {"reason": getattr(self.reason, "name", str(self.reason)), "message": self.message, "type": self.type.name.lower()}


@dataclass
class DownloadSpecDecision(Generic[R]):
    accepted: bool
    reason: R | None = None
    message: str | None = None

    @staticmethod
    def accept() -> DownloadSpecDecision[Any]:
        return _ACCEPT

    @staticmethod
    def reject(reason: Any, message: str, *args: Any) -> DownloadSpecDecision[Any]:
        return DownloadSpecDecision(False, reason, net_format(message, *args) if args else message)


_ACCEPT: DownloadSpecDecision[Any] = DownloadSpecDecision(True)


S = TypeVar("S")


@dataclass
class DownloadDecision(Generic[S]):
    subject: S
    rejections: list[Rejection[Any]] = field(default_factory=list)

    @property
    def approved(self) -> bool:
        return not self.rejections

    @property
    def temporarily_rejected(self) -> bool:
        return bool(self.rejections) and all(r.type == RejectionType.Temporary for r in self.rejections)

    @property
    def rejected(self) -> bool:
        return bool(self.rejections) and any(r.type == RejectionType.Permanent for r in self.rejections)

    def __str__(self) -> str:
        return f"[OK] {self.subject}" if self.approved else f"[Rejected {len(self.rejections)}]{self.subject}"


@dataclass
class SearchCriteria:
    """SearchCriteriaBase: what Mastarr was searching for (None for RSS)."""

    movie: Any = None
    user_invoked_search: bool = False
    interactive_search: bool = False
    # Mastarr: a Cutoff Unmet search (or the scheduled search for upgrades) only grabs a better quality than the file
    quality_upgrades_only: bool = False


@dataclass
class TvSearchCriteria(SearchCriteria):
    """Sonarr's SingleEpisode/Season/DailyEpisode/SpecialEpisodeSearchCriteria in one shape (`kind` says which)."""

    series: Any = None
    episodes: list[Any] = field(default_factory=list)
    kind: str = "episode"  # episode | season | daily | special
    season_number: int = 0
    episode_number: int = 0
    air_date: str | None = None
    monitored_episodes_only: bool = False


@dataclass
class ReleaseDecisionInformation:
    pushed_release: bool = False
    search_criteria: SearchCriteria | None = None


@dataclass
class DecisionConfig:
    """The IConfigService values specifications read, with Radarr's defaults.

    Settings > Indexers > Options (maximum size, availability delay, prefer indexer flags, hardcoded subs),
    Settings > Media Management (propers and repacks) and Settings > Download Client (completed download handling).
    Minimum age and retention are Usenet only.
    """

    download_propers_and_repacks: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade
    enable_completed_download_handling: bool = True
    minimum_age: int = 0  # minutes (Usenet)
    retention: int = 0  # days (Usenet)
    availability_delay: int = 0  # days
    allow_hardcoded_subs: bool = False
    whitelisted_hardcoded_subs: str = ""
    reject_upscaled: bool = True  # Mastarr (after Mediarium): UnwantedVersionSpecification
    reject_3d: bool = True
    prefer_indexer_flags: bool = False
    auto_unmonitor_previously_downloaded_episodes: bool = False  # Sonarr's DeletedEpisodeFileSpecification
    episode_search_delay: int = 0  # hours (Mastarr's AiredDelaySpecification)
    season_pack_upgrade: str = "all"  # Sonarr's SeasonPackUpgradeType: all, threshold, any
    season_pack_upgrade_threshold: float = 100.0


@dataclass(frozen=True)
class DelayProfile:
    """Profiles/Delay/DelayProfile.cs. Delay profiles are deferred (spec), so every title uses this default."""

    enable_usenet: bool = True
    enable_torrent: bool = True
    preferred_protocol: str = "torrent"
    usenet_delay: int = 0
    torrent_delay: int = 0


DEFAULT_DELAY_PROFILE = DelayProfile()

# -- .NET formatting helpers ----------------------------------------------------------------------------

_SIZE_SUFFIXES = ["B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB"]


def size_suffix(size: int) -> str:
    """NumberExtensions.SizeSuffix: one decimal, binary units ("1.5 GB")."""
    if size == 0:
        return "0 B"
    if size < 0:
        return "-" + size_suffix(abs(size))
    mag = int(math.log(size, 1024))
    adjusted = Decimal(size) / (Decimal(1024) ** mag)
    return f"{adjusted.quantize(Decimal('0.1'), rounding=ROUND_HALF_EVEN)} {_SIZE_SUFFIXES[mag]}"


def megabytes(value: float) -> int:
    return int(value * 1024 * 1024)


def net_format(template: str, *args: Any) -> str:
    """string.Format with {0}, {1}... placeholders."""
    return template.format(*(str(a) for a in args))


def concat(items: list[Any]) -> str:
    """ConcatToString."""
    return ", ".join(str(i) for i in items)
