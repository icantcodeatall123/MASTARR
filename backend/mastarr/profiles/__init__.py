"""Quality definitions and quality profiles: seeding, defaults and profile helpers.

Ported from Radarr/Sonarr:
  Qualities/QualityDefinitionService.cs (InsertMissingDefinitions, ResetQualityDefinitions)
  Profiles/Qualities/QualityProfileService.cs (Handle(ApplicationStartedEvent), GetDefaultProfile)
  Profiles/Qualities/{QualityProfile,QualityProfileQualityItem,QualityIndex}.cs
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from itertools import groupby
from types import ModuleType
from typing import Any, Literal

from sqlalchemy.orm import Session

from mastarr.models import CustomFormatRow, QualityDefinitionRow, QualityProfileRow, Setting
from mastarr.parser.movie import qualities as movie_q
from mastarr.parser.movie.languages import Language as MovieLanguage
from mastarr.parser.tv import qualities as tv_q

log = logging.getLogger(__name__)

MediaType = Literal["movie", "tv"]
MEDIA_TYPES: tuple[MediaType, ...] = ("movie", "tv")

QUALITY_MODULES: dict[str, ModuleType] = {"movie": movie_q, "tv": tv_q}


def size_limits(media_type: str) -> tuple[int, int]:
    """QualityDefinitionLimits (Radarr Max 2000, Sonarr Max 1000)."""
    mod = QUALITY_MODULES[media_type]
    return mod.QUALITY_DEFINITION_MIN, mod.QUALITY_DEFINITION_MAX


# -- default profiles (QualityProfileService.Handle(ApplicationStartedEvent)) ----------------------
# Each entry: (name, cutoff, allowed qualities). Copied verbatim, including duplicates in the lists.

_MQ = movie_q.Quality
DEFAULT_MOVIE_PROFILES = [
    ("Any", _MQ.Bluray480p, [
        _MQ.WORKPRINT, _MQ.CAM, _MQ.TELESYNC, _MQ.TELECINE, _MQ.DVDSCR, _MQ.REGIONAL, _MQ.SDTV, _MQ.DVD, _MQ.DVDR,
        _MQ.HDTV720p, _MQ.HDTV1080p, _MQ.HDTV2160p, _MQ.WEBDL480p, _MQ.WEBRip480p, _MQ.WEBDL720p, _MQ.WEBRip720p,
        _MQ.WEBDL1080p, _MQ.WEBRip1080p, _MQ.WEBDL2160p, _MQ.WEBRip2160p, _MQ.Bluray480p, _MQ.Bluray576p,
        _MQ.Bluray720p, _MQ.Bluray1080p, _MQ.Bluray2160p, _MQ.Remux1080p, _MQ.Remux2160p, _MQ.BRDISK,
    ]),
    ("SD", _MQ.Bluray480p, [
        _MQ.WORKPRINT, _MQ.CAM, _MQ.TELESYNC, _MQ.TELECINE, _MQ.DVDSCR, _MQ.REGIONAL, _MQ.SDTV, _MQ.DVD,
        _MQ.WEBDL480p, _MQ.WEBRip480p, _MQ.Bluray480p, _MQ.Bluray576p,
    ]),
    ("HD-720p", _MQ.Bluray720p, [_MQ.HDTV720p, _MQ.WEBDL720p, _MQ.WEBRip720p, _MQ.Bluray720p]),
    ("HD-1080p", _MQ.Bluray1080p, [_MQ.HDTV1080p, _MQ.WEBDL1080p, _MQ.WEBRip1080p, _MQ.Bluray1080p, _MQ.Remux1080p]),
    ("Ultra-HD", _MQ.Remux2160p, [_MQ.HDTV2160p, _MQ.WEBDL2160p, _MQ.WEBRip2160p, _MQ.Bluray2160p, _MQ.Remux2160p]),
    ("HD - 720p/1080p", _MQ.Bluray720p, [
        _MQ.HDTV720p, _MQ.HDTV1080p, _MQ.WEBDL720p, _MQ.WEBRip720p, _MQ.WEBDL1080p, _MQ.WEBRip1080p,
        _MQ.Bluray720p, _MQ.Bluray1080p, _MQ.Remux1080p,
    ]),
]  # fmt: skip

_TQ = tv_q.Quality
DEFAULT_TV_PROFILES = [
    ("Any", _TQ.SDTV, [
        _TQ.SDTV, _TQ.WEBRip480p, _TQ.WEBDL480p, _TQ.DVD, _TQ.Bluray480p, _TQ.Bluray576p, _TQ.HDTV720p,
        _TQ.HDTV1080p, _TQ.WEBRip720p, _TQ.WEBDL720p, _TQ.WEBRip1080p, _TQ.WEBDL1080p, _TQ.Bluray720p, _TQ.Bluray1080p,
    ]),
    ("SD", _TQ.SDTV, [_TQ.SDTV, _TQ.WEBRip480p, _TQ.WEBDL480p, _TQ.DVD, _TQ.Bluray480p, _TQ.Bluray576p]),
    ("HD-720p", _TQ.HDTV720p, [_TQ.HDTV720p, _TQ.WEBRip720p, _TQ.WEBDL720p, _TQ.Bluray720p]),
    ("HD-1080p", _TQ.HDTV1080p, [_TQ.HDTV1080p, _TQ.WEBRip1080p, _TQ.WEBDL1080p, _TQ.Bluray1080p]),
    ("Ultra-HD", _TQ.HDTV2160p, [_TQ.HDTV2160p, _TQ.WEBRip2160p, _TQ.WEBDL2160p, _TQ.Bluray2160p]),
    ("HD - 720p/1080p", _TQ.HDTV720p, [
        _TQ.HDTV720p, _TQ.HDTV1080p, _TQ.WEBRip720p, _TQ.WEBDL720p, _TQ.WEBRip1080p, _TQ.WEBDL1080p,
        _TQ.Bluray720p, _TQ.Bluray1080p,
    ]),
]  # fmt: skip

DEFAULT_PROFILES = {"movie": DEFAULT_MOVIE_PROFILES, "tv": DEFAULT_TV_PROFILES}


def build_default_profile(media_type: str, name: str, cutoff: Any, allowed: list[Any], format_ids: list[int] | None = None) -> dict[str, Any]:
    """QualityProfileService.GetDefaultProfile: one item per weight, groups for shared weights (ids from 1000),
    and a score of 0 for every custom format."""
    definitions = QUALITY_MODULES[media_type].DEFAULT_QUALITY_DEFINITIONS
    allowed_ids = {q.id for q in allowed}
    items: list[dict[str, Any]] = []
    group_id = 1000
    profile_cutoff = 0 if cutoff is None else cutoff.id

    # GroupBy keeps first-appearance order (the definitions list is in weight order already).
    for _weight, group_iter in groupby(definitions, key=lambda d: d.weight):
        group = list(group_iter)
        if len(group) == 1:
            quality = group[0].quality
            items.append({"quality_id": quality.id, "allowed": quality.id in allowed_ids, "items": []})
            continue

        group_allowed = any(d.quality.id in allowed_ids for d in group)
        items.append({
            "id": group_id,
            "name": group[0].group_name,
            "allowed": group_allowed,
            "items": [{"quality_id": d.quality.id, "allowed": group_allowed, "items": []} for d in group],
        })  # fmt: skip
        if any(d.quality.id == profile_cutoff for d in group):
            profile_cutoff = group_id
        group_id += 1

    return {
        "media_type": media_type,
        "name": name,
        "cutoff": profile_cutoff,
        "items": items,
        "upgrade_allowed": False,
        "min_format_score": 0,
        "cutoff_format_score": 0,
        "min_upgrade_format_score": 1,
        "format_items": [{"format_id": i, "score": 0} for i in format_ids or []],
        "language": MovieLanguage.Original.id if media_type == "movie" else None,
    }


# -- titles without a profile (Mastarr's addition) --------------------------------------------------------------------


def no_profile(media_type: str) -> QualityProfileRow:
    """What a title without a quality profile (managed by hand) is judged by when you search for it or import a file
    yourself: every quality allowed, upgrades on, no custom format scores. Never stored; automatic searches and RSS
    skip such titles (MonitoredMovieSpecification / MonitoredEpisodeSpecification)."""
    allowed = [d.quality for d in QUALITY_MODULES[media_type].DEFAULT_QUALITY_DEFINITIONS if d.quality.id != 0]
    values = build_default_profile(media_type, "None", allowed[-1], allowed, [])
    values["upgrade_allowed"] = True
    return QualityProfileRow(id=0, **values)


# -- copying between movies and series (Mastarr's addition) ----------------------------------------------------------

# Radarr's names where Sonarr's differ; every other quality has the same name in both.
_RADARR_TO_SONARR = {"Remux-1080p": "Bluray-1080p Remux", "Remux-2160p": "Bluray-2160p Remux"}


def _same_quality(name: str) -> str:
    return _RADARR_TO_SONARR.get(name, name)


def copy_profile_values(media_type: str, items: list[dict[str, Any]], cutoff: int, upgrade_allowed: bool, target: str, name: str, format_ids: list[int]) -> dict[str, Any]:
    """A profile for the other media type with the same qualities (by name: Radarr's Remux-1080p is Sonarr's Bluray-1080p
    Remux), the same cutoff and the same upgrade setting, in the target's default order and groups. Custom format scores,
    the language and the size limit aren't copied: each media type has its own formats, Sonarr has no profile language,
    and the size limit is per file for movies but per episode for series. Raises ValueError when nothing matches."""
    names = {d.quality.id: d.quality.name for d in QUALITY_MODULES[media_type].DEFAULT_QUALITY_DEFINITIONS}

    def qualities(item: dict[str, Any]) -> list[str]:
        if item.get("quality_id") is not None:
            return [_same_quality(names.get(item["quality_id"], ""))]
        return [_same_quality(names.get(c["quality_id"], "")) for c in item.get("items") or [] if c.get("quality_id") is not None]

    allowed = {q for item in items if item.get("allowed") for q in qualities(item)}
    cutoff_item = next((i for i in items if (i.get("quality_id") is not None and i["quality_id"] == cutoff) or (i.get("quality_id") is None and i.get("id") == cutoff)), None)
    cutoff_names = set(qualities(cutoff_item)) if cutoff_item is not None else set()
    definitions = QUALITY_MODULES[target].DEFAULT_QUALITY_DEFINITIONS
    target_allowed = [d.quality for d in definitions if _same_quality(d.quality.name) in allowed]
    if not target_allowed:
        raise ValueError(f"None of its qualities exist for {'series' if target == 'tv' else 'movies'}")
    target_cutoff = next((d.quality for d in definitions if _same_quality(d.quality.name) in cutoff_names and d.quality in target_allowed), target_allowed[-1])
    values = build_default_profile(target, name, target_cutoff, target_allowed, format_ids)
    values["upgrade_allowed"] = upgrade_allowed
    return values


# -- seeding (runs on every startup, like the ApplicationStartedEvent handlers) ---------------------


def seed_quality_definitions(db: Session) -> None:
    """QualityDefinitionService.InsertMissingDefinitions for both media types."""
    for media_type, mod in QUALITY_MODULES.items():
        existing = {r.quality_id: r for r in db.query(QualityDefinitionRow).filter_by(media_type=media_type)}
        for definition in sorted(mod.DEFAULT_QUALITY_DEFINITIONS, key=lambda d: d.weight):
            row = existing.pop(definition.quality.id, None)
            if row is None:
                db.add(
                    QualityDefinitionRow(
                        media_type=media_type,
                        quality_id=definition.quality.id,
                        title=definition.title,
                        group_name=definition.group_name,
                        weight=definition.weight,
                        min_size=definition.min_size,
                        max_size=definition.max_size,
                        preferred_size=definition.preferred_size,
                    )
                )
            else:
                # Weight/group aren't user-editable; keep them in step with the defaults.
                row.weight = definition.weight
                row.group_name = definition.group_name
        for stale in existing.values():
            db.delete(stale)
    db.flush()


# Which media types have had their default profiles (a settings row, not a section): Mastarr creates them once, at the
# first start, so deleting every profile never brings them back. Radarr only checks for existing profiles.
DEFAULTS_MARKER = "profile_defaults"


def seed_default_profiles(db: Session) -> None:
    marker = db.get(Setting, DEFAULTS_MARKER)
    done = dict(marker.value) if marker is not None else {}
    for media_type, defaults in DEFAULT_PROFILES.items():
        if done.get(media_type):
            continue
        done[media_type] = True
        if db.query(QualityProfileRow).filter_by(media_type=media_type).first() is not None:
            continue  # profiles from before the marker: the user's
        log.info("Setting up default %s quality profiles", media_type)
        format_ids = [i for (i,) in db.query(CustomFormatRow.id).filter_by(media_type=media_type).order_by(CustomFormatRow.id)]
        for name, cutoff, allowed in defaults:
            db.add(QualityProfileRow(**build_default_profile(media_type, name, cutoff, allowed, format_ids)))
    if marker is None:
        db.add(Setting(key=DEFAULTS_MARKER, value=done))
    elif marker.value != done:
        marker.value = done
    db.flush()


def reset_quality_definitions(db: Session, media_type: str, reset_titles: bool = False) -> None:
    """ResetQualityDefinitionsCommand."""
    defaults = {d.quality.id: d for d in QUALITY_MODULES[media_type].DEFAULT_QUALITY_DEFINITIONS}
    for row in db.query(QualityDefinitionRow).filter_by(media_type=media_type):
        definition = defaults.get(row.quality_id)
        if definition is None:
            continue
        row.min_size = definition.min_size
        row.max_size = definition.max_size
        row.preferred_size = definition.preferred_size
        if reset_titles:
            row.title = definition.title
    db.flush()


# -- QualityProfile helpers (used by the decision engine in phase 7) ------------------------------


@dataclass(frozen=True)
class QualityIndex:
    """Profiles/Qualities/QualityIndex.cs"""

    index: int = 0
    group_index: int = 0

    def compare_to(self, right: QualityIndex | None, respect_group_order: bool = True) -> int:
        if right is None:
            return 1
        index_compare = (self.index > right.index) - (self.index < right.index)
        if respect_group_order and index_compare == 0:
            return (self.group_index > right.group_index) - (self.group_index < right.group_index)
        return index_compare


def get_index(items: list[dict[str, Any]], quality_or_group_id: int, respect_group_order: bool = False) -> QualityIndex:
    """QualityProfile.GetIndex(int id, bool respectGroupOrder)."""
    for i, item in enumerate(items):
        # Quality matches by ID
        if item.get("quality_id") is not None and item["quality_id"] == quality_or_group_id:
            return QualityIndex(i)
        # Group matches by ID
        if (item.get("id") or 0) > 0 and item["id"] == quality_or_group_id:
            return QualityIndex(i)
        for g, group_item in enumerate(item.get("items") or []):
            if group_item["quality_id"] == quality_or_group_id:
                return QualityIndex(i, g) if respect_group_order else QualityIndex(i)
    return QualityIndex()


def compare_qualities(items: list[dict[str, Any]], left_id: int, right_id: int, respect_group_order: bool = False) -> int:
    """QualityModelComparer.Compare(Quality, Quality, respectGroupOrder)."""
    left = get_index(items, left_id, respect_group_order)
    right = get_index(items, right_id, respect_group_order)
    return left.compare_to(right, respect_group_order)


def compare_quality_models(items: list[dict[str, Any]], left: Any, right: Any, respect_group_order: bool = False) -> int:
    """QualityModelComparer.Compare(QualityModel, QualityModel, respectGroupOrder): quality, then revision."""
    result = compare_qualities(items, left.quality.id, right.quality.id, respect_group_order)
    if result == 0:
        result = left.revision.compare_to(right.revision)
    return result


def item_quality_ids(item: dict[str, Any]) -> list[int]:
    """QualityProfileQualityItem.GetQualities()"""
    if item.get("quality_id") is None:
        return [child["quality_id"] for child in item.get("items") or []]
    return [item["quality_id"]]


def first_allowed_quality(items: list[dict[str, Any]]) -> int:
    first = next(i for i in items if i["allowed"])
    return first["quality_id"] if first.get("quality_id") is not None else first["items"][0]["quality_id"]


def last_allowed_quality(items: list[dict[str, Any]]) -> int:
    last = next(i for i in reversed(items) if i["allowed"])
    return last["quality_id"] if last.get("quality_id") is not None else last["items"][-1]["quality_id"]
