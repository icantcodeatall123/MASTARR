"""Typed settings framework.

Each section is a Pydantic model registered in `sections.SECTIONS`. Sections are stored as one
JSON row per key in the `settings` table. Fields declared with the `Secret` type are encrypted
at rest and masked in API responses; sending the mask back on update keeps the stored value.
"""

from __future__ import annotations

import logging
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from mastarr.core import crypto
from mastarr.db import utcnow
from mastarr.models import Setting
from mastarr.settings.sections import SECTIONS, secret_fields

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class UnknownSectionError(KeyError):
    pass


def section_model(key: str) -> type[BaseModel]:
    try:
        return SECTIONS[key].model
    except KeyError as exc:
        raise UnknownSectionError(key) from exc


def _key_for(model: type[BaseModel]) -> str:
    for key, section in SECTIONS.items():
        if section.model is model:
            return key
    raise UnknownSectionError(model.__name__)


def _decrypt_row(model: type[T], raw: dict[str, Any]) -> T:
    data = dict(raw)
    for name in secret_fields(model):
        if name in data:
            data[name] = crypto.decrypt(data[name]) or ""
    try:
        return model.model_validate(data)
    except ValidationError:
        # A stored section from an older version may fail validation; keep the valid fields.
        log.warning("Settings section %s failed validation; falling back to defaults for bad fields", model.__name__)
        defaults = model().model_dump()
        merged = {**defaults, **{k: v for k, v in data.items() if k in defaults}}
        try:
            return model.model_validate(merged)
        except ValidationError:
            return model()


def get(db: Session, model: type[T]) -> T:
    row = db.get(Setting, _key_for(model))
    return _decrypt_row(model, row.value if row else {})


def get_by_key(db: Session, key: str) -> BaseModel:
    model = section_model(key)
    row = db.get(Setting, key)
    return _decrypt_row(model, row.value if row else {})


def save(db: Session, value: BaseModel) -> None:
    model = type(value)
    key = _key_for(model)
    data = value.model_dump(mode="json")
    for name in secret_fields(model):
        data[name] = crypto.encrypt(data.get(name) or "")
    row = db.get(Setting, key)
    if row is not None:
        row.value = data
    else:
        # An upsert: two sessions can both find a section missing when tasks save it for the first time together.
        now = utcnow()
        stmt = sqlite_insert(Setting).values(key=key, value=data, updated_at=now)
        db.execute(stmt.on_conflict_do_update(index_elements=[Setting.key], set_={"value": stmt.excluded.value, "updated_at": now}))
    db.flush()


def public(value: BaseModel) -> dict[str, Any]:
    """Serialise for API responses with secrets masked."""
    data = value.model_dump(mode="json")
    for name in secret_fields(type(value)):
        data[name] = crypto.mask(data.get(name))
    return data


def update(db: Session, key: str, payload: dict[str, Any]) -> BaseModel:
    """Merge a partial update. Masked secrets are treated as "unchanged"."""
    model = section_model(key)
    current = get_by_key(db, key).model_dump()
    for name in secret_fields(model):
        if payload.get(name) == crypto.MASK:
            payload.pop(name)
    merged = {**current, **{k: v for k, v in payload.items() if k in model.model_fields}}
    # validators that check what you type see `changed` (the fields this update sets), so a stored value never blocks a save
    value = model.model_validate(merged, context={"changed": set(payload) & set(model.model_fields)})
    save(db, value)
    return value
