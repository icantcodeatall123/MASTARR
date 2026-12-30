"""Moving title folders: Radarr src/NzbDrone.Core/Movies/MoveMovieService.cs (MoveMovieCommand, BulkMoveMovieCommand)
and Sonarr's MoveSeriesService, as one background command for both media types.

The title's path changes in the database first; the command then moves each folder with TransferFolder and, when a
move fails, puts the title's path back (RevertPath). Plex is asked to scan the moved folders in one update (Mastarr's
addition, as after a rename). Unlike Radarr, the command ends as failed when a move failed, so the UI shows it.

Mastarr's addition: moves can wait for the late-night slot (Settings > Media Management > Late-night folder moves), when
nobody's watching from the folders and Plex can scan in peace. A waiting move keeps the title in its old folder until
then (`scheduled_moves`); the `scheduled_moves` task changes the path and runs it when it's due. A move that fails (a file
in use, a drive away) tries again the next late night, up to MAX_ATTEMPTS times in all, before an alert gives up.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from mastarr.commands import commands
from mastarr import live, offline
from mastarr.core import disk
from mastarr.core.ospath import OsPath
from mastarr.core.paths import path_equals
from mastarr.db import session_scope
from mastarr.models import MovieMetadataRow, MovieRow, ScheduledMoveRow, SeriesMetadataRow, SeriesRow
from mastarr.realtime import broker

log = logging.getLogger(__name__)

COMMAND = "move_titles"
LATE_TASK = "scheduled_moves"
MAX_ATTEMPTS = 3  # a move that keeps failing (a file in use) is tried on this many nights in all

Move = tuple[int, str, str]  # title id, source folder, destination folder


def queue(media_type: str, moves: list[Move]) -> None:
    """Queue the folder moves for titles whose path already points at the destination. Call after the commit."""
    moves = [m for m in moves if not path_equals(m[1], m[2])]
    if moves:
        items = [{"id": i, "source": source, "destination": destination} for i, source, destination in moves]
        commands.push(COMMAND, {"media_type": media_type, "items": items})


def late_slot(db: Session, now: datetime | None = None) -> datetime:
    """The next late-night slot (Settings > Media Management, in the server's time zone), in UTC."""
    from mastarr import settings
    from mastarr.settings.sections import GeneralSettings, MediaManagementSettings

    try:
        zone = ZoneInfo(settings.get(db, GeneralSettings).timezone)
    except Exception:  # noqa: BLE001 - an unknown zone: UTC
        zone = ZoneInfo("UTC")
    hours, minutes = (int(p) for p in settings.get(db, MediaManagementSettings).late_moves_at.split(":"))
    local = (now or datetime.now(UTC)).astimezone(zone)
    slot = datetime.combine(local.date(), time(hours, minutes), zone)
    if slot <= local:
        slot = datetime.combine(local.date() + timedelta(days=1), time(hours, minutes), zone)
    return slot.astimezone(UTC)


def schedule(db: Session, media_type: str, moves: list[Move], attempts: int = 0) -> datetime | None:
    """Put these folder moves off to the late-night slot. The titles keep (or get back) their old folders until then;
    a title already waiting is moved to the new destination instead. Returns when they'll run."""
    from mastarr.movies import rootfolders

    moves = [m for m in moves if not path_equals(m[1], m[2])]
    if not moves:
        return None
    run_at = late_slot(db)
    for title_id, source, destination in moves:
        row = _title(db, media_type, title_id)
        if row is None:
            continue
        row.path = source
        row.root_folder_path = rootfolders.best_root_folder_path(db, source, media_type)
        db.query(ScheduledMoveRow).filter_by(media_type=media_type, title_id=title_id).delete()
        db.add(ScheduledMoveRow(media_type=media_type, title_id=title_id, source=source, destination=destination, run_at=run_at, attempts=attempts))
    db.flush()
    broker.publish("moves.updated", {}, audience="admin")
    return run_at


def pending(db: Session) -> list[dict[str, Any]]:
    """The moves waiting for the late-night slot, soonest first, with their titles."""
    out = []
    for row in db.query(ScheduledMoveRow).order_by(ScheduledMoveRow.run_at, ScheduledMoveRow.id):
        title = _title(db, row.media_type, row.title_id)
        out.append(
            {
                "id": row.id,
                "media_type": row.media_type,
                "title_id": row.title_id,
                "title": _name(db, row.media_type, title) if title is not None else "",
                "source": row.source,
                "destination": row.destination,
                "run_at": row.run_at,
                "attempts": row.attempts,
            }
        )
    return out


def cancel(db: Session, move_id: int | None = None) -> int:
    """Drop a waiting move (or all of them): the titles stay in their folders."""
    query = db.query(ScheduledMoveRow)
    if move_id is not None:
        query = query.filter(ScheduledMoveRow.id == move_id)
    gone = query.delete()
    broker.publish("moves.updated", {}, audience="admin")
    return gone


def run_due(now: datetime | None = None) -> int:
    """The moves whose slot has come: each title's path changes to its new folder and the move command takes them (a
    title moved or deleted since is left out). Returns how many went."""
    from mastarr.movies import rootfolders

    now = now or datetime.now(UTC)
    batches: dict[str, list[dict[str, Any]]] = {}
    with session_scope() as db:
        for row in db.query(ScheduledMoveRow).filter(ScheduledMoveRow.run_at <= now).order_by(ScheduledMoveRow.id).all():
            title = _title(db, row.media_type, row.title_id)
            if title is not None and path_equals(title.path, row.source):
                title.path = row.destination
                title.root_folder_path = rootfolders.best_root_folder_path(db, row.destination, row.media_type)
                batches.setdefault(row.media_type, []).append({"id": row.title_id, "source": row.source, "destination": row.destination, "attempts": row.attempts})
            db.delete(row)
    for media_type, items in batches.items():
        commands.push(COMMAND, {"media_type": media_type, "items": items})
    if batches:
        broker.publish("moves.updated", {}, audience="admin")
    return sum(len(items) for items in batches.values())


async def _late_task() -> None:
    import asyncio

    await asyncio.to_thread(run_due)


def folder_renames(db: Session, media_type: str, ids: list[int]) -> list[dict[str, Any]]:
    """Rename folders (Mastarr's, the Movies and TV pages' select mode): each title's folder renamed where it is, in
    its root folder, to the folder format (Settings > Media Management naming) - no other root folder, nothing
    copied. Titles already named so are left out; `clash` marks a name another folder (or title) has already."""
    from mastarr.movies import rootfolders
    from mastarr.movies.service import movie_folder
    from mastarr.tv.service import series_folder

    model = MovieRow if media_type == "movie" else SeriesRow
    taken = {p.casefold() for (p,) in db.query(model.path)}
    out = []
    for row in db.query(model).filter(model.id.in_(ids)).order_by(model.id):
        if isinstance(row, MovieRow):
            meta = db.get(MovieMetadataRow, row.movie_metadata_id)
            name = movie_folder(db, meta) if meta is not None else None
        else:
            meta = db.get(SeriesMetadataRow, row.series_metadata_id)
            name = series_folder(db, meta) if meta is not None else None
        if not name or meta is None:
            continue
        base = rootfolders.best_root_folder_path(db, row.path, media_type)
        destination = os.path.join(base, name)
        if path_equals(destination, row.path):
            continue
        case_only = destination.casefold() == row.path.casefold()
        clash = not case_only and (destination.casefold() in taken or disk.folder_exists(destination))
        if not clash:
            taken.add(destination.casefold())
        out.append({"id": row.id, "title": meta.title, "year": meta.year, "source": row.path, "destination": destination, "clash": clash})
    return out


def rename_folders(db: Session, media_type: str, ids: list[int], late: bool) -> tuple[int, datetime | None]:
    """Rename these titles' folders to the folder format, now (the paths change and are committed, then the move
    command renames each folder) or at the late-night slot. Clashing names are left alone. Returns how many and, put
    off, when."""
    moves = [(r["id"], r["source"], r["destination"]) for r in folder_renames(db, media_type, ids) if not r["clash"]]
    if late:
        return len(moves), schedule(db, media_type, moves)
    from mastarr.movies import rootfolders

    for title_id, _source, destination in moves:
        row = _title(db, media_type, title_id)
        if row is not None:
            row.path = destination
            row.root_folder_path = rootfolders.best_root_folder_path(db, destination, media_type)
    db.commit()  # the move reverts the path on failure, so it runs after this is saved
    queue(media_type, moves)
    return len(moves), None


def _title(db: Session, media_type: str, title_id: int) -> MovieRow | SeriesRow | None:
    return db.get(MovieRow if media_type == "movie" else SeriesRow, title_id)


def _name(db: Session, media_type: str, row: MovieRow | SeriesRow) -> str:
    if isinstance(row, MovieRow):
        meta = db.get(MovieMetadataRow, row.movie_metadata_id)
    else:
        meta = db.get(SeriesMetadataRow, row.series_metadata_id)
    return meta.title if meta is not None else f"{media_type} {row.id}"


def _revert_path(media_type: str, title_id: int, path: str) -> None:
    """RevertPath."""
    from mastarr.movies import rootfolders

    with session_scope() as db:
        row = _title(db, media_type, title_id)
        if row is not None:
            row.path = path
            row.root_folder_path = rootfolders.best_root_folder_path(db, path, media_type)
    broker.publish("movie.updated" if media_type == "movie" else "series.updated", {"id": title_id}, audience="admin")


def move_single(media_type: str, title_id: int, source: str, destination: str, index: int | None = None, total: int | None = None) -> bool | None:
    """MoveSingleMovie. True when the folder moved, None when there was nothing to move, False when the move failed (the
    title's path is put back)."""
    with session_scope() as db:
        row = _title(db, media_type, title_id)
        if row is None:
            return None
        name = _name(db, media_type, row)
    if not OsPath(source).is_rooted:
        log.warning("Folder '%s' for '%s' is invalid, unable to move. Try moving files manually", source, name)
        return None
    outage = offline.drive_down(source) or offline.drive_down(destination)
    if outage is not None and outage.kind in ("disconnected", "unreadable"):
        log.warning("Not moving %s from '%s' to '%s': %s", name, source, destination, outage)
        _revert_path(media_type, title_id, source)
        return False
    if not disk.folder_exists(source):
        log.debug("Folder '%s' for '%s' does not exist, not moving.", source, name)
        return None
    if index is not None and total is not None:
        log.info("Moving %s from '%s' to '%s' (%d/%d)", name, source, destination, index + 1, total)
    else:
        log.info("Moving %s from '%s' to '%s'", name, source, destination)
    if path_equals(source, destination):
        log.info("%s is already in the specified location '%s'.", name, destination)
        return None
    live.step(name)
    try:
        disk.create_folder(os.path.dirname(destination.rstrip("\\/")))
        disk.transfer_folder(source, destination, disk.TransferMode.MOVE)
        log.info("%s moved successfully to %s", name, destination)
    except OSError:
        log.exception("Unable to move %s from '%s' to '%s'. Try moving files manually", name, source, destination)
        _revert_path(media_type, title_id, source)
        return False
    return True


def move_titles(body: dict[str, Any]) -> str:
    """BulkMoveMovieCommand (one title is a MoveMovieCommand)."""
    media_type = body.get("media_type", "movie")
    items = body.get("items") or []
    total = len(items) if len(items) > 1 else None
    failed, moved, retry = 0, [], []
    for index, item in enumerate(items):
        if total:
            live.progress(index + 1, total)
        outcome = move_single(media_type, int(item["id"]), item["source"], item["destination"], index if total else None, total)
        if outcome is False:
            # Mastarr: a file in use (someone watching) or a drive away: try again the next late night, a few times
            attempts = int(item.get("attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS:
                retry.append(((int(item["id"]), item["source"], item["destination"]), attempts))
            else:
                failed += 1
        elif outcome:
            moved.append(item["destination"])
    if moved:
        from mastarr import library_hooks

        with session_scope() as db:
            library_hooks.moved(db, media_type, moved)
    when = None
    if retry:
        with session_scope() as db:
            for move, attempts in retry:
                when = schedule(db, media_type, [move], attempts)
    if failed:
        raise RuntimeError(f"{failed} of {len(items)} couldn't be moved and kept their old folder, see the logs")
    skipped = len(items) - len(moved) - len(retry)
    out = f"{len(moved)} moved" + (f", {skipped} had no folder to move" if skipped else "")
    if retry and when:
        from mastarr import settings
        from mastarr.settings.sections import MediaManagementSettings

        with session_scope() as db:
            out += f", {len(retry)} in use: trying again at {settings.get(db, MediaManagementSettings).late_moves_at}"
    return out


def register() -> None:
    from mastarr.scheduler import scheduler

    commands.register(COMMAND, "Move files", move_titles, live="Moving files")
    scheduler.register(LATE_TASK, "Late-night folder moves", timedelta(minutes=5), _late_task, persist=False, live=False)
