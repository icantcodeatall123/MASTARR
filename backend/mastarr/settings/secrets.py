"""Secret handling for provider settings models (indexers, download clients).

Same rules as settings sections: fields marked `Secret` are encrypted at rest, masked in API output,
and a masked value sent back on update keeps the stored secret.
"""

from __future__ import annotations

from typing import Any, TypeVar

from pydantic import BaseModel

from mastarr.core import crypto
from mastarr.settings.sections import secret_fields

T = TypeVar("T", bound=BaseModel)


def decrypt_model(model: type[T], stored: dict[str, Any] | None) -> T:
    data = dict(stored or {})
    for name in secret_fields(model):
        if name in data:
            data[name] = crypto.decrypt(data[name]) or ""
    return model.model_validate(data)


def encrypt_model(value: BaseModel) -> dict[str, Any]:
    data = value.model_dump(mode="json")
    for name in secret_fields(type(value)):
        data[name] = crypto.encrypt(data.get(name) or "")
    return data


def public_model(value: BaseModel) -> dict[str, Any]:
    data = value.model_dump(mode="json")
    for name in secret_fields(type(value)):
        data[name] = crypto.mask(data.get(name))
    return data


def merge_model(model: type[T], stored: dict[str, Any] | None, payload: dict[str, Any]) -> T:
    """Validate an update; a masked secret means "keep the stored value"."""
    existing = decrypt_model(model, stored).model_dump() if stored is not None else {}
    data = dict(payload)
    for name in secret_fields(model):
        if data.get(name) == crypto.MASK:
            data[name] = existing.get(name, "")
    return model.model_validate({**existing, **data})
