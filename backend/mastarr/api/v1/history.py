"""Activity > History (admin). Radarr's GET /api/v3/history: paged, newest first, filter by event type."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from mastarr import history
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db
from mastarr.models import HistoryEventType

router = APIRouter(prefix="/history", tags=["history"])


@router.get("")
def get_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    event_type: str | None = Query(None, pattern="^(" + "|".join(HistoryEventType.ALL) + ")$"),
    download_id: str | None = Query(None, max_length=64),
    movie_id: int | None = Query(None),
    series_id: int | None = Query(None),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    return history.page(db, page, page_size, event_type, download_id, movie_id, series_id)
