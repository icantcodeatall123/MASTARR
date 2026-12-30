"""The quality profile the decision engine works with.

Radarr/Sonarr Profiles/Qualities/{QualityProfile,QualityProfileQualityItem}.cs and Qualities/QualityModelComparer.cs,
on top of the item trees stored in quality_profiles (see mastarr.profiles for GetIndex and QualityIndex).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from mastarr import profiles
from mastarr.customformats.calculation import CustomFormat
from mastarr.models import QualityProfileRow
from mastarr.profiles import QUALITY_MODULES, QualityIndex


@dataclass
class ProfileItem:
    """QualityProfileQualityItem: a quality, or a named group of qualities."""

    allowed: bool
    quality: Any = None
    id: int = 0
    name: str | None = None
    items: list[ProfileItem] = field(default_factory=list)

    def __str__(self) -> str:
        # QualityProfileQualityItem.ToString: the group name, else the quality
        return self.name if self.quality is None and self.name else str(self.quality)

    def get_qualities(self) -> list[Any]:
        return [i.quality for i in self.items] if self.quality is None else [self.quality]


@dataclass
class FormatItem:
    format: CustomFormat
    score: int


@dataclass
class QualityProfile:
    id: int = 0
    name: str = ""
    cutoff: int = 0
    items: list[ProfileItem] = field(default_factory=list)
    min_format_score: int = 0
    cutoff_format_score: int = 0
    min_upgrade_format_score: int = 0  # the model's default; new profiles are created with 1
    format_items: list[FormatItem] = field(default_factory=list)
    language: Any = None
    upgrade_allowed: bool = False
    max_file_size: float | None = None  # Mastarr: GiB, per episode for series; None = no limit

    def first_allowed_quality(self) -> Any:
        first = next(i for i in self.items if i.allowed)
        return first.quality if first.quality is not None else first.items[0].quality

    def last_allowed_quality(self) -> Any:
        last = next(i for i in reversed(self.items) if i.allowed)
        return last.quality if last.quality is not None else last.items[-1].quality

    def get_index(self, quality_or_id: Any, respect_group_order: bool = False) -> QualityIndex:
        target = quality_or_id if isinstance(quality_or_id, int) else quality_or_id.id
        for i, item in enumerate(self.items):
            # Quality matches by ID
            if item.quality is not None and item.quality.id == target:
                return QualityIndex(i)
            # Group matches by ID
            if item.id > 0 and item.id == target:
                return QualityIndex(i)
            for g, group_item in enumerate(item.items):
                if group_item.quality.id == target:
                    return QualityIndex(i, g) if respect_group_order else QualityIndex(i)
        return QualityIndex()

    def item_at(self, index: QualityIndex) -> ProfileItem:
        """Items[index.Index] (an unknown quality gets QualityIndex() = 0, like Radarr)."""
        return self.items[index.index]

    def cutoff_resolution(self) -> int:
        """Mastarr: the cutoff's resolution (a group's highest), for how far a file is from it; 0 when unknown."""
        if not self.items:
            return 0
        item = self.item_at(self.get_index(self.cutoff))
        return max((getattr(q, "resolution", 0) or 0 for q in item.get_qualities()), default=0)

    def reaches_cutoff(self, quality_id: int) -> bool:
        """Mastarr: whether a quality is at or past the cutoff in the profile's order (whether or not upgrades are
        allowed, which is what Radarr's cutoff check also asks)."""
        return bool(self.items) and self.get_index(quality_id).compare_to(self.get_index(self.cutoff)) >= 0

    def calculate_custom_format_score(self, formats: list[CustomFormat]) -> int:
        return sum(item.score for item in self.format_items if item.format in formats)


def cutoff_tier(met: bool, resolution: int | None, cutoff_resolution: int) -> str:
    """Mastarr: how a file stands against its profile's cutoff, for the color of its quality: "met"; "source" (the
    cutoff's resolution or more but a lesser source, a WEB-DL where a Remux is wanted); "resolution" (fewer pixels)."""
    if met:
        return "met"
    return "source" if resolution and cutoff_resolution and resolution >= cutoff_resolution else "resolution"


class QualityModelComparer:
    """Qualities/QualityModelComparer.cs."""

    def __init__(self, profile: QualityProfile) -> None:
        if profile is None or not profile.items:
            raise ValueError("profile must have items")
        self.profile = profile

    def compare_ids(self, left: int, right: int, respect_group_order: bool = False) -> int:
        return self.profile.get_index(left).compare_to(self.profile.get_index(right), respect_group_order)

    def compare_qualities(self, left: Any, right: Any, respect_group_order: bool = False) -> int:
        left_index = self.profile.get_index(left, respect_group_order)
        right_index = self.profile.get_index(right, respect_group_order)
        return left_index.compare_to(right_index, respect_group_order)

    def compare(self, left: Any, right: Any, respect_group_order: bool = False) -> int:
        """QualityModel vs QualityModel: quality, then revision."""
        result = self.compare_qualities(left.quality, right.quality, respect_group_order)
        if result == 0:
            result = left.revision.compare_to(right.revision)
        return result


def from_row(row: QualityProfileRow, formats: list[CustomFormat]) -> QualityProfile:
    """The domain profile from its stored row (format scores resolved to the formats they point to)."""
    module = QUALITY_MODULES[row.media_type]
    by_id = {f.id: f for f in formats}

    def item(data: dict[str, Any]) -> ProfileItem:
        if data.get("quality_id") is not None:
            return ProfileItem(allowed=data["allowed"], quality=module.Quality.find_by_id(data["quality_id"]))
        return ProfileItem(allowed=data["allowed"], id=data.get("id") or 0, name=data.get("name"), items=[item(c) for c in data.get("items") or []])

    language = None
    if row.media_type == "movie" and row.language is not None:
        from mastarr.parser.movie.languages import Language

        language = Language.find_by_id(row.language)
    return QualityProfile(
        id=row.id,
        name=row.name,
        cutoff=row.cutoff,
        items=[item(i) for i in row.items],
        min_format_score=row.min_format_score,
        cutoff_format_score=row.cutoff_format_score,
        min_upgrade_format_score=row.min_upgrade_format_score,
        format_items=[FormatItem(by_id[i["format_id"]], i["score"]) for i in row.format_items if i["format_id"] in by_id],
        language=language,
        upgrade_allowed=row.upgrade_allowed,
        max_file_size=row.max_file_size,
    )


__all__ = ["FormatItem", "ProfileItem", "QualityModelComparer", "QualityProfile", "from_row", "profiles"]
