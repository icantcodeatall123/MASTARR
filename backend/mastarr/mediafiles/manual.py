"""Manual import: list the video files in a folder (or a download) with what Mastarr would do, then import the
ones the user picks with their chosen movie, quality, languages and release group.

Ported from Radarr src/NzbDrone.Core/MediaFiles/MovieImport/Manual/ManualImportService.cs (GetMediaFiles,
ProcessFolder, ProcessFile, MapItem, Execute).
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from mastarr.core import disk
from mastarr.core.paths import get_relative_path, is_parent_path
from mastarr.downloadclients.tracking import TrackedDownloadState, tracked_downloads
from mastarr.mediafiles import importer
from mastarr.mediafiles.decisions import ImportDecisionMaker, aggregate
from mastarr.mediafiles.models import ImportDecision, ImportMode, ImportRejection, ImportRejectionReason, ImportResultType, LocalMovie
from mastarr.mediafiles.service import filter_paths, get_video_files, import_context
from mastarr.models import MovieFileRow
from mastarr.movies.library import MovieLibrary, MultipleMoviesFoundError
from mastarr.movies.parsing import ParsingService
from mastarr.movies.service import file_name_builder
from mastarr.parser.movie import language_parser, quality_parser
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.languages import Language
from mastarr.parser.movie.qualities import QualityModel
from mastarr.parser.movie.release_group_parser import parse_release_group

log = logging.getLogger(__name__)

MAX_UNKNOWN_FILES = 100


def _item(decision: ImportDecision, root_folder: str, download_id: str | None, folder_name: str | None) -> dict[str, Any]:
    """MapItem."""
    local = decision.local_movie
    assert local is not None
    movie = local.movie
    return {
        "path": local.path,
        "relative_path": get_relative_path(root_folder, local.path) if is_parent_path(root_folder, local.path) else os.path.basename(local.path),
        "folder_name": folder_name,
        "name": os.path.splitext(os.path.basename(local.path))[0],
        "size": local.size,
        "movie": {"id": movie.id, "title": movie.title, "year": movie.year} if movie is not None else None,
        "quality": local.quality.to_dict() if local.quality is not None else None,
        "languages": [{"id": lang.id, "name": lang.name} for lang in local.languages],
        "release_group": local.release_group,
        "download_id": download_id,
        "custom_formats": [f.name for f in local.custom_formats],
        "custom_format_score": local.custom_format_score,
        "indexer_flags": local.indexer_flags,
        "rejections": [r.to_dict() for r in decision.rejections],
    }


def _scene_source(movie: Any, folder: str) -> bool:
    return not is_parent_path(movie.path, folder) and movie.path != folder


def get_items(db: Session, path: str | None = None, download_id: str | None = None, movie_id: int | None = None, filter_existing: bool = True) -> list[dict[str, Any]]:
    """GetMediaFiles."""
    if download_id:
        tracked = tracked_downloads.find(download_id)
        if tracked is None:
            return []
        path = (tracked.import_item or tracked.download_item).output_path.full_path
    if not path:
        return []
    if not disk.folder_exists(path):
        if not disk.file_exists(path):
            return []
        root = os.path.dirname(path)
        item = _process_file(db, root, root, path, download_id, movie_id)
        return [item] if item else []
    return _process_folder(db, path, path, download_id, movie_id, filter_existing)


def _process_folder(db: Session, root_folder: str, base_folder: str, download_id: str | None, movie_id: int | None, filter_existing: bool) -> list[dict[str, Any]]:
    library = MovieLibrary(db)
    folder_name = os.path.basename(base_folder.rstrip("\\/"))
    movie = library.get(movie_id) if movie_id else None
    if movie is None and not movie_id:
        try:
            movie = ParsingService(library).get_movie(folder_name)
        except MultipleMoviesFoundError:
            log.warning("Unable to match movie by title")
    item = None
    if download_id:
        tracked = tracked_downloads.find(download_id)
        item = tracked.download_item if tracked is not None else None
        if movie is None and tracked is not None and tracked.remote_movie is not None and tracked.remote_movie.movie is not None:
            movie = library.get(tracked.remote_movie.movie.id)
    if movie is None:
        files = filter_paths(root_folder, get_video_files(base_folder, False))
        if len(files) > MAX_UNKNOWN_FILES:
            log.warning("Unable to determine movie from folder name and found more than 100 files. Skipping parsing")
            return [_unknown(f, root_folder, download_id) for f in files]
        out = [i for f in files if (i := _process_file(db, root_folder, base_folder, f, download_id)) is not None]
        for sub in filter_paths(root_folder, disk.get_directories(base_folder)):
            out += _process_folder(db, root_folder, sub, download_id, None, filter_existing)
        return out
    folder_info = movie_parser.parse_movie_title(folder_name)
    files = filter_paths(root_folder, get_video_files(base_folder))
    existing = [r.relative_path for r in db.query(MovieFileRow).filter_by(movie_id=movie.id)] if filter_existing else None
    decisions = ImportDecisionMaker(import_context(db)).get_import_decisions(files, movie, item, folder_info, _scene_source(movie, base_folder), existing_files=existing)
    return [_item(d, root_folder, download_id, folder_name) for d in decisions]


def _unknown(file: str, root_folder: str, download_id: str | None) -> dict[str, Any]:
    local = LocalMovie(
        path=file,
        release_group=parse_release_group(file),
        quality=quality_parser.parse_quality(file),
        languages=language_parser.parse_languages(file),
        size=disk.get_file_size(file),
    )
    return _item(ImportDecision(local, [ImportRejection(ImportRejectionReason.UnknownMovie, "Unknown Movie")]), root_folder, download_id, None)


def _process_file(db: Session, root_folder: str, base_folder: str, file: str, download_id: str | None, movie_id: int | None = None) -> dict[str, Any] | None:
    library = MovieLibrary(db)
    parsing = ParsingService(library)
    try:
        tracked = tracked_downloads.find(download_id) if download_id else None
        relative = get_relative_path(base_folder, file) if is_parent_path(base_folder, file) else os.path.basename(file)
        # Mastarr: a file paired with a movie by hand (Library Import's Analyze) is that movie's
        movie = (library.get(movie_id) if movie_id else None) or parsing.get_movie(relative.replace("\\", "/").split("/")[0]) or parsing.get_movie(relative)
        if movie is None and tracked is not None and tracked.remote_movie is not None and tracked.remote_movie.movie is not None:
            movie = library.get(tracked.remote_movie.movie.id)
        if movie is None:
            info = movie_parser.parse_movie_path(relative)
            if info is not None and info.primary_movie_title:
                candidates, others = library.find_by_title_candidates([info.primary_movie_title])
                movie = library.find_by_title([info.primary_movie_title], info.year or None, others, candidates)
        if movie is None:
            return _unknown(file, root_folder, download_id)
        decisions = ImportDecisionMaker(import_context(db)).get_import_decisions(
            [file], movie, tracked.download_item if tracked is not None else None, None, _scene_source(movie, base_folder)
        )
        if decisions:
            return _item(decisions[0], root_folder, download_id, None)
    except Exception:  # noqa: BLE001
        log.warning("Failed to process file: %s", file, exc_info=True)
    return {"path": file, "relative_path": os.path.basename(file), "name": os.path.splitext(os.path.basename(file))[0], "size": disk.get_file_size(file), "rejections": []}


def import_files(db: Session, files: list[dict[str, Any]], mode: ImportMode = ImportMode.AUTO) -> list[dict[str, Any]]:
    """ManualImportService.Execute(ManualImportCommand)."""
    library = MovieLibrary(db)
    context = import_context(db)
    opts = importer.options(db, file_name_builder(db))
    results: list[dict[str, Any]] = []
    imported_tracked: dict[str, list[bool]] = {}
    for file in files:
        movie = library.get(int(file["movie_id"]))
        if movie is None:
            results.append({"path": file.get("path"), "imported": False, "errors": ["Movie not found"]})
            continue
        path = file["path"]
        existing = is_parent_path(movie.path, path)
        local = LocalMovie(path=path, movie=movie, existing_file=existing, file_movie_info=movie_parser.parse_movie_path(path))
        tracked = tracked_downloads.find(file["download_id"]) if file.get("download_id") else None
        if tracked is not None:
            local.download_client_movie_info = tracked.remote_movie.parsed if tracked.remote_movie is not None else None
            local.download_item = tracked.download_item
        if file.get("folder_name"):
            local.folder_movie_info = movie_parser.parse_movie_title(file["folder_name"])
            local.scene_source = not existing
        aggregate(local, context)
        # Apply the user-chosen values.
        if file.get("quality"):
            local.quality = QualityModel.from_dict(file["quality"])
        if file.get("languages") is not None:
            local.languages = [Language.find_by_id(int(i)) for i in file["languages"]] or [Language.Unknown]
        if "release_group" in file:
            local.release_group = file.get("release_group") or None
        local.indexer_flags = int(file.get("indexer_flags") or 0)
        local.custom_formats = context.decision_context.formats_for_local(local)
        local.custom_format_score = movie.quality_profile.calculate_custom_format_score(local.custom_formats)
        item = tracked.download_item if tracked is not None else None
        outcome = importer.import_decisions(db, opts, [ImportDecision(local)], not existing or tracked is not None, item, mode)
        ok = bool(outcome) and outcome[0].result == ImportResultType.Imported
        results.append({"path": path, "imported": ok, "errors": outcome[0].errors if outcome else []})
        if tracked is not None:
            imported_tracked.setdefault(tracked.download_item.download_id, []).append(ok)
    for download_id, oks in imported_tracked.items():
        tracked = tracked_downloads.find(download_id)
        if tracked is not None and all(oks):
            tracked.state = TrackedDownloadState.Imported
    return results
