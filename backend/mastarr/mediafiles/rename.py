"""Renaming movie files to the naming format.

Ported from Radarr src/NzbDrone.Core/MediaFiles/RenameMovieFileService.cs (previews, RenameFiles),
Extras/ExtraService.MoveFilesAfterRename (subtitles follow the movie file) and HistoryService.Handle(MovieFileRenamedEvent).
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history, library_hooks, offline
from mastarr.core import disk
from mastarr.core.disk import TransferMode
from mastarr.core.paths import get_relative_path
from mastarr.decisions.context import MovieDecisionContext
from mastarr.models import HistoryEventType, MovieFileRow, SubtitleFileRow
from mastarr.movies.library import MovieLibrary, file_from_row
from mastarr.movies.service import file_name_builder
from mastarr.organizer.naming import FileNameBuilder
from mastarr.realtime import broker

log = logging.getLogger(__name__)


def previews(db: Session, movie_id: int) -> list[dict[str, Any]]:
    """GetRenamePreviews: files whose path would change."""
    library = MovieLibrary(db)
    movie = library.get(movie_id)
    if movie is None:
        return []
    builder = file_name_builder(db)
    context = MovieDecisionContext(formats=library.formats())
    out = []
    for row in db.query(MovieFileRow).filter_by(movie_id=movie_id):
        movie_file = file_from_row(row, movie.path)
        current = os.path.join(movie.path, row.relative_path)
        new_name = builder.build_file_name(movie, movie_file, context.formats_for_file(movie_file, movie))
        new_path = FileNameBuilder.build_file_path(movie, new_name, os.path.splitext(current)[1])
        if current != new_path:
            out.append({"movie_id": movie_id, "movie_file_id": row.id, "existing_path": row.relative_path, "new_path": get_relative_path(movie.path, new_path)})
    return out


def rename_movie(db: Session, movie_id: int, file_ids: list[int] | None = None) -> list[dict[str, Any]]:
    """RenameMovieCommand / RenameFilesCommand."""
    library = MovieLibrary(db)
    movie = library.get(movie_id)
    if movie is None:
        return []
    outage = offline.drive_down(movie.path)
    if outage is not None:
        log.warning("Not renaming %s: %s", movie.title, outage)
        return []
    builder = file_name_builder(db)
    context = MovieDecisionContext(formats=library.formats())
    renamed = []
    query = db.query(MovieFileRow).filter_by(movie_id=movie_id)
    if file_ids:
        query = query.filter(MovieFileRow.id.in_(file_ids))
    for row in query.all():
        previous_relative = row.relative_path
        previous_path = os.path.join(movie.path, previous_relative)
        movie_file = file_from_row(row, movie.path)
        new_name = builder.build_file_name(movie, movie_file, context.formats_for_file(movie_file, movie))
        new_path = FileNameBuilder.build_file_path(movie, new_name, os.path.splitext(previous_path)[1])
        if previous_path == new_path:
            continue
        try:
            disk.transfer_file(previous_path, new_path, TransferMode.MOVE)
        except disk.DiskTransferError as e:
            log.warning("File not renamed: %s", e)
            continue
        except OSError:
            log.exception("Failed to rename file: %s", previous_path)
            continue
        row.relative_path = get_relative_path(movie.path, new_path)
        _move_subtitles(db, movie.path, row, previous_relative)
        history.record(
            db,
            HistoryEventType.RENAMED,
            previous_path,
            media_type="movie",
            quality=row.quality,
            movie_id=movie_id,
            data={
                "source_path": previous_path,
                "source_relative_path": previous_relative,
                "path": new_path,
                "relative_path": row.relative_path,
                "release_group": row.release_group,
                "size": row.size,
            },
        )
        renamed.append({"movie_file_id": row.id, "previous_relative_path": previous_relative, "relative_path": row.relative_path})
    if renamed:
        _remove_empty_subfolders(movie.path)
        broker.publish("movie.updated", {"id": movie_id}, audience="admin")
        library_hooks.renamed(db, "movie", movie.path)
    db.flush()
    return renamed


def _move_subtitles(db: Session, movie_path: str, file_row: MovieFileRow, previous_relative: str) -> None:
    """ExtraService.MoveFilesAfterRename: keep each subtitle's suffix after the new movie file name."""
    old_base = os.path.splitext(previous_relative)[0]
    new_base = os.path.splitext(file_row.relative_path)[0]
    for sub in db.query(SubtitleFileRow).filter_by(movie_file_id=file_row.id).all():
        if not sub.relative_path.startswith(old_base):
            continue
        target_relative = new_base + sub.relative_path[len(old_base) :]
        source, target = os.path.join(movie_path, sub.relative_path), os.path.join(movie_path, target_relative)
        if source != target and disk.file_exists(source):
            try:
                disk.transfer_file(source, target, TransferMode.MOVE, overwrite=True)
                sub.relative_path = target_relative
            except OSError:
                log.warning("Unable to move subtitle %s", source, exc_info=True)


def _remove_empty_subfolders(path: str) -> None:
    for root, dirs, files in os.walk(path, topdown=False):
        if root != path and not dirs and not files:
            try:
                os.rmdir(root)
            except OSError:
                pass
