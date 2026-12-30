"""Settings > Schedules: how often every automatic job runs (see mastarr.schedules)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from mastarr import schedules
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db
from mastarr.realtime import broker

router = APIRouter(tags=["schedules"])


@router.get("/schedules")
def list_schedules(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return schedules.items(db)


@router.put("/schedules")
def update_schedules(
    body: dict[str, int] = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> list[dict[str, Any]]:
    try:
        result = schedules.update(db, body)
    except schedules.ScheduleError as e:
        raise HTTPException(422, str(e)) from e
    db.commit()
    for key in ("schedules", "indexer_options", "downloads"):
        broker.publish("settings.updated", {"key": key}, audience="admin")
    broker.publish("task.status", {}, audience="admin")
    return result
