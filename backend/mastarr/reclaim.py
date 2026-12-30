"""What a delete gives back (Mastarr's addition): the delete dialogs on the Movies and TV pages and the title pages say
how much space deleting frees before you confirm. A file frees its size only when every link to it goes, so a library
file hardlinked to a download that still seeds frees nothing (`linked`), as on File Management > Orphaned Files; what
goes to the Recycle Bin is freed when the bin lets it go. Only reads.
"""

from __future__ import annotations

import os
import stat
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Literal

from sqlalchemy.orm import Session

from mastarr import offline
from mastarr.core.paths import is_parent_path, path_equals
from mastarr.models import (
    EpisodeFileRow,
    MovieFileRow,
    MovieRow,
    SeriesRow,
    SubtitleFileRow,
)

WORKERS = 8  # titles measured at once (a NAS answers each stat over the network)

MediaType = Literal["movie", "tv"]


def _files(path: str) -> list[tuple[str, os.stat_result]]:
    """Every file at or under `path`, links not followed; nothing when it's gone."""
    try:
        st = os.lstat(path)
    except OSError:
        return []
    if not stat.S_ISDIR(st.st_mode):
        return [(path, st)] if stat.S_ISREG(st.st_mode) else []
    out = []
    for folder, _dirs, names in os.walk(path):
        for name in names:
            full = os.path.join(folder, name)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                out.append((full, st))
    return out


def measure(paths: list[str]) -> dict[str, Any]:
    """What deleting `paths` (files or folders) frees: `size` all of it, `frees` the files whose every link goes with
    it, `linked` the rest (hardlinks of files kept elsewhere, a seeding download's). `offline`: paths on a drive that's
    down, not counted."""
    paths = list(dict.fromkeys(paths))
    down = [p for p in paths if offline.drive_down(p)]
    with ThreadPoolExecutor(WORKERS) as pool:
        found = [f for files in pool.map(_files, [p for p in paths if p not in down]) for f in files]
    inodes: dict[Any, list[int]] = {}  # each file once: [size, its links, its links among these]
    for path, st in found:
        entry = inodes.setdefault((st.st_dev, st.st_ino) if st.st_ino else path, [st.st_size, max(st.st_nlink, 1), 0])
        entry[2] += 1
    size = sum(e[0] for e in inodes.values())
    frees = sum(e[0] for e in inodes.values() if e[2] >= e[1])
    return {"size": size, "frees": frees, "linked": size - frees, "files": len(found), "offline": len(down)}


def title_folders(db: Session, media_type: MediaType, ids: list[int]) -> list[str]:
    """The folders deleting these titles with their files sends away (`delete_movie`, `delete_series`): not one that
    holds another title's folder."""
    row = MovieRow if media_type == "movie" else SeriesRow
    chosen = {i: p for i, p in db.query(row.id, row.path).filter(row.id.in_(ids))}
    others = [(i, p) for i, p in db.query(row.id, row.path)]
    return [path for title_id, path in chosen.items() if not any(i != title_id and (is_parent_path(path, p) or path_equals(path, p)) for i, p in others)]


def title_files(db: Session, media_type: MediaType, ids: list[int]) -> list[str]:
    """These titles' files with their subtitles (what Downgrade sends away)."""
    if media_type == "movie":
        file_ids = [f for (f,) in db.query(MovieRow.movie_file_id).filter(MovieRow.id.in_(ids), MovieRow.movie_file_id > 0)]
    else:
        file_ids = [f for (f,) in db.query(EpisodeFileRow.id).filter(EpisodeFileRow.series_id.in_(ids))]
    return file_paths(db, media_type, file_ids)


def file_paths(db: Session, media_type: MediaType, file_ids: list[int]) -> list[str]:
    """Movie or episode files with their subtitles (what deleting them sends away)."""
    out: list[str] = []
    if media_type == "movie":
        rows = db.query(MovieFileRow.id, MovieFileRow.relative_path, MovieRow.path).join(MovieRow, MovieRow.id == MovieFileRow.movie_id).filter(MovieFileRow.id.in_(file_ids))
        subtitles = db.query(SubtitleFileRow.movie_file_id, SubtitleFileRow.relative_path).filter(SubtitleFileRow.movie_file_id.in_(file_ids))
    else:
        rows = db.query(EpisodeFileRow.id, EpisodeFileRow.relative_path, SeriesRow.path).join(SeriesRow, SeriesRow.id == EpisodeFileRow.series_id).filter(EpisodeFileRow.id.in_(file_ids))
        subtitles = db.query(SubtitleFileRow.episode_file_id, SubtitleFileRow.relative_path).filter(SubtitleFileRow.episode_file_id.in_(file_ids))
    folders: dict[int, str] = {}
    for file_id, relative, folder in rows:
        folders[file_id] = folder
        out.append(os.path.join(folder, relative))
    out += [os.path.join(folders[file_id], relative) for file_id, relative in subtitles if file_id in folders]
    return out
