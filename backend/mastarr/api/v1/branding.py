"""Branding: your own name and logo (Settings > General). Reading it needs no sign-in: the sign-in page shows it."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from mastarr import branding
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db

router = APIRouter(prefix="/branding", tags=["branding"])


@router.get("")
def get_branding(db: Session = Depends(get_db, scope="function")) -> dict[str, Any]:
    return branding.resource(db)


@router.get("/logo")
def get_logo() -> Response:
    path = branding.logo()
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No logo")
    # an SVG is only ever an image here: nothing in it runs
    return FileResponse(path, media_type=branding.TYPES[path.suffix], headers={"Cache-Control": "public, max-age=31536000, immutable", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})


@router.post("/logo")
async def upload_logo(request: Request, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Your logo (the request body), in place of Mastarr's."""
    try:
        branding.save_logo(await request.body())
    except branding.LogoError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    return branding.resource(db)


@router.delete("/logo")
def delete_logo(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Back to Mastarr's logo."""
    branding.delete_logo()
    return branding.resource(db)
