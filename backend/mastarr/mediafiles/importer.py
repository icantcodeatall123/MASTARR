"""Importing approved files into the library.

Ported from Radarr src/NzbDrone.Core/MediaFiles/{MovieImport/ImportApprovedMovie,UpgradeMediaFileService,
MovieFileMovingService,MediaFileDeletionService}.cs, Extras/{ExtraService,Subtitles/SubtitleService}.cs and
History/HistoryService.Handle(MovieFileImportedEvent/MovieFileDeletedEvent).
Files from a download are hardlinked or copied while the download client still needs them (CanMoveFiles false),
so nothing that is seeding is ever moved.
TODO(ref): the recycle bin is deferred (replaced files are deleted), file dates and permissions aren't changed.
"""

from __future__ import annotations

import functools
import logging
import os
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history, library_hooks, offline, settings
from mastarr.core import disk
from mastarr.core.disk import TransferMode
from mastarr.core.paths import get_relative_path, is_parent_path
from mastarr.db import utcnow
from mastarr.decisions.movie.models import Movie, MovieFile
from mastarr.decisions.profile import QualityModelComparer
from mastarr.mediafiles.models import ImportDecision, ImportMode, ImportResult, LocalMovie, is_sample, DetectSampleResult
from mastarr.models import HistoryEventType, HistoryRow, MovieFileRow, MovieRow, SubtitleFileRow
from mastarr.movies import rootfolders
from mastarr.organizer.naming import FileNameBuilder
from mastarr.parser.movie import language_parser
from mastarr.parser.movie.languages import IsoLanguages, Language
from mastarr.parser.movie import parser as movie_parser
from mastarr.realtime import broker
from mastarr.settings.sections import MediaManagementSettings

log = logging.getLogger(__name__)

SUBTITLE_EXTENSIONS = {".aqt", ".ass", ".idx", ".jss", ".psb", ".rt", ".smi", ".srt", ".ssa", ".sub", ".sup", ".txt", ".utf", ".utf8", ".utf-8", ".vtt"}


class RootFolderNotFoundError(Exception):
    pass


@dataclass
class ImportOptions:
    media: MediaManagementSettings
    builder: FileNameBuilder


def options(db: Session, builder: FileNameBuilder) -> ImportOptions:
    return ImportOptions(settings.get(db, MediaManagementSettings), builder)


# -- movie file rows ----------------------------------------------------------------------------------------------


def add_file_row(db: Session, movie_file: MovieFile) -> MovieFileRow:
    row = MovieFileRow(
        movie_id=movie_file.movie_id,
        relative_path=movie_file.relative_path or "",
        size=movie_file.size,
        date_added=movie_file.date_added,
        original_file_path=movie_file.original_file_path,
        scene_name=movie_file.scene_name,
        release_group=movie_file.release_group,
        quality=movie_file.quality.to_dict(),
        indexer_flags=movie_file.indexer_flags,
        edition=movie_file.edition,
        languages=[lang.id for lang in movie_file.languages],
        media_info=movie_file.media_info,
    )
    db.add(row)
    db.flush()
    movie_file.id = row.id
    movie = db.get(MovieRow, movie_file.movie_id)
    if movie is not None:
        movie.movie_file_id = row.id
    db.flush()
    return row


def delete_file_row(db: Session, row: MovieFileRow, reason: str, movie: Movie | None = None) -> None:
    """MediaFileService.Delete + HistoryService.Handle(MovieFileDeletedEvent)."""
    movie_row = db.get(MovieRow, row.movie_id)
    if movie_row is not None and movie_row.movie_file_id == row.id:
        movie_row.movie_file_id = 0
    quality = row.quality
    source = row.scene_name or os.path.splitext(os.path.basename(row.relative_path))[0]
    db.delete(row)
    db.flush()
    if reason != "noLinkedEpisodes":
        history.record(db, HistoryEventType.DELETED, source, media_type="movie", quality=quality, movie_id=row.movie_id, data={"reason": reason})


def delete_movie_file(db: Session, movie: Movie, row: MovieFileRow, reason: str = "manual", from_disk: bool = True, recycle: Any = None) -> Any:
    """MediaFileDeletionService.DeleteMovieFile. `recycle` (a recyclebin.Origin): to the Recycle Bin with its subtitles
    instead of deleted for good; returns the bin entry."""
    path = os.path.join(movie.path, row.relative_path)
    subtitles = db.query(SubtitleFileRow).filter_by(movie_file_id=row.id).all()
    entry = None
    if from_disk and recycle is not None:
        from mastarr import recyclebin

        entry = recyclebin.discard(db, [path, *(os.path.join(movie.path, s.relative_path) for s in subtitles)], recycle)
    elif from_disk:
        if disk.file_exists(path):
            log.info("Deleting movie file: %s", path)
            disk.delete_file(path)
        for sub in subtitles:
            sub_path = os.path.join(movie.path, sub.relative_path)
            if disk.file_exists(sub_path):
                disk.delete_file(sub_path)
    for sub in subtitles:
        db.delete(sub)
    delete_file_row(db, row, reason, movie)
    return entry


# -- ImportApprovedMovie ------------------------------------------------------------------------------------------


def import_decisions(
    db: Session, opts: ImportOptions, decisions: list[ImportDecision], new_download: bool, item: Any = None, mode: ImportMode = ImportMode.AUTO
) -> list[ImportResult]:
    approved = [d for d in decisions if d.approved and d.local_movie is not None and d.local_movie.movie is not None]
    by_movie: dict[int, list[ImportDecision]] = {}
    for decision in approved:
        by_movie.setdefault(decision.local_movie.movie.id, []).append(decision)  # type: ignore[union-attr]
    qualified: list[ImportDecision] = []
    for group in by_movie.values():
        comparer = QualityModelComparer(group[0].local_movie.movie.quality_profile)  # type: ignore[union-attr]

        def order(a: ImportDecision, b: ImportDecision, c: QualityModelComparer = comparer) -> int:
            qa, qb = a.local_movie.quality, b.local_movie.quality  # type: ignore[union-attr]
            return c.compare(qa, qb) or (a.local_movie.size > b.local_movie.size) - (a.local_movie.size < b.local_movie.size)  # type: ignore[union-attr]

        qualified += sorted(group, key=functools.cmp_to_key(order), reverse=True)

    results: list[ImportResult] = []
    imported_movie_ids: set[int] = set()
    for decision in sorted(qualified, key=lambda d: d.local_movie.size, reverse=True):  # type: ignore[union-attr]
        local = decision.local_movie
        assert local is not None and local.movie is not None
        if new_download:
            # Each file is its own transaction: copying a file must not keep SQLite's write lock (taken by an earlier
            # file's rows) from everyone else.
            db.commit()
        if local.movie.id in imported_movie_ids:
            results.append(ImportResult(decision, ["Movie has already been imported"]))
            continue
        outage = offline.drive_down(local.movie.path)
        if outage is not None and outage.kind in ("disconnected", "unreadable"):
            results.append(ImportResult(decision, [f"Failed to import movie, {outage}"]))
            continue
        try:
            movie_file = MovieFile(
                movie_id=local.movie.id,
                date_added=utcnow(),
                path=local.path,
                size=disk.get_file_size(local.path),
                quality=local.quality,
                languages=list(local.languages),
                release_group=local.release_group,
                edition=local.edition,
                indexer_flags=_indexer_flags(db, item) if item is not None else local.indexer_flags,
                media_info=local.media_info,
            )
            copy_only = {ImportMode.MOVE: False, ImportMode.COPY: True}.get(mode, item is not None and not item.can_move_files)
            if new_download:
                movie_file.scene_name = local.scene_name
                movie_file.original_file_path = _original_file_path(item, local)
                existing = local.movie.movie_file
                previous_quality = existing.quality.to_dict() if existing is not None and local.movie.movie_file_id > 0 else None
                upgraded, used = _upgrade_movie_file(db, opts, movie_file, local, copy_only)
                if item is not None and used == TransferMode.COPY:
                    item.imported_by_copy = True
            else:
                movie_file.relative_path = get_relative_path(local.movie.path, local.path)
                for previous in db.query(MovieFileRow).filter_by(movie_id=local.movie.id, relative_path=movie_file.relative_path).all():
                    delete_file_row(db, previous, "manualOverride")
            add_file_row(db, movie_file)
            imported_movie_ids.add(local.movie.id)
            results.append(ImportResult(decision))
            local.movie.movie_file = movie_file
            local.movie.movie_file_id = movie_file.id
            if new_download:
                _import_extra_files(db, opts, local, movie_file, copy_only)
                _record_imported(db, local, movie_file, item, upgraded, previous_quality if upgraded else None)
                library_hooks.imported(db, "movie", local.movie.id, local.movie.path)
        except RootFolderNotFoundError as e:
            log.warning("Couldn't import movie %s: %s", local, e)
            results.append(ImportResult(decision, ["Failed to import movie, Root folder missing."]))
        except disk.DiskTransferError as e:
            log.warning("Couldn't import movie %s: %s", local, e)
            message = "Failed to import movie, Destination already exists." if "already exists" in str(e) else "Failed to import movie"
            results.append(ImportResult(decision, [message]))
        except Exception:  # noqa: BLE001
            log.exception("Couldn't import movie %s", local)
            results.append(ImportResult(decision, ["Failed to import movie"]))
    for movie_id in imported_movie_ids:
        broker.publish("movie.updated", {"id": movie_id}, audience="admin")
    results += [ImportResult(d, [r.message for r in d.rejections]) for d in decisions if not d.approved]
    return results


def _indexer_flags(db: Session, item: Any) -> int:
    grab = (
        db.query(HistoryRow)
        .filter(HistoryRow.download_id == item.download_id, HistoryRow.event_type == HistoryEventType.GRABBED)
        .order_by(HistoryRow.date.desc())
        .first()
    )
    try:
        return int((grab.data or {}).get("indexer_flags") or 0) if grab is not None else 0
    except (TypeError, ValueError):
        return 0


def _original_file_path(item: Any, local: LocalMovie) -> str:
    """ImportApprovedMovie.GetOriginalFilePath."""
    path = local.path
    if item is not None and not item.output_path.is_empty:
        output_directory = str(item.output_path.directory)
        if is_parent_path(output_directory, path):
            return get_relative_path(output_directory, path)
    parent = os.path.dirname(path)
    grandparent = os.path.dirname(parent)
    if grandparent and grandparent != parent:
        return get_relative_path(grandparent, path) if is_parent_path(grandparent, path) else os.path.basename(path)
    return os.path.basename(path)


def _upgrade_movie_file(db: Session, opts: ImportOptions, movie_file: MovieFile, local: LocalMovie, copy_only: bool) -> tuple[bool, TransferMode]:
    """UpgradeMediaFileService.UpgradeMovieFile + MovieFileMovingService.{Move,Copy}MovieFile. Whether a file was
    replaced (Radarr's MovieFileMoveResult.OldFiles), and how the file got there."""
    movie = local.movie
    assert movie is not None
    existing = db.get(MovieFileRow, movie.movie_file_id) if movie.movie_file_id > 0 else None
    root_folder = rootfolders.best_root_folder_path(db, movie.path)
    if existing is not None and not disk.folder_exists(root_folder):
        raise RootFolderNotFoundError(f"Root folder '{root_folder}' was not found.")
    if existing is not None:
        existing_path = os.path.join(movie.path, existing.relative_path)
        if disk.file_exists(existing_path):
            log.info("Deleting replaced movie file %s", existing_path)
            disk.delete_file(existing_path)
        else:
            log.warning("Existing movie file missing from disk: %s", existing_path)
        for sub in db.query(SubtitleFileRow).filter_by(movie_file_id=existing.id).all():
            sub_path = os.path.join(movie.path, sub.relative_path)
            if disk.file_exists(sub_path):
                disk.delete_file(sub_path)
            db.delete(sub)
        delete_file_row(db, existing, "upgrade")
        movie.movie_file, movie.movie_file_id = None, 0
    new_name = opts.builder.build_file_name(movie, movie_file, local.custom_formats)
    target = FileNameBuilder.build_file_path(movie, new_name, os.path.splitext(local.path)[1])
    _ensure_movie_folder(db, movie, target)
    if copy_only:
        mode = TransferMode.HARDLINK_OR_COPY if opts.media.copy_using_hardlinks else TransferMode.COPY
    else:
        mode = TransferMode.MOVE
    movie_file.relative_path = get_relative_path(movie.path, target)
    used = disk.transfer_file(local.path, target, mode)
    log.info("Imported %s to %s (%s)", local.path, target, used.value)
    movie_file.path = target
    return existing is not None, used


def _ensure_movie_folder(db: Session, movie: Movie, file_path: str) -> None:
    root_folder = rootfolders.best_root_folder_path(db, movie.path)
    if not root_folder or not root_folder.strip():
        raise RootFolderNotFoundError(f"Root folder was not found, '{movie.path}' is not a subdirectory of a defined root folder.")
    if not disk.folder_exists(root_folder):
        raise RootFolderNotFoundError(f"Root folder '{root_folder}' was not found.")
    disk.create_folder(os.path.dirname(file_path))


def _record_imported(db: Session, local: LocalMovie, movie_file: MovieFile, item: Any, upgrade: bool = False, previous_quality: dict[str, Any] | None = None) -> None:
    """HistoryService.Handle(MovieFileImportedEvent): DownloadFolderImported for new downloads. Mastarr adds the quality
    an upgrade replaced (the Glow Up celebration and badge)."""
    assert local.movie is not None
    download_id = item.download_id if item is not None else None
    source_title = local.scene_name or (item.title if item is not None else None) or os.path.splitext(os.path.basename(local.path))[0]
    history.record(
        db,
        HistoryEventType.IMPORTED,
        source_title,
        media_type="movie",
        quality=movie_file.quality.to_dict(),
        download_id=download_id,
        movie_id=local.movie.id,
        data={
            # Radarr's FileImportedPath/DroppedPath/ImportedPath/DownloadClient/DownloadClientName/ReleaseGroup/CustomFormatScore/Size
            "dropped_path": local.path,
            "imported_path": os.path.join(local.movie.path, movie_file.relative_path or ""),
            "download_client": item.download_client_info.type if item is not None and item.download_client_info else None,
            "download_client_name": item.download_client_info.name if item is not None and item.download_client_info else None,
            "release_group": local.release_group,
            "custom_format_score": local.custom_format_score,
            "size": movie_file.size,
            "upgrade": upgrade,
            "previous_quality": previous_quality,
        },
    )


# -- extra files (subtitles) --------------------------------------------------------------------------------------


def _import_extra_files(db: Session, opts: ImportOptions, local: LocalMovie, movie_file: MovieFile, copy_only: bool) -> None:
    """ExtraService.ImportExtraFiles with SubtitleService.ImportFiles (the only extra file type Mastarr keeps)."""
    if not opts.media.import_extra_files:
        return
    wanted = {"." + e.strip(" .").lower() for e in opts.media.extra_file_extensions.split(",") if e.strip(" .")}
    source_folder = os.path.dirname(local.path)
    files = disk.get_files(source_folder, local.folder_movie_info is not None)
    candidates = [f for f in files if os.path.splitext(f)[1].lower() in wanted and os.path.splitext(f)[1].lower() in SUBTITLE_EXTENSIONS]
    source_name = os.path.splitext(os.path.basename(local.path))[0]
    matching = []
    for file in candidates:
        if os.path.splitext(os.path.basename(file))[0].lower().startswith(source_name.lower()):
            matching.append(file)
            continue
        info = movie_parser.parse_movie_path(file)
        file_info = local.file_movie_info
        if info is not None and file_info is not None and info.movie_title == file_info.movie_title and info.year == file_info.year:
            matching.append(file)
    if not matching and candidates:
        # Use any subtitle if the folder holds a single non-sample video
        videos = [f for f in disk.get_files(source_folder, True) if os.path.splitext(f)[1].lower() in _video_extensions()]
        if len(videos) <= 2:
            assert local.movie is not None
            videos = [v for v in videos if is_sample(local.movie.metadata, v) != DetectSampleResult.Sample]
            if len(videos) == 1:
                matching = candidates
                log.warning("Imported any available subtitle file for movie: %s", local)
    groups: dict[str, list[tuple[str, Any, list[str]]]] = {}
    for file in matching:
        language = language_parser.parse_subtitle_language(file)
        tags = language_parser.parse_language_tags(file)
        key = f"{getattr(language, 'id', 0)}{''.join(sorted(tags))}{os.path.splitext(file)[1].lower()}"
        groups.setdefault(key, []).append((file, language, tags))
    for group in groups.values():
        for copy, (file, language, tags) in enumerate(group, start=1):
            suffix = _subtitle_suffix(language, copy, tags, len(group) > 1)
            target_name = os.path.splitext(movie_file.relative_path or "")[0] + suffix + os.path.splitext(file)[1].lower()
            assert local.movie is not None
            target = os.path.join(local.movie.path, target_name)
            try:
                disk.transfer_file(file, target, TransferMode.COPY if copy_only else TransferMode.MOVE, overwrite=True)
                db.add(
                    SubtitleFileRow(
                        movie_id=local.movie.id,
                        movie_file_id=movie_file.id,
                        relative_path=target_name,
                        extension=os.path.splitext(file)[1].lower(),
                        language=getattr(language, "id", 0),
                        language_tags=tags,
                    )
                )
            except OSError:
                log.warning("Failed to import subtitle file: %s", file, exc_info=True)
    db.flush()


def _video_extensions() -> set[str]:
    from mastarr.parser.movie.qualities import MEDIA_FILE_EXTENSIONS

    return set(MEDIA_FILE_EXTENSIONS)


def _subtitle_suffix(language: Any, copy: int, tags: list[str], multiple_copies: bool) -> str:
    """SubtitleService.GetSuffix: .{copy}.{two letter language code}.{tags}."""
    suffix = f".{copy}" if multiple_copies else ""
    iso = IsoLanguages.get(language) if language is not None and language != Language.Unknown else None
    if iso is not None:
        suffix += "." + iso.two_letter_code
    if tags:
        suffix += "." + ".".join(tags)
    return suffix
