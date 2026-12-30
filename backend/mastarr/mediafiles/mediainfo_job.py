"""The media info job: reads the files in the library that haven't been read yet (Radarr's UpdateMediaInfoService on
MovieScannedEvent, and its schema revision upgrades), a few minutes' worth a run so a large library on a NAS fills in
over the first hours without holding anything up. New downloads are read as they're imported (`import_context`), and a
file whose size changes on a rescan is read again here.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any, Literal

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from mastarr import health, offline, settings
from mastarr.commands import commands
from mastarr.health import HealthResult, HealthType
from mastarr.indexers.base import db_call
from mastarr.mediafiles import mediainfo
from mastarr.models import EpisodeFileRow, MovieFileRow, MovieRow, SeriesRow
from mastarr.settings.sections import MediaManagementSettings

log = logging.getLogger(__name__)

TASK = "read_media_info"
RUN_SECONDS = 240  # how long one run reads for
BATCH = 25

Kind = Literal["movie", "episode"]


def _stale(column: Any) -> Any:
    return or_(column.is_(None), func.coalesce(func.json_extract(column, "$.schema_revision"), 0) < mediainfo.SCHEMA_REVISION)


def _batch(db: Session, skip: set[tuple[Kind, int]]) -> list[tuple[Kind, int, str]]:
    """The next files to read: movies, then episodes."""
    out: list[tuple[Kind, int, str]] = []
    movies = (
        db.query(MovieFileRow.id, MovieRow.path, MovieFileRow.relative_path)
        .join(MovieRow, MovieRow.id == MovieFileRow.movie_id)
        .filter(_stale(MovieFileRow.media_info))
        .order_by(MovieFileRow.id.desc())
        .limit(BATCH + len(skip))
    )
    out += [("movie", i, os.path.join(p, r)) for i, p, r in movies if ("movie", i) not in skip]
    if len(out) < BATCH:
        episodes = (
            db.query(EpisodeFileRow.id, SeriesRow.path, EpisodeFileRow.relative_path)
            .join(SeriesRow, SeriesRow.id == EpisodeFileRow.series_id)
            .filter(_stale(EpisodeFileRow.media_info))
            .order_by(EpisodeFileRow.id.desc())
            .limit(BATCH + len(skip))
        )
        out += [("episode", i, os.path.join(p, r)) for i, p, r in episodes if ("episode", i) not in skip]
    return out[:BATCH]


def _store(db: Session, kind: Kind, file_id: int, value: dict[str, Any] | None) -> None:
    row = db.get(MovieFileRow if kind == "movie" else EpisodeFileRow, file_id)
    if row is not None:
        # a file that can't be read is marked, so it isn't read again until it changes
        row.media_info = value if value is not None else {"failed": True, "schema_revision": mediainfo.SCHEMA_REVISION}


def remaining(db: Session) -> dict[str, int]:
    return {
        "movie": db.query(func.count(MovieFileRow.id)).filter(_stale(MovieFileRow.media_info)).scalar() or 0,
        "episode": db.query(func.count(EpisodeFileRow.id)).filter(_stale(EpisodeFileRow.media_info)).scalar() or 0,
    }


async def run(body: dict[str, Any] | None = None) -> str:
    """Read files until there are none left or the run's time is up."""
    if not (await db_call(lambda db: settings.get(db, MediaManagementSettings))).analyse_video_files:
        return "Analyze video files is off"
    if not await asyncio.to_thread(mediainfo.available):
        return "MediaInfo isn't available on this computer"
    deadline = time.monotonic() + RUN_SECONDS
    read = failed = 0
    tried: set[tuple[Kind, int]] = set()
    while time.monotonic() < deadline:
        batch = await db_call(lambda db: _batch(db, tried))
        if not batch:
            break
        for kind, file_id, path in batch:
            tried.add((kind, file_id))
            if await asyncio.to_thread(offline.drive_down, path) is not None or not await asyncio.to_thread(os.path.exists, path):
                continue  # a drive or NAS share not there right now: read it once it's back, don't mark it
            value = await asyncio.to_thread(mediainfo.read, path)
            if value is None:
                failed += 1
            else:
                read += 1
            await db_call(lambda db, k=kind, i=file_id, v=value: _store(db, k, i, v))
            if time.monotonic() >= deadline:
                break
    left = await db_call(remaining)
    message = f"Read {read} file{'' if read == 1 else 's'}" + (f", {failed} couldn't be read" if failed else "")
    if left["movie"] or left["episode"]:
        message += f"; {left['movie'] + left['episode']} to go"
    log.info("Media info: %s", message)
    return message


async def _task() -> None:
    await run()


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    commands.register(TASK, "Read media info", run, live="Reading media info")
    scheduler.register(TASK, "Read media info from video files", schedules.interval("media_info"), _task, live="Reading media info")


@health.register
def media_info_check(db: Session) -> list[HealthResult]:
    """Mastarr's: Analyse video files is on, but the MediaInfo library can't be loaded."""
    if not settings.get(db, MediaManagementSettings).analyse_video_files or mediainfo.available():
        return []
    return [
        HealthResult(
            "MediaInfoCheck",
            HealthType.WARNING,
            "MediaInfo can't be loaded, so video files aren't analyzed (codecs, HDR and audio in names and on posters)",
            "/settings/media-management",
        )
    ]
