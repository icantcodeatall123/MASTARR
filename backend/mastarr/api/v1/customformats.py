"""Custom formats (admin): CRUD, condition schema, and Radarr/Sonarr/TRaSH JSON import and export.

Mirrors Radarr's /api/v3/customformat and /customformat/schema. Movies and TV keep separate formats, so list,
create, schema and import take `media_type`. Bodies are our resource or Radarr/TRaSH JSON (see customformats.service).
Testing a title against the formats is GET /parse, which returns the matches and each profile's score.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_admin
from mastarr.customformats import service, specifications
from mastarr.db import get_db
from mastarr.models import CustomFormatRow

router = APIRouter(tags=["customformats"])

MediaTypeParam = Literal["movie", "tv"]


def _load(db: Session, format_id: int) -> CustomFormatRow:
    row = db.get(CustomFormatRow, format_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Custom format not found")
    return row


def _invalid(e: service.CustomFormatValidationError) -> HTTPException:
    return HTTPException(422, e.errors)


@router.get("/customformat")
def list_formats(media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    rows = db.query(CustomFormatRow).filter_by(media_type=media_type).order_by(CustomFormatRow.name).all()
    return [service.to_resource(r) for r in rows]


@router.get("/customformat/schema")
def format_schema(media_type: MediaTypeParam = Query(...), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """CustomFormatController.GetTemplates: one entry per condition type with its fields and options."""
    return specifications.schema(media_type)


@router.get("/customformat/export")
def export_all(media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    rows = db.query(CustomFormatRow).filter_by(media_type=media_type).order_by(CustomFormatRow.name).all()
    return [service.export(r) for r in rows]


@router.post("/customformat/import")
def import_formats(
    payload: Any = Body(...),
    media_type: MediaTypeParam = Query(...),
    replace: bool = Query(True, description="Replace formats with the same name; false skips them"),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Paste one format or a list, as Radarr's Import Custom Format modal or TRaSH Guides JSON."""
    if not isinstance(payload, dict | list) or (isinstance(payload, list) and not payload):
        raise HTTPException(422, [{"field": "", "message": "Paste a custom format JSON object or a list of them"}])
    results = service.import_formats(db, media_type, payload, replace)
    return {"results": results, "imported": sum(r["action"] in ("created", "updated") for r in results)}


@router.get("/customformat/{format_id}")
def get_format(format_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return service.to_resource(_load(db, format_id))


@router.get("/customformat/{format_id}/export")
def export_format(format_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return service.export(_load(db, format_id))


@router.post("/customformat", status_code=201)
def create_format(
    body: dict[str, Any] = Body(...), media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    try:
        return service.to_resource(service.create(db, media_type, body))
    except service.CustomFormatValidationError as e:
        raise _invalid(e) from e


@router.put("/customformat/{format_id}")
def update_format(format_id: int, body: dict[str, Any] = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    row = _load(db, format_id)
    try:
        return service.to_resource(service.update(db, row, body))
    except service.CustomFormatValidationError as e:
        raise _invalid(e) from e


@router.delete("/customformat/{format_id}", status_code=204)
def delete_format(format_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    service.delete(db, _load(db, format_id))
    return Response(status_code=204)
