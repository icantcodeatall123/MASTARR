"""Episode files: importing approved files, processing downloaded folders, disk scans and renaming.

Ported from Sonarr src/NzbDrone.Core/MediaFiles/{EpisodeImport/ImportApprovedEpisodes,UpgradeMediaFileService,
EpisodeFileMovingService,MediaFileDeletionService,DownloadedEpisodesImportService,DiskScanService,RenameEpisodeFileService,
MediaFileTableCleanupService}.cs, Extras/Subtitles/SubtitleService.cs and History/HistoryService (one row per episode).
As for movies, files from a download are hardlinked or copied while the client still needs them; nothing seeding moves.
TODO(ref): recycle bin (deferred), file dates and permissions.
"""

from __future__ import annotations

import functools
import logging
import os
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr.mediafiles import inspection
from mastarr import history, library_hooks, offline, settings
from mastarr.core import disk
from mastarr.core.disk import TransferMode
from mastarr.core.paths import get_relative_path, is_parent_path, path_equals, path_key
from mastarr.db import utcnow
from mastarr.decisions import service as decisions_service
from mastarr.decisions.core import ProperDownloadTypes
from mastarr.decisions.profile import QualityModelComparer
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import EpisodeFile, EpisodeHistory, Series
from mastarr.mediafiles import mediainfo
from mastarr.mediafiles.importer import SUBTITLE_EXTENSIONS, _subtitle_suffix
from mastarr.mediafiles.models import (
    ARCHIVE_EXTENSIONS,
    DANGEROUS_EXTENSIONS,
    EXECUTABLE_EXTENSIONS,
    DetectSampleResult,
    ImportDecision,
    ImportMode,
    ImportRejection,
    ImportRejectionReason,
    ImportResult,
    ImportResultType,
    is_video_file,
)
from mastarr.mediafiles.service import _HISTORY_TYPES, filter_paths, get_video_files
from mastarr.models import EpisodeFileRow, EpisodeRow, HistoryEventType, HistoryRow, SeriesRow, SubtitleFileRow
from mastarr.movies import rootfolders
from mastarr.parser.tv import language_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.qualities import QualityModel
from mastarr.realtime import broker
from mastarr.settings.sections import MediaManagementSettings
from mastarr.tv import service as tv_service
from mastarr.tv.imports import EpisodeImportDecisionMaker, GrabbedEpisodes, LocalEpisode, TvImportContext, sample_check
from mastarr.tv.library import SeriesLibrary, file_from_row
from mastarr.tv.parsing import ParsingService

log = logging.getLogger(__name__)


class RootFolderNotFoundError(Exception):
    pass


# -- history and context ------------------------------------------------------------------------------------------


def to_episode_history(row: HistoryRow) -> EpisodeHistory:
    from mastarr.decisions.movie.models import MovieHistoryEventType

    return EpisodeHistory(
        event_type=_HISTORY_TYPES.get(row.event_type, MovieHistoryEventType.Unknown),
        quality=QualityModel.from_dict(row.quality) if row.quality else QualityModel(),
        date=row.date,
        download_id=row.download_id,
        source_title=row.source_title,
        data={k: str(v) for k, v in (row.data or {}).items() if v is not None},
        episode_id=row.episode_id or 0,
    )


def history_for_episode(db: Session, episode_id: int) -> list[EpisodeHistory]:
    rows = db.query(HistoryRow).filter_by(episode_id=episode_id).order_by(HistoryRow.date.desc(), HistoryRow.id.desc()).all()
    return [to_episode_history(r) for r in rows]


def grabs_for_download(db: Session, download_id: str) -> list[GrabbedEpisodes]:
    rows = db.query(HistoryRow).filter_by(download_id=download_id, event_type=HistoryEventType.GRABBED).order_by(HistoryRow.date.desc()).all()
    if not rows:
        return []
    first = rows[0]
    return [GrabbedEpisodes(first.source_title, (first.data or {}).get("indexer") or "", int((first.data or {}).get("size") or 0), sorted({r.episode_id for r in rows if r.episode_id}))]


def decision_context(db: Session, library: SeriesLibrary) -> SeriesDecisionContext:
    base = decisions_service.context_for(db, "tv")
    return SeriesDecisionContext(
        config=base.config,
        formats=library.formats(),
        quality_sizes=base.quality_sizes,
        indexers=base.indexers,
        blocked_indexers=base.blocked_indexers,
        history_for_episode=lambda episode_id: history_for_episode(db, episode_id),
        episodes_in_file=library.episodes_in_file,
        episodes_in_season=library.episodes_in_season,
    )


def import_context(db: Session, library: SeriesLibrary) -> TvImportContext:
    media = settings.get(db, MediaManagementSettings)
    naming = tv_service.naming_config(db)
    # FileNameBuilder.RequiresEpisodeTitle (EpisodeTitleRequiredType.Always, Sonarr's default)
    requires_title = naming.rename_episodes and regex.search(r"\{Episode[- ._](?:Clean)?Title", naming.standard_episode_format + naming.daily_episode_format, regex.IGNORECASE) is not None
    return TvImportContext(
        decision_context=decision_context(db, library),
        parsing=ParsingService(library),
        history_for_episode=lambda episode_id: history_for_episode(db, episode_id),
        grabs_for_download=lambda download_id: grabs_for_download(db, download_id),
        episodes_in_file=library.episodes_in_file,
        skip_free_space_check=media.skip_free_space_check_when_importing,
        minimum_free_space_mb=media.minimum_free_space_when_importing,
        download_propers_and_repacks=ProperDownloadTypes(media.download_propers_and_repacks),
        episode_title_required=requires_title,
        read_media_info=mediainfo.read if media.analyse_video_files else (lambda path: None),
        reject_runtime_mismatch=media.reject_runtime_mismatch,
        reject_missing_audio_language=media.reject_missing_audio_language,
        foreign_audio=media.foreign_audio,
        audio_languages=list(media.audio_languages),
    )


# -- episode file rows ----------------------------------------------------------------------------------------------


def add_file_row(db: Session, episode_file: EpisodeFile, episode_ids: list[int]) -> EpisodeFileRow:
    row = EpisodeFileRow(
        series_id=episode_file.series_id,
        season_number=episode_file.season_number,
        relative_path=episode_file.relative_path or "",
        size=episode_file.size,
        date_added=episode_file.date_added,
        original_file_path=episode_file.original_file_path,
        scene_name=episode_file.scene_name,
        release_group=episode_file.release_group,
        quality=episode_file.quality.to_dict(),
        indexer_flags=episode_file.indexer_flags,
        languages=[lang.id for lang in episode_file.languages],
        media_info=episode_file.media_info,
    )
    db.add(row)
    db.flush()
    episode_file.id = row.id
    db.query(EpisodeRow).filter(EpisodeRow.id.in_(episode_ids)).update({"episode_file_id": row.id}, synchronize_session=False)
    db.flush()
    return row


def delete_file_row(db: Session, row: EpisodeFileRow, reason: str) -> None:
    """MediaFileService.Delete: unlink its episodes, record EpisodeFileDeleted per episode."""
    episodes = db.query(EpisodeRow).filter_by(episode_file_id=row.id).all()
    series_row = db.get(SeriesRow, row.series_id)
    for episode in episodes:
        episode.episode_file_id = 0
        if reason != "upgrade" and reason != "manualOverride":
            history.record(db, HistoryEventType.DELETED, row.scene_name or os.path.splitext(os.path.basename(row.relative_path))[0], media_type="tv", quality=row.quality, series_id=row.series_id, episode_id=episode.id, data={"reason": reason})
    for sub in db.query(SubtitleFileRow).filter_by(episode_file_id=row.id).all():
        db.delete(sub)
    db.delete(row)
    db.flush()
    if series_row is not None and reason == "missingFromDisk" and settings.get(db, MediaManagementSettings).auto_unmonitor_previously_downloaded_episodes:
        for episode in episodes:
            episode.monitored = False


def delete_episode_file(db: Session, row: EpisodeFileRow, reason: str = "manual", recycle: Any = None) -> Any:
    """MediaFileDeletionService.DeleteEpisodeFile: the file, its subtitles, then the row. `recycle` (a
    recyclebin.Origin): to the Recycle Bin instead of deleted for good; returns the bin entry."""
    series_row = db.get(SeriesRow, row.series_id)
    entry = None
    if series_row is not None:
        paths = [os.path.join(series_row.path, r) for r in [row.relative_path] + [s.relative_path for s in db.query(SubtitleFileRow).filter_by(episode_file_id=row.id)]]
        if recycle is not None:
            from mastarr import recyclebin

            entry = recyclebin.discard(db, paths, recycle)
        else:
            for path in paths:
                if disk.file_exists(path):
                    disk.delete_file(path)
    delete_file_row(db, row, reason)
    return entry


# -- ImportApprovedEpisodes -----------------------------------------------------------------------------------------


def import_decisions(db: Session, decisions: list[ImportDecision], new_download: bool, item: Any = None, mode: ImportMode = ImportMode.AUTO) -> list[ImportResult]:
    media = settings.get(db, MediaManagementSettings)
    builder = tv_service.file_name_builder(db)
    approved = [d for d in decisions if d.approved and d.local is not None and d.local.series is not None]
    by_series: dict[int, list[ImportDecision]] = {}
    for d in approved:
        by_series.setdefault(d.local.series.id, []).append(d)
    qualified: list[ImportDecision] = []
    for group in by_series.values():
        comparer = QualityModelComparer(group[0].local.series.quality_profile)

        def order(a: ImportDecision, b: ImportDecision, c: QualityModelComparer = comparer) -> int:
            return c.compare(a.local.quality, b.local.quality) or (a.local.size > b.local.size) - (a.local.size < b.local.size)

        qualified += sorted(group, key=functools.cmp_to_key(order), reverse=True)
    qualified.sort(key=lambda d: (min((e.episode_number for e in d.local.episodes), default=0), -len(d.local.episodes)))

    results: list[ImportResult] = []
    imported_ids: set[int] = set()
    changed: set[int] = set()
    for decision in qualified:
        local: LocalEpisode = decision.local
        assert local.series is not None
        if new_download:
            # Each file is its own transaction: copying the next file of a season pack must not keep SQLite's write
            # lock (taken by the previous file's rows) from everyone else.
            db.commit()
        ids = [e.id for e in local.episodes]
        if imported_ids & set(ids):
            results.append(ImportResult(decision, ["Episode has already been imported"]))
            continue
        outage = offline.drive_down(local.series.path)
        if outage is not None and outage.kind in ("disconnected", "unreadable"):
            results.append(ImportResult(decision, [f"Failed to import episode, {outage}"]))
            continue
        try:
            episode_file = EpisodeFile(
                series_id=local.series.id,
                season_number=local.season_number,
                date_added=utcnow(),
                path=local.path,
                size=disk.get_file_size(local.path),
                quality=local.quality,
                languages=list(local.languages),
                release_group=local.release_group,
                indexer_flags=_indexer_flags(db, item) if item is not None else local.indexer_flags,
                media_info=local.media_info,
            )
            copy_only = {ImportMode.MOVE: False, ImportMode.COPY: True}.get(mode, item is not None and not item.can_move_files)
            if new_download:
                episode_file.scene_name = local.scene_name
                episode_file.original_file_path = _original_file_path(item, local)
                previous_quality = _replaced_quality(db, local)
                upgraded, used = _upgrade_episode_file(db, media, builder, episode_file, local, copy_only)
                if item is not None and used == TransferMode.COPY:
                    item.imported_by_copy = True
            else:
                episode_file.relative_path = get_relative_path(local.series.path, local.path)
                for previous in db.query(EpisodeFileRow).filter_by(series_id=local.series.id, relative_path=episode_file.relative_path).all():
                    delete_file_row(db, previous, "manualOverride")
            add_file_row(db, episode_file, ids)
            imported_ids |= set(ids)
            results.append(ImportResult(decision))
            if new_download:
                _import_subtitles(db, media, local, episode_file, copy_only)
                _record_imported(db, local, episode_file, item, upgraded, previous_quality if upgraded else None)
                library_hooks.imported(db, "tv", local.series.id, local.series.path)
            changed.add(local.series.id)
        except RootFolderNotFoundError as e:
            log.warning("Couldn't import episode %s: %s", local, e)
            results.append(ImportResult(decision, ["Failed to import episode, Root folder missing."]))
        except disk.DiskTransferError as e:
            log.warning("Couldn't import episode %s: %s", local, e)
            results.append(ImportResult(decision, ["Failed to import episode, Destination already exists." if "already exists" in str(e) else "Failed to import episode"]))
        except Exception:  # noqa: BLE001
            log.exception("Couldn't import episode %s", local)
            results.append(ImportResult(decision, ["Failed to import episode"]))
    # one event per series, not per file: a disk scan of a long-running show imports hundreds
    for series_id in changed:
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    results += [ImportResult(d, [r.message for r in d.rejections]) for d in decisions if not d.approved]
    return results


def _indexer_flags(db: Session, item: Any) -> int:
    grab = db.query(HistoryRow).filter(HistoryRow.download_id == item.download_id, HistoryRow.event_type == HistoryEventType.GRABBED).order_by(HistoryRow.date.desc()).first()
    try:
        return int((grab.data or {}).get("indexer_flags") or 0) if grab is not None else 0
    except (TypeError, ValueError):
        return 0


def _original_file_path(item: Any, local: LocalEpisode) -> str:
    from mastarr.mediafiles.importer import _original_file_path as movie_original

    return movie_original(item, local)  # type: ignore[arg-type]  # same rule (output folder, else grandparent)


def _upgrade_episode_file(db: Session, media: MediaManagementSettings, builder: Any, episode_file: EpisodeFile, local: LocalEpisode, copy_only: bool) -> tuple[bool, TransferMode]:
    """UpgradeMediaFileService.UpgradeEpisodeFile + EpisodeFileMovingService.{Move,Copy}EpisodeFile. Whether files
    were replaced (Sonarr's EpisodeFileMoveResult.OldFiles), and how the file got there."""
    series = local.series
    assert series is not None
    root_folder = rootfolders.best_root_folder_path(db, series.path, "tv")
    existing_ids = {e.episode_file_id for e in local.episodes if e.episode_file_id}
    if existing_ids and not disk.folder_exists(root_folder):
        raise RootFolderNotFoundError(f"Root folder '{root_folder}' was not found.")
    replaced = db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(existing_ids)).all()
    for row in replaced:
        log.info("Deleting replaced episode file %s", row.relative_path)
        delete_episode_file(db, row, "upgrade")
    target = builder.build_file_path(local.episodes, series, episode_file, os.path.splitext(local.path)[1], local.custom_formats)
    if not root_folder or not disk.folder_exists(root_folder):
        raise RootFolderNotFoundError(f"Root folder '{root_folder}' was not found.")
    disk.create_folder(os.path.dirname(target))
    mode = (TransferMode.HARDLINK_OR_COPY if media.copy_using_hardlinks else TransferMode.COPY) if copy_only else TransferMode.MOVE
    episode_file.relative_path = get_relative_path(series.path, target)
    used = disk.transfer_file(local.path, target, mode)
    log.info("Imported %s to %s (%s)", local.path, target, used.value)
    episode_file.path = target
    return bool(replaced), used


def _replaced_quality(db: Session, local: LocalEpisode) -> dict[str, Any] | None:
    """The quality of the file an upgrade replaces (Mastarr: the Glow Up celebration and badge)."""
    ids = [e.episode_file_id for e in local.episodes if e.episode_file_id]
    if not ids:
        return None
    row = db.query(EpisodeFileRow.quality).filter(EpisodeFileRow.id.in_(ids)).first()
    return row[0] if row is not None else None


def _record_imported(db: Session, local: LocalEpisode, episode_file: EpisodeFile, item: Any, upgrade: bool = False, previous_quality: dict[str, Any] | None = None) -> None:
    """HistoryService.Handle(EpisodeImportedEvent): DownloadFolderImported per episode."""
    assert local.series is not None
    source_title = local.scene_name or (item.title if item is not None else None) or os.path.splitext(os.path.basename(local.path))[0]
    for episode in local.episodes:
        history.record(
            db,
            HistoryEventType.IMPORTED,
            source_title,
            media_type="tv",
            quality=episode_file.quality.to_dict(),
            download_id=item.download_id if item is not None else None,
            series_id=local.series.id,
            episode_id=episode.id,
            data={
                "dropped_path": local.path,
                "imported_path": os.path.join(local.series.path, episode_file.relative_path or ""),
                "download_client": item.download_client_info.type if item is not None and item.download_client_info else None,
                "download_client_name": item.download_client_info.name if item is not None and item.download_client_info else None,
                "release_group": local.release_group,
                "custom_format_score": local.custom_format_score,
                "size": episode_file.size,
                "upgrade": upgrade,
                "previous_quality": previous_quality,
            },
        )


def _import_subtitles(db: Session, media: MediaManagementSettings, local: LocalEpisode, episode_file: EpisodeFile, copy_only: bool) -> None:
    """SubtitleService.ImportFiles: subtitles named after the video (or matching season and episode) come along."""
    if not media.import_extra_files or local.series is None:
        return
    wanted = {"." + e.strip(" .").lower() for e in media.extra_file_extensions.split(",") if e.strip(" .")} & SUBTITLE_EXTENSIONS
    source_folder = os.path.dirname(local.path)
    candidates = [f for f in disk.get_files(source_folder, local.folder_episode_info is not None) if os.path.splitext(f)[1].lower() in wanted]
    source_name = os.path.splitext(os.path.basename(local.path))[0].lower()
    numbers = {(e.season_number, e.episode_number) for e in local.episodes}
    matching = []
    for file in candidates:
        if os.path.splitext(os.path.basename(file))[0].lower().startswith(source_name):
            matching.append(file)
            continue
        info = tv_parser.parse_path(file)
        if info is not None and {(info.season_number, n) for n in info.episode_numbers} == numbers:
            matching.append(file)
    groups: dict[str, list[tuple[str, Any, list[str]]]] = {}
    for file in matching:
        language = language_parser.parse_subtitle_language(file)
        tags = language_parser.parse_language_tags(file)
        groups.setdefault(f"{getattr(language, 'id', 0)}{''.join(sorted(tags))}{os.path.splitext(file)[1].lower()}", []).append((file, language, tags))
    for group in groups.values():
        for copy, (file, language, tags) in enumerate(group, start=1):
            relative = os.path.splitext(episode_file.relative_path or "")[0] + _subtitle_suffix(language, copy, tags, len(group) > 1) + os.path.splitext(file)[1].lower()
            try:
                disk.transfer_file(file, os.path.join(local.series.path, relative), TransferMode.COPY if copy_only else TransferMode.MOVE, overwrite=True)
                db.add(
                    SubtitleFileRow(
                        series_id=local.series.id,
                        episode_file_id=episode_file.id,
                        season_number=episode_file.season_number,
                        relative_path=relative,
                        extension=os.path.splitext(file)[1].lower(),
                        language=getattr(language, "id", 0),
                        language_tags=tags,
                    )
                )
            except OSError:
                log.warning("Failed to import subtitle file: %s", file, exc_info=True)
    db.flush()


# -- DownloadedEpisodesImportService --------------------------------------------------------------------------------


def _result(reason: ImportRejectionReason, message: str, path: str | None = None) -> ImportResult:
    return ImportResult(ImportDecision(LocalEpisode(path=path) if path else None, [ImportRejection(reason, message)]), [message])  # type: ignore[arg-type]


def process_path(db: Session, path: str, mode: ImportMode = ImportMode.AUTO, series: Series | None = None, item: Any = None) -> list[ImportResult]:
    library = SeriesLibrary(db)
    parsing = ParsingService(library)
    if disk.folder_exists(path):
        folder = os.path.basename(path.rstrip("\\/")).replace("_UNPACK_", "").replace("_FAILED_", "")
        series = series or parsing.get_series(folder)
        if series is None:
            return [_result(ImportRejectionReason.UnknownSeries, "Unknown Series")]
        if any(path_equals(p, path) for (p,) in db.query(SeriesRow.path)):
            return [_result(ImportRejectionReason.SeriesFolder, "Import path is mapped to a series folder")]
        if item is not None and settings.get(db, MediaManagementSettings).reject_unsafe_downloads:
            unsafe = inspection.check_download(path)
            if unsafe is not None:
                return [_result(unsafe.reason, unsafe.message)]
        files = filter_paths(path, get_video_files(path))
        context = import_context(db, library)
        decisions = EpisodeImportDecisionMaker(context).get_import_decisions(files, series, item, tv_parser.parse_title(folder), True)
        results = import_decisions(db, decisions, True, item, mode)
        effective = mode if mode != ImportMode.AUTO else (ImportMode.MOVE if item is None or item.can_move_files else ImportMode.COPY)
        if effective == ImportMode.MOVE and any(r.result == ImportResultType.Imported for r in results) and _should_delete_folder(context, path, series):
            try:
                disk.delete_folder(path, True)
            except OSError:
                log.warning("Unable to delete folder after importing: %s", path, exc_info=True)
        elif not results:
            extensions = {os.path.splitext(f)[1].lower() for f in disk.get_files(path, True)}
            if extensions & DANGEROUS_EXTENSIONS:
                results.append(_result(ImportRejectionReason.DangerousFile, "Caution: Found potentially dangerous file"))
            elif extensions & EXECUTABLE_EXTENSIONS:
                results.append(_result(ImportRejectionReason.ExecutableFile, "Caution: Found executable file"))
            elif extensions & ARCHIVE_EXTENSIONS:
                results.append(_result(ImportRejectionReason.ArchiveFile, "Found archive file, might need to be extracted"))
        return results
    if disk.file_exists(path):
        name = os.path.basename(path)
        extension = os.path.splitext(name)[1].lower()
        series = series or parsing.get_series(os.path.splitext(name)[0])
        if series is None:
            return [_result(ImportRejectionReason.UnknownSeries, f"Unknown Series for file: {name}", path)]
        if extension in DANGEROUS_EXTENSIONS:
            return [_result(ImportRejectionReason.DangerousFile, f"Caution: Found potentially dangerous file with extension: {extension}", path)]
        if extension in EXECUTABLE_EXTENSIONS:
            return [_result(ImportRejectionReason.ExecutableFile, f"Caution: Found executable file with extension: '{extension}'", path)]
        if not is_video_file(path):
            return [_result(ImportRejectionReason.UnsupportedExtension, f"Invalid video file, unsupported extension: '{extension}'", path)]
        decisions = EpisodeImportDecisionMaker(import_context(db, library)).get_import_decisions([path], series, item, None, True)
        return import_decisions(db, decisions, True, item, mode)
    log.error("Import failed, path does not exist or is not accessible by Mastarr: %s", path)
    return []


def _should_delete_folder(context: TvImportContext, path: str, series: Series) -> bool:
    try:
        for video in get_video_files(path):
            if tv_parser.parse_path(video) is None or sample_check(context, LocalEpisode(path=video, series=series), video) != DetectSampleResult.Sample:
                return False
        return not any(f.lower().endswith(".rar") and disk.get_file_size(f) > 10 * 1024 * 1024 for f in disk.get_files(path, True))
    except OSError:
        return False


# -- DiskScanService ------------------------------------------------------------------------------------------------


def scan_series(db: Session, series_id: int) -> None:
    library = SeriesLibrary(db)
    series = library.get(series_id)
    if series is None:
        return
    media = settings.get(db, MediaManagementSettings)
    root_folder = rootfolders.best_root_folder_path(db, series.path, "tv")
    outage = offline.drive_down(series.path)
    if outage is not None and outage.kind != "missing":
        log.warning("Not scanning %s: %s. Rescan will not update series as a failsafe.", series.title, outage)
        return
    if not disk.folder_exists(series.path):
        if not offline.missing(series.path):
            log.warning("Series folder (%s) can't be read. Rescan will not update the series as a failsafe.", series.path)
            return
        if not disk.folder_exists(root_folder) or (not disk.get_directories(root_folder) and not disk.get_files(root_folder, False)):
            log.warning("Series' root folder (%s) is missing or empty. Rescan will not update series as a failsafe.", root_folder)
            return
        if media.create_empty_series_folders and not media.delete_empty_folders:
            disk.create_folder(series.path)
        _clean(db, series, [])
        return
    files = filter_paths(series.path, get_video_files(series.path))
    _clean(db, series, files)
    # Commit what the cleanup removed, so deciding about the files on disk (parsing, file checks over the network)
    # happens outside a write transaction and doesn't keep SQLite's write lock from everyone else.
    db.commit()
    library = SeriesLibrary(db)
    series = library.get(series_id)
    assert series is not None
    rows = db.query(EpisodeFileRow).filter_by(series_id=series.id).all()
    existing = [r.relative_path for r in rows]
    sizes = {r.id: disk.file_size_if_exists(os.path.join(series.path, r.relative_path)) for r in rows}
    decisions = EpisodeImportDecisionMaker(import_context(db, library)).get_import_decisions(files, series, None, None, False, existing_files=existing)
    import_decisions(db, decisions, False)
    for row in db.query(EpisodeFileRow).filter_by(series_id=series.id).all():
        size = sizes.get(row.id)
        if size is not None and size != row.size:
            row.size = size
            row.media_info = None  # read again by the media info job
    db.flush()
    library_hooks.scanned(db, "tv", series.id)
    log.info("Completed scanning disk for %s", series.title)


def _clean(db: Session, series: Series, files_on_disk: list[str]) -> None:
    """MediaFileTableCleanupService.Clean."""
    on_disk = {path_key(f) for f in files_on_disk}
    for row in db.query(EpisodeFileRow).filter_by(series_id=series.id).all():
        path = os.path.join(series.path, row.relative_path)
        if path_key(path) not in on_disk:
            log.debug("File [%s] no longer exists on disk, removing from db", path)
            delete_file_row(db, row, "missingFromDisk")


# -- RenameEpisodeFileService ---------------------------------------------------------------------------------------


def rename_previews(db: Session, series_id: int, season_number: int | None = None) -> list[dict[str, Any]]:
    library = SeriesLibrary(db)
    series = library.get(series_id)
    if series is None:
        return []
    builder = tv_service.file_name_builder(db)
    out = []
    query = db.query(EpisodeFileRow).filter_by(series_id=series_id)
    if season_number is not None:
        query = query.filter_by(season_number=season_number)
    for row in query.order_by(EpisodeFileRow.season_number, EpisodeFileRow.relative_path):
        episodes = library.episodes_by_ids([e.id for e in db.query(EpisodeRow).filter_by(episode_file_id=row.id)])
        if not episodes:
            continue
        file = file_from_row(row, series.path)
        context = decision_context(db, library)
        new_path = builder.build_file_path(episodes, series, file, os.path.splitext(row.relative_path)[1], context.formats_for_file(file, series))
        relative = get_relative_path(series.path, new_path)
        if relative.replace("\\", "/") != row.relative_path.replace("\\", "/"):
            out.append({"series_id": series_id, "season_number": row.season_number, "episode_numbers": [e.episode_number for e in episodes], "episode_file_id": row.id, "existing_path": row.relative_path, "new_path": relative})
    return out


def rename_series(db: Session, series_id: int, file_ids: list[int] | None = None) -> list[dict[str, Any]]:
    series_row = db.get(SeriesRow, series_id)
    if series_row is None:
        return []
    outage = offline.drive_down(series_row.path)
    if outage is not None:
        log.warning("Not renaming %s: %s", series_row.path, outage)
        return []
    renamed = []
    for preview in rename_previews(db, series_id):
        if file_ids is not None and preview["episode_file_id"] not in file_ids:
            continue
        row = db.get(EpisodeFileRow, preview["episode_file_id"])
        assert row is not None
        source = os.path.join(series_row.path, row.relative_path)
        target = os.path.join(series_row.path, preview["new_path"])
        if not disk.file_exists(source):
            continue
        disk.create_folder(os.path.dirname(target))
        disk.transfer_file(source, target, TransferMode.MOVE)
        for sub in db.query(SubtitleFileRow).filter_by(episode_file_id=row.id).all():
            suffix = sub.relative_path[len(os.path.splitext(row.relative_path)[0]) :]
            new_relative = os.path.splitext(preview["new_path"])[0] + suffix
            sub_source = os.path.join(series_row.path, sub.relative_path)
            if disk.file_exists(sub_source):
                disk.transfer_file(sub_source, os.path.join(series_row.path, new_relative), TransferMode.MOVE, overwrite=True)
                sub.relative_path = new_relative
        previous = row.relative_path
        row.relative_path = preview["new_path"]
        for episode in db.query(EpisodeRow).filter_by(episode_file_id=row.id):
            history.record(db, HistoryEventType.RENAMED, source, media_type="tv", quality=row.quality, series_id=series_id, episode_id=episode.id, data={"source_path": source, "source_relative_path": previous, "path": target, "relative_path": row.relative_path})
        renamed.append({"episode_file_id": row.id, "previous_relative_path": previous, "relative_path": row.relative_path})
        old_folder = os.path.dirname(source)
        if old_folder != series_row.path and is_parent_path(series_row.path, old_folder) and disk.is_folder_empty(old_folder):
            disk.delete_folder(old_folder, False)
    db.flush()
    if renamed:
        broker.publish("series.updated", {"id": series_id}, audience="admin")
        library_hooks.renamed(db, "tv", series_row.path)
    return renamed
