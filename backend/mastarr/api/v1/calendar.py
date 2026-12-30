"""Calendar: events for the UI and the iCal feed (Radarr's and Sonarr's CalendarController + CalendarFeedController).

The feed is `GET /api/v1/calendar/mastarr.ics?apikey=...`; calendar apps can't send headers, so the API key goes in the
query string as Radarr's and Sonarr's feeds take it.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_permission
from mastarr.auth.permissions import Permission, has_permission
from mastarr.calendar import service
from mastarr.db import get_db

router = APIRouter(tags=["calendar"])

can_view = require_permission(Permission.VIEW_CALENDAR)


def _moment(value: str | None, default: datetime) -> datetime:
    """FullCalendar sends ISO times with an offset; Radarr's API takes plain dates too."""
    if not value:
        return default
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as e:
        raise HTTPException(422, [{"field": "start", "message": f"Not a date: {value}"}]) from e
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


@router.get("/calendar")
def calendar(
    start: str | None = Query(None),
    end: str | None = Query(None),
    unmonitored: bool = Query(False),
    media: Literal["all", "movie", "tv"] = Query("all"),
    tags: str = Query("", description="Comma-separated tag ids"),
    db: Session = Depends(get_db, scope="function"),
    principal: Principal = Depends(can_view),
) -> list[dict[str, Any]]:
    today = datetime.combine(datetime.now(UTC).date(), time.min, UTC)
    window = service.Window(_moment(start, today), _moment(end, today + timedelta(days=2)))
    tag_ids = {int(t) for t in tags.split(",") if t.strip().isdigit()}
    # pending requests: everyone's for request managers, otherwise the user's own
    manager = has_permission(Permission.MANAGE_REQUESTS, principal.permissions)
    return service.events(db, window, unmonitored, media, tag_ids, include_requests=True, requested_by=None if manager else principal.user_id or 0)


@router.get("/calendar/mastarr.ics")
def calendar_feed(
    past_days: int = Query(7, alias="pastDays", ge=0, le=365),
    future_days: int = Query(28, alias="futureDays", ge=0, le=365),
    tags: str = Query("", description="Comma-separated tag labels"),
    unmonitored: bool = Query(False),
    media: Literal["all", "movie", "tv"] = Query("all"),
    premieres_only: bool = Query(False, alias="premieresOnly"),
    as_all_day: bool = Query(False, alias="asAllDay"),
    release_types: str = Query("", alias="releaseTypes", description="cinemas,digital,physical (default all)"),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(can_view),
) -> Response:
    types = tuple(t for t in service.RELEASE_TYPES if t in {x.strip() for x in release_types.split(",")}) or service.RELEASE_TYPES
    body = service.feed(db, past_days, future_days, tags, unmonitored, media, premieres_only, as_all_day, types)
    return Response(body, media_type="text/calendar; charset=utf-8")

