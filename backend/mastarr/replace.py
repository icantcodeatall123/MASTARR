"""Replace file (Mastarr's addition, the movie and series pages): a release picked in an interactive search takes a
file's place. Once the release is in the download client the file it replaces goes to the Recycle Bin (the movie's, or
the files of the release's episodes), so the download imports as the title's file whatever its quality: a release the
profile ranks lower never counts as an upgrade of the file on disk (as Downgrade found). The search for a replacement
leaves out the rejections only that file causes.
"""

from __future__ import annotations

import os
from typing import Any

from sqlalchemy.orm import Session

from mastarr import offline, recyclebin
from mastarr.decisions.core import RejectionType
from mastarr.decisions.movie.models import DownloadRejectionReason as R
from mastarr.mediafiles import importer
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    MovieFileRow,
    MovieRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.movies.library import MovieLibrary
from mastarr.realtime import broker
from mastarr.tv import files

SOURCE = "Replaced"  # the Recycle Bin's name for it
REASON = "replaced"  # the history's

# what the file on disk rejects a release for; a replacement doesn't have to beat it
FILE_ON_DISK = frozenset(
    {
        R.DiskHigherPreference,
        R.DiskHigherRevision,
        R.DiskCutoffMet,
        R.DiskCustomFormatCutoffMet,
        R.DiskCustomFormatScore,
        R.DiskCustomFormatScoreIncrement,
        R.DiskUpgradesNotAllowed,
        R.DiskNotUpgrade,
        R.ExistingFileHasMoreEpisodes,
        R.ProperForOldFile,
        R.NotBetterQuality,
    }
)


class ReplaceError(ValueError):
    pass


def evaluation(decision: Any) -> tuple[list[str], bool]:
    """A search result's rejections (and whether they're all temporary) for a replacement: without the file's."""
    kept = [r for r in decision.rejections if r.reason not in FILE_ON_DISK]
    return [r.message for r in kept], bool(kept) and all(r.type == RejectionType.Temporary for r in kept)


def _movie(db: Session, movie_id: int) -> MovieRow:
    row = db.get(MovieRow, movie_id)
    if row is None:
        raise ReplaceError(f"Movie {movie_id} isn't in the library")
    return row


def _episode_files(db: Session, series_id: int, episode_ids: list[int]) -> list[EpisodeFileRow]:
    file_ids = {f for (f,) in db.query(EpisodeRow.episode_file_id).filter(EpisodeRow.series_id == series_id, EpisodeRow.id.in_(episode_ids), EpisodeRow.episode_file_id > 0)}
    return db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(file_ids)).all() if file_ids else []


def check(db: Session, movie_id: int | None, series_id: int | None) -> None:
    """Before the grab: the title is in the library and its drive is up (raises DriveOffline)."""
    if movie_id is not None:
        offline.check_writable(_movie(db, movie_id).path)
    elif series_id is not None:
        row = db.get(SeriesRow, series_id)
        if row is None:
            raise ReplaceError(f"Series {series_id} isn't in the library")
        offline.check_writable(row.path)
    else:
        raise ReplaceError("Choose the movie or episodes whose file this replaces")


def discard(db: Session, movie_id: int | None, series_id: int | None, episode_ids: list[int]) -> dict[str, int]:
    """After the grab: the replaced files to the Recycle Bin. Returns how many and their size."""
    replaced = {"files": 0, "size": 0}
    if movie_id is not None:
        row = _movie(db, movie_id)
        file_row = db.get(MovieFileRow, row.movie_file_id) if row.movie_file_id else None
        movie = MovieLibrary(db).get(movie_id)
        if file_row is not None and movie is not None:
            replaced = {"files": 1, "size": file_row.size}
            title = f"{movie.title} ({movie.year})" if movie.year else movie.title
            importer.delete_movie_file(db, movie, file_row, REASON, recycle=recyclebin.Origin(SOURCE, "movie", movie_id, title))
            broker.publish("movie.updated", {"id": movie_id}, audience="admin")
        return replaced
    if series_id is None:
        return replaced
    meta = db.query(SeriesMetadataRow).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id == series_id).first()
    for file_row in _episode_files(db, series_id, episode_ids):
        episodes = sorted((e.season_number, e.episode_number) for e in db.query(EpisodeRow).filter_by(episode_file_id=file_row.id))
        code = f"S{episodes[0][0]:02d}" + "".join(f"E{n:02d}" for _, n in episodes) if episodes else os.path.basename(file_row.relative_path)
        replaced["files"] += 1
        replaced["size"] += file_row.size
        files.delete_episode_file(db, file_row, REASON, recycle=recyclebin.Origin(SOURCE, "tv", series_id, f"{meta.title if meta else ''} · {code}"))
    if replaced["files"]:
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    return replaced
