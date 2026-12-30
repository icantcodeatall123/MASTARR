"""Settings > Extras for the UI (Mastarr's addition): which extras are on and today's occasion, for every signed-in user;
and the easter eggs that need the database (Ship of Theseus)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from mastarr import achievements, memo, occasions
from mastarr.auth.deps import Principal, current_principal, require_admin
from mastarr.db import get_db
from mastarr.models import MovieRow
from mastarr.models.history import HistoryEventType, HistoryRow

router = APIRouter(prefix="/extras", tags=["extras"])


@router.get("")
def extras(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(current_principal)) -> dict[str, Any]:
    occasion = occasions.current(db)
    return {**occasions.extras(db).model_dump(), "occasion": occasion.resource() if occasion else None, "today": occasions.today().isoformat()}


@router.get("/movie/{movie_id}/upgrades")
def movie_upgrades(movie_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, int]:
    """Ship of Theseus: how many times the movie's file has been replaced by a better one. Imports Mastarr marked as
    upgrades, or every download import after the first (Radarr's history, once imported, doesn't mark them)."""
    if db.get(MovieRow, movie_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie not found")
    rows = db.query(HistoryRow.event_type, HistoryRow.data).filter(
        HistoryRow.movie_id == movie_id, HistoryRow.event_type.in_([HistoryEventType.IMPORTED, HistoryEventType.FOLDER_IMPORTED])
    )
    marked = downloads = 0
    for event_type, data in rows:
        marked += 1 if (data or {}).get("upgrade") else 0
        downloads += 1 if event_type == HistoryEventType.IMPORTED else 0
    return {"upgrades": max(marked, downloads - 1, 0)}


@router.get("/achievements")
def list_achievements(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Library > Achievements: every milestone and badge, earned or how far along."""
    return memo.cached("achievements", lambda: achievements.listing(db), 120)

