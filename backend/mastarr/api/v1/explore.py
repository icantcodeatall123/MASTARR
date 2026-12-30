"""Explore (admin): Six Degrees (`mastarr.explore`), on Watch Now."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from mastarr import explore
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db

router = APIRouter(prefix="/explore", tags=["explore"])


@router.get("/cast")
def cast(q: str = Query("", max_length=128), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Actors in the library's films, by name (Six Degrees' pickers)."""
    return explore.cast_search(db, q)


@router.get("/six-degrees")
def six_degrees(a: int = Query(..., ge=1), b: int = Query(..., ge=1), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The shortest chain of shared films between two actors (TMDB person ids), through the films on disk."""
    return explore.six_degrees(db, a, b)
