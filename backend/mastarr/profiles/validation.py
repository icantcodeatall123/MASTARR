"""Quality profile validation.

Ported from Radarr src/Radarr.Api.V3/Profiles/Quality/{QualityProfileController,QualityItemsValidator,
QualityCutoffValidator}.cs (Sonarr's are the same). Like FluentValidation, every rule runs and all failures are
returned. Items use the stored shape: {"quality_id": int|None, "id": int|None, "name": str|None, "allowed": bool,
"items": [...]}.
"""

from __future__ import annotations

from typing import Any

from mastarr.profiles import QUALITY_MODULES

Failure = dict[str, str]


def _failure(field: str, message: str) -> Failure:
    return {"field": field, "message": message}


def _is_group(item: dict[str, Any]) -> bool:
    return item.get("quality_id") is None


def _has_name(item: dict[str, Any]) -> bool:
    return bool((item.get("name") or "").strip())


def _group_id(item: dict[str, Any]) -> int:
    return int(item.get("id") or 0)


def _qualities(item: dict[str, Any]) -> list[int | None]:
    if _group_id(item) > 0:
        return [child.get("quality_id") for child in item.get("items") or []]
    return [item.get("quality_id")]


def validate_items(media_type: str, items: list[dict[str, Any]]) -> list[str]:
    """QualityItemsValidator.ValidItems: the messages of every validator that fails."""
    if not items:
        return ["'Items' must not be empty."]
    errors: list[str] = []
    # AllowedValidator
    if not any(i.get("allowed") for i in items):
        errors.append("Must contain at least one allowed quality")
    # QualityNameValidator
    if any(_has_name(i) and not _is_group(i) for i in items):
        errors.append("Individual qualities should not be named")
    # GroupItemValidator
    if any(_has_name(i) and len(i.get("items") or []) <= 1 for i in items):
        errors.append("Groups must contain multiple qualities")
    # ItemGroupIdValidator
    if any(_is_group(i) and _group_id(i) == 0 for i in items):
        errors.append("Groups must have an ID")
    # UniqueIdValidator
    ids = [_group_id(i) for i in items if _group_id(i) > 0]
    if len(ids) != len(set(ids)):
        errors.append("Groups must have a unique ID")
    # UniqueQualityIdValidator
    seen: set[int | None] = set()
    duplicate = False
    for item in items:
        for quality_id in _qualities(item):
            duplicate = duplicate or quality_id in seen
            seen.add(quality_id)
    if duplicate:
        errors.append("Qualities can only be used once")
    # AllQualitiesValidator
    every = {q.id for q in QUALITY_MODULES[media_type].Quality.All}
    if not every <= {q for q in seen if q is not None}:
        errors.append("Must contain all qualities")
    # ItemGroupNameValidator
    if any(_is_group(i) and not _has_name(i) for i in items):
        errors.append("Groups must have a name")
    # Mastarr: a group holds qualities only (the UI can't nest groups; Radarr's models can't either).
    known = every | {None}
    for item in items:
        children = item.get("items") or []
        if _group_id(item) > 0 and any(c.get("quality_id") is None for c in children):
            errors.append("Groups can only contain qualities")
            break
        if any(q not in known for q in _qualities(item)):
            errors.append("Unknown quality")
            break
    return errors


def validate_cutoff(cutoff: int, items: list[dict[str, Any]]) -> list[str]:
    """ValidCutoffValidator: the cutoff is a top-level quality or group, and it is allowed."""
    matches = [i for i in items if (_is_group(i) and _group_id(i) == cutoff) or i.get("quality_id") == cutoff]
    return [] if len(matches) == 1 and matches[0].get("allowed") else ["Cutoff must be an allowed quality or group"]


def validate_profile(media_type: str, profile: dict[str, Any], format_ids: set[int]) -> list[Failure]:
    """QualityProfileController's SharedValidator."""
    failures: list[Failure] = []
    if not (profile.get("name") or "").strip():
        failures.append(_failure("name", "'Name' must not be empty."))
    if int(profile.get("min_upgrade_format_score") or 0) < 1:
        failures.append(_failure("min_upgrade_format_score", "'Min Upgrade Format Score' must be greater than or equal to '1'."))
    items = profile.get("items") or []
    failures.extend(_failure("cutoff", m) for m in validate_cutoff(int(profile.get("cutoff") or 0), items))
    failures.extend(_failure("items", m) for m in validate_items(media_type, items))
    format_items = profile.get("format_items") or []
    given = [int(i["format_id"]) for i in format_items]
    if set(given) != format_ids or len(given) != len(set(given)):
        failures.append(_failure("format_items", "All Custom Formats and no extra ones need to be present inside your Profile! Try refreshing your browser."))
    scores = [int(i.get("score") or 0) for i in format_items]
    minimum = int(profile.get("min_format_score") or 0)
    # TODO(ref): Radarr's Max() throws on a profile without format items; no formats counts as a best score of 0.
    if sum(s for s in scores if s > 0) < minimum and max(scores, default=0) < minimum:
        failures.append(_failure("", "Minimum Custom Format Score can never be satisfied"))
    return failures
