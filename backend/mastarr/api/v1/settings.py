"""Settings sections (admin only)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.auth.deps import Principal, require_admin
from mastarr.core import logging as app_logging
from mastarr.core.security import generate_api_key
from mastarr.db import get_db
from mastarr.realtime import broker
from mastarr.settings import sections
from mastarr.settings.sections import SECTIONS, GeneralSettings, readonly_fields

router = APIRouter(prefix="/settings", tags=["settings"])


class SectionSummary(BaseModel):
    key: str
    title: str
    generic_form: bool


class SectionOut(BaseModel):
    key: str
    title: str
    values: dict[str, Any]
    json_schema: dict[str, Any]


class ApiKeyOut(BaseModel):
    api_key: str


@router.get("", response_model=list[SectionSummary])
def list_sections(_: Principal = Depends(require_admin)) -> list[SectionSummary]:
    return [SectionSummary(key=k, title=s.title, generic_form=s.generic_form) for k, s in SECTIONS.items()]


def _section_out(key: str, value: BaseModel) -> SectionOut:
    info = SECTIONS[key]
    return SectionOut(key=key, title=info.title, values=settings.public(value), json_schema=sections.json_schema(key))


@router.get("/{key}", response_model=SectionOut)
def get_section(key: str, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> SectionOut:
    if key not in SECTIONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown settings section")
    return _section_out(key, settings.get_by_key(db, key))


@router.put("/{key}", response_model=SectionOut)
def update_section(
    key: str,
    payload: dict[str, Any] = Body(...),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> SectionOut:
    if key not in SECTIONS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown settings section")
    # Read-only fields (the API key) are only changed by Mastarr itself.
    for name in readonly_fields(SECTIONS[key].model):
        payload.pop(name, None)
    try:
        value = settings.update(db, key, payload)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    if isinstance(value, GeneralSettings):
        app_logging.set_level(value.log_level)
    if key == "indexer_options":
        from mastarr.movies.tasks import reschedule_rss

        reschedule_rss(db)
    if key in ("schedules", "downloads"):
        from mastarr import schedules

        schedules.apply(db)
    broker.publish("settings.updated", {"key": key}, audience="admin")
    return _section_out(key, value)


@router.get("/general/api-key", response_model=ApiKeyOut)
def reveal_api_key(db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)) -> ApiKeyOut:
    if principal.via_api_key:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in to view the API key")
    return ApiKeyOut(api_key=settings.get(db, GeneralSettings).api_key)


@router.post("/general/api-key", response_model=ApiKeyOut)
def regenerate_api_key(db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)) -> ApiKeyOut:
    if principal.via_api_key:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Sign in to regenerate the API key")
    general = settings.get(db, GeneralSettings)
    general.api_key = generate_api_key()
    settings.save(db, general)
    return ApiKeyOut(api_key=general.api_key)
