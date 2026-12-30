"""Custom format storage, validation, profile scores and Radarr/Sonarr JSON import/export.

Validation is Radarr.Api.V3 CustomFormatController's (name required and unique, at least one condition, condition
names not blank, each condition's own validator). Adding a format gives every profile of the same media type a
score of 0 for it, first in the list; deleting it removes the score and, when a profile has none left, resets its
format scores (QualityProfileService.Handle(CustomFormatAdded/DeletedEvent)).

Import and export use the JSON Radarr's and Sonarr's UIs produce and TRaSH Guides publish:
{"name", "includeCustomFormatWhenRenaming", "specifications": [{"name", "implementation", "negate", "required",
"fields": {"value": ...}}]}. Extra keys (trash_id, trash_scores, ...) are ignored, like Radarr's import modal.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mastarr import library_cache
from mastarr.customformats import calculation, specifications
from mastarr.customformats.calculation import CustomFormat
from mastarr.models import CustomFormatRow, QualityProfileRow
from mastarr.realtime import broker


class CustomFormatValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def _error(field: str, message: str) -> dict[str, str]:
    return {"field": field, "message": message}


@dataclass
class FormatInput:
    name: str
    include_when_renaming: bool
    specifications: list[dict[str, Any]]


def parse_payload(media_type: str, data: dict[str, Any]) -> tuple[FormatInput, list[specifications.CustomFormatSpecification]]:
    """Accepts both our resource and Radarr/Sonarr/TRaSH JSON (camelCase, fields as a dict or a list)."""
    if not isinstance(data, dict):
        raise CustomFormatValidationError([_error("", "A custom format must be a JSON object")])
    name = str(data.get("name") or "").strip()
    include = bool(data.get("include_when_renaming", data.get("includeCustomFormatWhenRenaming", False)))
    raw_specs = data.get("specifications") or []
    if not isinstance(raw_specs, list):
        raise CustomFormatValidationError([_error("specifications", "specifications must be a list")])
    built = []
    for i, raw in enumerate(raw_specs):
        try:
            built.append(specifications.build(media_type, raw if isinstance(raw, dict) else {}))
        except specifications.UnknownConditionError as e:
            raise CustomFormatValidationError([_error(f"specifications[{i}]", str(e))]) from e
    return FormatInput(name, include, [s.to_dict() for s in built]), built


def validate(db: Session, media_type: str, data: FormatInput, built: list[specifications.CustomFormatSpecification], format_id: int | None = None) -> None:
    errors: list[dict[str, str]] = []
    if not data.name:
        errors.append(_error("name", "'Name' must not be empty."))
    elif db.query(CustomFormatRow).filter(CustomFormatRow.media_type == media_type, CustomFormatRow.name == data.name, CustomFormatRow.id != (format_id or 0)).first():
        errors.append(_error("name", "Must be unique."))
    if not built:
        errors.append(_error("specifications", "Must contain at least one Condition"))
    if any(not s.name.strip() for s in built):
        errors.append(_error("specifications", "Condition name(s) cannot be empty or consist of only spaces"))
    for i, spec in enumerate(built):
        errors.extend(_error(f"specifications[{i}]", f"{spec.name or spec.implementation_name}: {message}") for message in spec.validate())
    if errors:
        raise CustomFormatValidationError(errors)


def to_resource(row: CustomFormatRow) -> dict[str, Any]:
    specs = []
    for raw in row.specifications:
        cls = specifications.SPECIFICATIONS[row.media_type].get(raw.get("implementation", ""))
        specs.append({**raw, "implementation_name": cls.implementation_name if cls else raw.get("implementation")})
    return {"id": row.id, "media_type": row.media_type, "name": row.name, "include_when_renaming": row.include_when_renaming, "specifications": specs}


def export(row: CustomFormatRow) -> dict[str, Any]:
    """Radarr's ExportCustomFormatModal output (TRaSH-compatible)."""
    return {
        "name": row.name,
        "includeCustomFormatWhenRenaming": row.include_when_renaming,
        "specifications": [
            {"name": s["name"], "implementation": s["implementation"], "negate": s["negate"], "required": s["required"], "fields": s["fields"]} for s in row.specifications
        ],
    }


def _add_to_profiles(db: Session, row: CustomFormatRow) -> None:
    for profile in db.query(QualityProfileRow).filter_by(media_type=row.media_type):
        profile.format_items = [{"format_id": row.id, "score": 0}, *[i for i in profile.format_items if i["format_id"] != row.id]]


def _remove_from_profiles(db: Session, row: CustomFormatRow) -> None:
    for profile in db.query(QualityProfileRow).filter_by(media_type=row.media_type):
        profile.format_items = [i for i in profile.format_items if i["format_id"] != row.id]
        if not profile.format_items:
            profile.min_format_score, profile.cutoff_format_score, profile.min_upgrade_format_score = 0, 0, 1


def create(db: Session, media_type: str, data: dict[str, Any]) -> CustomFormatRow:
    parsed, built = parse_payload(media_type, data)
    validate(db, media_type, parsed, built)
    row = CustomFormatRow(media_type=media_type, name=parsed.name, include_when_renaming=parsed.include_when_renaming, specifications=parsed.specifications)
    db.add(row)
    db.flush()
    _add_to_profiles(db, row)
    db.flush()
    broker.publish("customformat.updated", {"id": row.id, "media_type": media_type}, audience="admin")
    return row


def update(db: Session, row: CustomFormatRow, data: dict[str, Any]) -> CustomFormatRow:
    parsed, built = parse_payload(row.media_type, data)
    validate(db, row.media_type, parsed, built, row.id)
    row.name, row.include_when_renaming, row.specifications = parsed.name, parsed.include_when_renaming, parsed.specifications
    db.flush()
    broker.publish("customformat.updated", {"id": row.id, "media_type": row.media_type}, audience="admin")
    return row


def delete(db: Session, row: CustomFormatRow) -> None:
    _remove_from_profiles(db, row)
    db.delete(row)
    db.flush()
    broker.publish("customformat.deleted", {"id": row.id, "media_type": row.media_type}, audience="admin")


def import_formats(db: Session, media_type: str, payload: Any, replace: bool = True) -> list[dict[str, Any]]:
    """One format or a list. A format with an existing name is replaced (or skipped when replace is False)."""
    items = payload if isinstance(payload, list) else [payload]
    results: list[dict[str, Any]] = []
    for item in items:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
        try:
            existing = db.query(CustomFormatRow).filter_by(media_type=media_type, name=name).one_or_none() if name else None
            if existing is not None and not replace:
                results.append({"name": name, "action": "skipped", "id": existing.id})
                continue
            # Both validate before writing anything, so a bad format leaves the rest of the import alone.
            row = update(db, existing, item) if existing is not None else create(db, media_type, item)
            results.append({"name": row.name, "action": "updated" if existing is not None else "created", "id": row.id})
        except CustomFormatValidationError as e:
            results.append({"name": name or "(no name)", "action": "error", "errors": e.errors})
    return results


_loaded: dict[str, list[CustomFormat]] = {}  # media type -> the formats, compiled; read-only once built
_loaded_lock = threading.Lock()


def _forget_loaded() -> None:
    _loaded.clear()


library_cache.watch(frozenset({"custom_formats"}), _forget_loaded)


def load(db: Session, media_type: str) -> list[CustomFormat]:
    """Every custom format of a media type, built once and shared until one is saved or deleted. Each library used to
    build its own (every queue poll, announce and search), and the tracked downloads kept a copy each with their own
    compiled patterns. Callers only read them."""
    formats = _loaded.get(media_type)
    if formats is None:
        with _loaded_lock:
            formats = _loaded.get(media_type)
            if formats is None:
                formats = [calculation.from_row(r) for r in db.query(CustomFormatRow).filter_by(media_type=media_type).order_by(CustomFormatRow.name)]
                _loaded[media_type] = formats
    return formats
