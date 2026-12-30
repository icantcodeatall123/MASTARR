"""The weekly summary (after Mediarium's): once a week the admins get an alert in the app saying what the week
brought: titles and episodes downloaded and how much, upgrades, failed downloads, requests and plays on Plex.

Runs on the "weekly_summary" schedule (Settings > Schedules, off or every week); quiet weeks send nothing.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import notifications
from mastarr.indexers.base import db_call
from mastarr.models import HistoryEventType, HistoryRow
from mastarr.models.request import MediaRequestRow
from mastarr.models.serverstats import PlexPlayRow

log = logging.getLogger(__name__)

TASK = "weekly_summary"
KIND = "summary"


def _bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            return f"{value:.0f} {unit}" if unit in ("B", "KB") else f"{value:.1f} {unit}"
        value /= 1000
    return f"{size} B"


def week(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """The last seven days in numbers."""
    since = (now or datetime.now(UTC)) - timedelta(days=7)
    movies: set[int] = set()
    episodes: set[int] = set()
    series: set[int] = set()
    seen: set[str] = set()
    size = upgrades = 0
    rows = db.query(HistoryRow.movie_id, HistoryRow.series_id, HistoryRow.episode_id, HistoryRow.data).filter(HistoryRow.event_type == HistoryEventType.IMPORTED, HistoryRow.date >= since)
    for movie_id, series_id, episode_id, data in rows:
        data = data or {}
        if movie_id:
            movies.add(movie_id)
        if episode_id:
            episodes.add(episode_id)
        if series_id:
            series.add(series_id)
        path = str(data.get("imported_path") or "")
        if path not in seen:
            seen.add(path)
            size += int(data.get("size") or 0)
            upgrades += bool(data.get("upgrade"))
    failed = db.query(HistoryRow).filter(HistoryRow.event_type == HistoryEventType.FAILED, HistoryRow.date >= since).count()
    requests = db.query(MediaRequestRow).filter(MediaRequestRow.created_at >= since).count()
    plays = db.query(PlexPlayRow).filter(PlexPlayRow.viewed_at >= since, PlexPlayRow.media_type.in_(("movie", "episode"))).count()
    return {"movies": len(movies), "episodes": len(episodes), "series": len(series), "bytes": size, "upgrades": upgrades, "failed": failed, "requests": requests, "plays": plays}


def describe(numbers: dict[str, Any]) -> str | None:
    """The alert's body, or None for a quiet week."""
    parts = []
    if numbers["movies"]:
        parts.append(f"{numbers['movies']} movie{'s' * (numbers['movies'] != 1)}")
    if numbers["episodes"]:
        shows = f" of {numbers['series']} series" if numbers["series"] > 1 else ""
        parts.append(f"{numbers['episodes']} episode{'s' * (numbers['episodes'] != 1)}{shows}")
    lines = []
    if parts:
        line = " and ".join(parts) + f" downloaded ({_bytes(numbers['bytes'])})"
        if numbers["upgrades"]:
            line += f", {numbers['upgrades']} of them upgrade{'s' * (numbers['upgrades'] != 1)}"
        lines.append(line + ".")
    if numbers["failed"]:
        lines.append(f"{numbers['failed']} download{'s' * (numbers['failed'] != 1)} failed and {'were' if numbers['failed'] != 1 else 'was'} replaced.")
    if numbers["requests"]:
        lines.append(f"{numbers['requests']} new request{'s' * (numbers['requests'] != 1)}.")
    if numbers["plays"]:
        lines.append(f"{numbers['plays']} play{'s' * (numbers['plays'] != 1)} on Plex.")
    return " ".join(lines) or None


async def send() -> None:
    numbers = await db_call(week)
    body = describe(numbers)
    if body is None:
        log.info("Weekly summary: a quiet week, nothing to tell")
        return
    await notifications.alert(KIND, "Your Week in Mastarr", body, level="info", link="/dashboard")


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    scheduler.register(TASK, "Weekly summary", schedules.interval("weekly_summary"), send, live="Writing the weekly summary")
