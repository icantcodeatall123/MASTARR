"""Import entry points: completed downloads, manual paths and disk scans.

Ported from Radarr src/NzbDrone.Core/MediaFiles/{DownloadedMovieImportService,DiskScanService,
MediaFileTableCleanupService}.cs (ProcessPath/ProcessFolder/ProcessFile, ShouldDeleteFolder, Scan, GetVideoFiles,
FilterPaths). The ImportContext is filled from the database here.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session

from mastarr import library_hooks, offline, settings
from mastarr.core import disk
from mastarr.core.paths import get_relative_path, is_parent_path, path_equals, path_key
from mastarr.decisions import service as decisions_service
from mastarr.decisions.core import ProperDownloadTypes
from mastarr.decisions.movie.models import Movie, MovieHistory, MovieHistoryEventType
from mastarr.mediafiles import importer, inspection, mediainfo
from mastarr.mediafiles.decisions import ImportContext, ImportDecisionMaker
from mastarr.mediafiles.models import (
    ARCHIVE_EXTENSIONS,
    DANGEROUS_EXTENSIONS,
    EXECUTABLE_EXTENSIONS,
    DetectSampleResult,
    GrabbedReleaseInfo,
    ImportDecision,
    ImportMode,
    ImportRejection,
    ImportRejectionReason,
    ImportResult,
    ImportResultType,
    LocalMovie,
    is_sample,
    is_video_file,
)
from mastarr.models import HistoryEventType, HistoryRow, MovieFileRow, MovieRow
from mastarr.movies import rootfolders
from mastarr.movies.library import MovieLibrary
from mastarr.movies.parsing import ParsingService
from mastarr.movies.service import file_name_builder
from mastarr.parser.common import IGNORE_CASE, net_regex
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.qualities import QualityModel
from mastarr.settings.sections import MediaManagementSettings

log = logging.getLogger(__name__)

EXCLUDED_EXTRAS_SUB_FOLDER_REGEX = net_regex(
    r"(?:\\|\/|^)(?:extras|extrafanart|behind the scenes|deleted scenes|featurettes|interviews|other|scenes|sample[s]?|shorts|trailers)(?:\\|\/)", IGNORE_CASE
)
EXCLUDED_SUB_FOLDERS_REGEX = net_regex(r"(?:\\|\/|^)(?:@eadir|\.@__thumb|plex versions|\.[^\\/]+)(?:\\|\/)", IGNORE_CASE)
EXCLUDED_EXTRA_FILES_REGEX = net_regex(r"(-(trailer|other|behindthescenes|deleted|featurette|interview|scene|short)\.[^.]+$)", IGNORE_CASE)
EXCLUDED_FILES_REGEX = net_regex(r"^\.(_|unmanic|DS_Store$)|^Thumbs\.db$", IGNORE_CASE)

_HISTORY_TYPES = {
    HistoryEventType.GRABBED: MovieHistoryEventType.Grabbed,
    HistoryEventType.IMPORTED: MovieHistoryEventType.DownloadFolderImported,
    HistoryEventType.FAILED: MovieHistoryEventType.DownloadFailed,
    HistoryEventType.DELETED: MovieHistoryEventType.MovieFileDeleted,
    HistoryEventType.FOLDER_IMPORTED: MovieHistoryEventType.MovieFolderImported,
    HistoryEventType.RENAMED: MovieHistoryEventType.MovieFileRenamed,
    HistoryEventType.IGNORED: MovieHistoryEventType.DownloadIgnored,
}


def to_movie_history(row: HistoryRow) -> MovieHistory:
    return MovieHistory(
        event_type=_HISTORY_TYPES.get(row.event_type, MovieHistoryEventType.Unknown),
        quality=QualityModel.from_dict(row.quality) if row.quality else QualityModel(),
        date=row.date,
        download_id=row.download_id,
        source_title=row.source_title,
        data={k: str(v) for k, v in (row.data or {}).items() if v is not None},
    )


def history_for_movie(db: Session, movie_id: int) -> list[MovieHistory]:
    """HistoryService.GetByMovieId: newest first."""
    rows = db.query(HistoryRow).filter_by(movie_id=movie_id).order_by(HistoryRow.date.desc(), HistoryRow.id.desc()).all()
    return [to_movie_history(r) for r in rows]


def grabs_for_download(db: Session, download_id: str) -> list[GrabbedReleaseInfo]:
    rows = db.query(HistoryRow).filter_by(download_id=download_id, event_type=HistoryEventType.GRABBED).order_by(HistoryRow.date.desc()).all()
    return [GrabbedReleaseInfo(r.source_title, (r.data or {}).get("indexer") or "", int((r.data or {}).get("size") or 0), [r.movie_id] if r.movie_id else []) for r in rows]


def import_context(db: Session) -> ImportContext:
    media = settings.get(db, MediaManagementSettings)
    return ImportContext(
        decision_context=decisions_service.context_for(db, "movie"),
        history_for_movie=lambda movie_id: history_for_movie(db, movie_id),
        grabs_for_download=lambda download_id: grabs_for_download(db, download_id),
        skip_free_space_check=media.skip_free_space_check_when_importing,
        minimum_free_space_mb=media.minimum_free_space_when_importing,
        download_propers_and_repacks=ProperDownloadTypes(media.download_propers_and_repacks),
        read_media_info=mediainfo.read if media.analyse_video_files else (lambda path: None),
        reject_runtime_mismatch=media.reject_runtime_mismatch,
        reject_missing_audio_language=media.reject_missing_audio_language,
        foreign_audio=media.foreign_audio,
        audio_languages=list(media.audio_languages),
    )


# -- DiskScanService helpers --------------------------------------------------------------------------------------


def get_video_files(path: str, all_directories: bool = True) -> list[str]:
    return [f for f in disk.get_files(path, all_directories) if is_video_file(f)]


def filter_paths(base_path: str, paths: list[str], filter_extras: bool = True) -> list[str]:
    def relative(p: str) -> str:
        return get_relative_path(base_path, p) if is_parent_path(base_path, p) else p

    out = [p for p in paths if not EXCLUDED_SUB_FOLDERS_REGEX.search(relative(p)) and not EXCLUDED_FILES_REGEX.search(os.path.basename(p))]
    if filter_extras:
        out = [p for p in out if not EXCLUDED_EXTRAS_SUB_FOLDER_REGEX.search(relative(p)) and not EXCLUDED_EXTRA_FILES_REGEX.search(os.path.basename(p))]
    return out


# -- DownloadedMovieImportService -------------------------------------------------------------------------------------


def _result(reason: ImportRejectionReason, message: str, path: str | None = None) -> ImportResult:
    local = LocalMovie(path=path) if path else None
    return ImportResult(ImportDecision(local, [ImportRejection(reason, message)]), [message])


def process_path(db: Session, path: str, mode: ImportMode = ImportMode.AUTO, movie: Movie | None = None, item: Any = None) -> list[ImportResult]:
    """ProcessPath."""
    library = MovieLibrary(db)
    if disk.folder_exists(path):
        if movie is None:
            movie = ParsingService(library).get_movie(_cleaned_folder_name(os.path.basename(path.rstrip("\\/"))))
            if movie is None:
                return [_result(ImportRejectionReason.UnknownMovie, "Unknown Movie")]
        return _process_folder(db, library, path, mode, movie, item)
    if disk.file_exists(path):
        if movie is None:
            movie = ParsingService(library).get_movie(os.path.splitext(os.path.basename(path))[0])
            if movie is None:
                return [_result(ImportRejectionReason.UnknownMovie, f"Unknown Movie for file: {os.path.basename(path)}", path)]
        return _process_file(db, library, path, mode, movie, item)
    log.error("Import failed, path does not exist or is not accessible by Mastarr: %s. Ensure the path exists and the user running Mastarr has access to it", path)
    return []


def _cleaned_folder_name(folder: str) -> str:
    return folder.replace("_UNPACK_", "").replace("_FAILED_", "")


def _process_folder(db: Session, library: MovieLibrary, path: str, mode: ImportMode, movie: Movie, item: Any) -> list[ImportResult]:
    if any(path_equals(p, path) for (p,) in db.query(MovieRow.path)):
        log.warning("Unable to process folder that is mapped to an existing movie")
        return [_result(ImportRejectionReason.MovieFolder, "Import path is mapped to a movie folder")]
    unsafe = _unsafe(db, path, item)
    if unsafe is not None:
        return [unsafe]
    folder_info = movie_parser.parse_movie_title(_cleaned_folder_name(os.path.basename(path.rstrip("\\/"))))
    video_files = filter_paths(path, get_video_files(path))
    context = import_context(db)
    decisions = ImportDecisionMaker(context).get_import_decisions(video_files, movie, item, folder_info, True)
    results = importer.import_decisions(db, importer.options(db, file_name_builder(db)), decisions, True, item, mode)
    if mode == ImportMode.AUTO:
        mode = ImportMode.MOVE if item is None or item.can_move_files else ImportMode.COPY
    if mode == ImportMode.MOVE and any(r.result == ImportResultType.Imported for r in results) and _should_delete_folder(path, movie):
        try:
            disk.delete_folder(path, True)
        except OSError:
            log.warning("Unable to delete folder after importing: %s", path, exc_info=True)
    elif not results:
        issue = _check_empty_result_for_issue(path)
        if issue is not None:
            results.append(issue)
    return results


def _unsafe(db: Session, path: str, item: Any) -> ImportResult | None:
    """Mastarr's bad release detection for a completed download: executables, shortcuts, password-protected archives."""
    if item is None or not settings.get(db, MediaManagementSettings).reject_unsafe_downloads:
        return None
    rejection = inspection.check_download(path)
    return _result(rejection.reason, rejection.message) if rejection is not None else None


def _should_delete_folder(path: str, movie: Movie) -> bool:
    try:
        for video in get_video_files(path):
            if movie_parser.parse_movie_title(os.path.basename(video)) is None:
                log.warning("Unable to parse file on import: [%s]", video)
                return False
            if is_sample(movie.metadata, video) != DetectSampleResult.Sample:
                log.warning("Non-sample file detected: [%s]", video)
                return False
        rars = [f for f in disk.get_files(path, True) if f.lower().endswith(".rar")]
        if any(disk.get_file_size(f) > 10 * 1024 * 1024 for f in rars):
            log.warning("RAR file detected, will require manual cleanup")
            return False
        return True
    except OSError:
        return False


def _process_file(db: Session, library: MovieLibrary, path: str, mode: ImportMode, movie: Movie, item: Any) -> list[ImportResult]:
    name = os.path.basename(path)
    extension = os.path.splitext(name)[1].lower()
    if os.path.splitext(name)[0].startswith("._"):
        return [_result(ImportRejectionReason.InvalidFilePath, "Invalid video file, filename starts with '._'", path)]
    if extension in DANGEROUS_EXTENSIONS:
        return [_result(ImportRejectionReason.DangerousFile, f"Caution: Found potentially dangerous file with extension: {extension}", path)]
    if extension in EXECUTABLE_EXTENSIONS:
        return [_result(ImportRejectionReason.ExecutableFile, f"Caution: Found executable file with extension: '{extension}'", path)]
    if not extension or not is_video_file(path):
        return [_result(ImportRejectionReason.UnsupportedExtension, f"Invalid video file, unsupported extension: '{extension}'", path)]
    context = import_context(db)
    decisions = ImportDecisionMaker(context).get_import_decisions([path], movie, item, None, True)
    return importer.import_decisions(db, importer.options(db, file_name_builder(db)), decisions, True, item, mode)


def _check_empty_result_for_issue(folder: str) -> ImportResult | None:
    files = disk.get_files(folder, True)
    extensions = {os.path.splitext(f)[1].lower() for f in files}
    if extensions & DANGEROUS_EXTENSIONS:
        return _result(ImportRejectionReason.DangerousFile, "Caution: Found potentially dangerous file")
    if extensions & EXECUTABLE_EXTENSIONS:
        return _result(ImportRejectionReason.ExecutableFile, "Caution: Found executable file")
    if extensions & ARCHIVE_EXTENSIONS:
        return _result(ImportRejectionReason.ArchiveFile, "Found archive file, might need to be extracted")
    return None


# -- DiskScanService.Scan ---------------------------------------------------------------------------------------------


def scan_movie(db: Session, movie_id: int) -> None:
    """DiskScanService.Scan: drop files missing from disk, import new ones found in the movie folder."""
    library = MovieLibrary(db)
    movie = library.get(movie_id)
    if movie is None:
        return
    media = settings.get(db, MediaManagementSettings)
    root_folder = rootfolders.best_root_folder_path(db, movie.path)
    outage = offline.drive_down(movie.path)
    if outage is not None and outage.kind != "missing":
        log.warning("Not scanning %s: %s. Rescan will not update movies as a failsafe.", movie.title, outage)
        return
    if not disk.folder_exists(movie.path):
        if not offline.missing(movie.path):
            log.warning("Movie folder (%s) can't be read. Rescan will not update the movie as a failsafe.", movie.path)
            return
        if not disk.folder_exists(root_folder):
            log.warning("Movie's root folder (%s) doesn't exist.", root_folder)
            return
        if not disk.get_directories(root_folder) and not disk.get_files(root_folder, False):
            log.warning("Movie's root folder (%s) is empty. Rescan will not update movies as a failsafe.", root_folder)
            return
        if media.create_empty_movie_folders and not media.delete_empty_folders:
            disk.create_folder(movie.path)
        _clean_media_files(db, movie, [])
        return
    files = filter_paths(movie.path, get_video_files(movie.path))
    _clean_media_files(db, movie, files)
    # Commit what the cleanup removed, so deciding about the files on disk happens outside a write transaction
    # (SQLite has one writer; a scan must not keep everyone else waiting while it checks files over the network).
    db.commit()
    movie = library.get(movie_id)
    assert movie is not None
    rows = db.query(MovieFileRow).filter_by(movie_id=movie.id).all()
    existing = [r.relative_path for r in rows]
    sizes = {r.id: disk.file_size_if_exists(os.path.join(movie.path, r.relative_path)) for r in rows}
    decisions = ImportDecisionMaker(import_context(db)).get_import_decisions(files, movie, None, None, False, existing_files=existing)
    importer.import_decisions(db, importer.options(db, file_name_builder(db)), decisions, False)
    for row in db.query(MovieFileRow).filter_by(movie_id=movie.id).all():
        size = sizes.get(row.id)
        if size is not None and size != row.size:
            row.size = size
            # read again by the media info job (Radarr reads it here; this is inside the scan's write transaction)
            row.media_info = None
    if media.delete_empty_folders and disk.is_folder_empty(movie.path):
        disk.delete_folder(movie.path, True)
    db.flush()
    library_hooks.scanned(db, "movie", movie.id)
    log.info("Completed scanning disk for %s", movie.title)


def _clean_media_files(db: Session, movie: Movie, files_on_disk: list[str]) -> None:
    """MediaFileTableCleanupService.Clean (+ unmonitor when deleted movies should be unmonitored)."""
    media = settings.get(db, MediaManagementSettings)
    on_disk = {path_key(f) for f in files_on_disk}
    for row in db.query(MovieFileRow).filter_by(movie_id=movie.id).all():
        path = os.path.join(movie.path, row.relative_path)
        if path_key(path) not in on_disk:
            log.debug("File [%s] no longer exists on disk, removing from db", path)
            importer.delete_file_row(db, row, "missingFromDisk")
            if media.auto_unmonitor_previously_downloaded_movies:
                movie_row = db.get(MovieRow, movie.id)
                if movie_row is not None:
                    movie_row.monitored = False
