"""The Dashboard's own panels (Mastarr's addition): drives and how soon they fill up, library growth, recently added
and the Wanted totals. See `mastarr.dashboard`."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from mastarr import dashboard, memo, throughput
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db
from mastarr.indexers.base import db_call

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/drives")
async def drives(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """The tracked drives with how much downloads added lately and the days until each is full at that pace."""
    return await db_call(lambda db: memo.cached("dashboard.drives", lambda: dashboard.drives(db), 30, library=False))


@router.get("/growth")
def growth(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return memo.cached("dashboard.growth", lambda: dashboard.growth(db), 600)


@router.get("/downloaded")
def downloaded(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Bytes imported from downloads each day, the last 30 days."""
    return dashboard.downloaded(db)


@router.get("/recent")
def recent(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return dashboard.recent(db)


@router.get("/titles")
def titles(
    movie: str = "", tv: str = "", db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> dict[str, dict[str, Any]]:
    """Posters and names of library titles (comma-separated ids), for the Live tile's downloads: {"movie:1": {...}}."""

    def ids(value: str) -> list[int]:
        return [int(v) for v in value.split(",") if v.strip().isdigit()][:100]

    return {f"{t}:{i}": card for (t, i), card in dashboard.titles(db, ids(movie), ids(tv)).items()}


@router.get("/wanted")
def wanted(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, dict[str, int]]:
    return memo.cached("dashboard.wanted", lambda: dashboard.wanted(db), 120)


@router.get("/library")
async def library(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What the library is made of: resolutions, codecs, dynamic range, audio, running time, release groups."""
    return await db_call(lambda db: memo.cached("dashboard.library", lambda: dashboard.library(db), 300))


@router.get("/pipeline")
def pipeline(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Grabs, imports and failures a day, success rate, grab-to-import time, sources, indexers, the import clock."""
    return memo.cached("dashboard.pipeline", lambda: dashboard.pipeline(db), 60, library=False)


@router.get("/throughput")
def throughput_series(window: int = 3600, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The Live graph: download speed in, Plex's streams and upload out, over the window (900, 3600 or 86400 seconds).
    Asking keeps the samples coming every few seconds (`throughput.sample`) for a while."""
    if window not in throughput.WINDOWS:
        raise HTTPException(422, f"window is one of {', '.join(map(str, throughput.WINDOWS))}")
    throughput.sampler.viewed()
    return throughput.series(window)


@router.get("/system")
def system(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Version, uptime, database size, indexers and clients, the next scheduled task."""
    return dashboard.system(db)
