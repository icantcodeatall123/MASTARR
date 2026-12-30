"""Manual import for episodes: list video files with the series and episodes Mastarr would pick, then import the
ones the user confirms with their chosen series, episodes, quality, language and release group.

Ported from Sonarr src/NzbDrone.Core/MediaFiles/EpisodeImport/Manual/ManualImportService.cs (GetMediaFiles,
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
from mastarr.mediafiles.models import ImportDecision, ImportMode, ImportRejection, ImportRejectionReason, ImportResultType
from mastarr.mediafiles.service import filter_paths, get_video_files
from mastarr.models import EpisodeFileRow
from mastarr.parser.tv import language_parser, quality_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.languages import Language
from mastarr.parser.tv.qualities import QualityModel
from mastarr.parser.tv.release_group_parser import parse_release_group
from mastarr.tv import files
from mastarr.tv.imports import EpisodeImportDecisionMaker, LocalEpisode, aggregate
from mastarr.tv.library import MultipleSeriesFoundError, SeriesLibrary
from mastarr.tv.parsing import ParsingService

log = logging.getLogger(__name__)


def _series(parsing: ParsingService, title: str) -> Any:
    """GetSeries, or None when several series share the title (Sonarr: "Unable to find series from title")."""
    try:
        return parsing.get_series(title)
    except MultipleSeriesFoundError:
        log.warning("Unable to find series from title: %s", title, exc_info=True)
        return None


def _item(decision: ImportDecision, root_folder: str, download_id: str | None, folder_name: str | None) -> dict[str, Any]:
    local: LocalEpisode = decision.local
    series = local.series
    return {
        "path": local.path,
        "relative_path": get_relative_path(root_folder, local.path) if is_parent_path(root_folder, local.path) else os.path.basename(local.path),
        "folder_name": folder_name,
        "name": os.path.splitext(os.path.basename(local.path))[0],
        "size": local.size,
        "series": {"id": series.id, "title": series.title, "year": series.year} if series is not None else None,
        "season_number": local.season_number if local.episodes else (local.file_episode_info.season_number if local.file_episode_info else None),
        "episodes": [{"id": e.id, "season_number": e.season_number, "episode_number": e.episode_number, "title": e.title} for e in local.episodes],
        "quality": local.quality.to_dict() if local.quality is not None else None,
        "languages": [{"id": lang.id, "name": lang.name} for lang in local.languages],
        "release_group": local.release_group,
        "download_id": download_id,
        "custom_formats": [f.name for f in local.custom_formats],
        "custom_format_score": local.custom_format_score,
        "indexer_flags": local.indexer_flags,
        "rejections": [r.to_dict() for r in decision.rejections],
    }


def _unknown(file: str, root_folder: str, download_id: str | None) -> dict[str, Any]:
    local = LocalEpisode(path=file, release_group=parse_release_group(file), quality=quality_parser.parse_quality(file), languages=language_parser.parse_languages(file), size=disk.get_file_size(file))
    return _item(ImportDecision(local, [ImportRejection(ImportRejectionReason.UnknownSeries, "Unknown Series")]), root_folder, download_id, None)  # type: ignore[arg-type]


def get_items(db: Session, path: str | None = None, download_id: str | None = None, series_id: int | None = None, filter_existing: bool = True) -> list[dict[str, Any]]:
    if download_id:
        tracked = tracked_downloads.find(download_id)
        if tracked is None:
            return []
        path = (tracked.import_item or tracked.download_item).output_path.full_path
        if series_id is None and tracked.series_id:
            series_id = tracked.series_id
    if not path:
        return []
    library = SeriesLibrary(db)
    parsing = ParsingService(library)
    root = path if disk.folder_exists(path) else os.path.dirname(path)
    candidates = [path] if disk.file_exists(path) else filter_paths(path, get_video_files(path))
    folder_name = os.path.basename(root.rstrip("\\/"))
    pinned = library.get(series_id) if series_id else None
    folder_series = pinned or _series(parsing, folder_name)
    item = None
    if download_id:
        tracked = tracked_downloads.find(download_id)
        item = tracked.download_item if tracked is not None else None
    context = files.import_context(db, library)
    out: list[dict[str, Any]] = []
    groups: dict[int, list[str]] = {}
    for file in candidates:
        series = folder_series or _series(parsing, os.path.splitext(os.path.basename(file))[0])
        if series is None:
            out.append(_unknown(file, root, download_id))
        else:
            groups.setdefault(series.id, []).append(file)
    for sid, paths in groups.items():
        series = library.get(sid)
        assert series is not None
        existing = [r.relative_path for r in db.query(EpisodeFileRow).filter_by(series_id=sid)] if filter_existing else None
        scene_source = not is_parent_path(series.path, root)
        decisions = EpisodeImportDecisionMaker(context).get_import_decisions(paths, series, item, tv_parser.parse_title(folder_name), scene_source, existing_files=existing)
        out += [_item(d, root, download_id, folder_name) for d in decisions]
    return out


def import_files(db: Session, items: list[dict[str, Any]], mode: ImportMode = ImportMode.AUTO) -> list[dict[str, Any]]:
    """ManualImportService.Execute for episodes."""
    library = SeriesLibrary(db)
    context = files.import_context(db, library)
    results: list[dict[str, Any]] = []
    imported_tracked: dict[str, list[bool]] = {}
    for file in items:
        series = library.get(int(file["series_id"]))
        episodes = library.episodes_by_ids([int(i) for i in file.get("episode_ids") or []])
        path = file["path"]
        if series is None or not episodes:
            results.append({"path": path, "imported": False, "errors": ["Choose a series and at least one episode"]})
            continue
        existing = is_parent_path(series.path, path)
        local = LocalEpisode(path=path, series=series, existing_file=existing, file_episode_info=tv_parser.parse_path(path))
        tracked = tracked_downloads.find(file["download_id"]) if file.get("download_id") else None
        if tracked is not None:
            local.download_client_episode_info = tracked.remote_episode.parsed if tracked.remote_episode is not None else None
            local.download_item = tracked.download_item
        if file.get("folder_name"):
            local.folder_episode_info = tv_parser.parse_title(file["folder_name"])
            local.scene_source = not existing
        aggregate(local, context)
        local.episodes = episodes  # the user's choice wins over what the name says
        if file.get("quality"):
            local.quality = QualityModel.from_dict(file["quality"])
        if file.get("languages") is not None:
            local.languages = [Language.find_by_id(int(i)) for i in file["languages"]] or [Language.Unknown]
        if "release_group" in file:
            local.release_group = file.get("release_group") or None
        local.custom_formats = context.decision_context.formats_for_local(local)
        local.custom_format_score = series.quality_profile.calculate_custom_format_score(local.custom_formats)
        item = tracked.download_item if tracked is not None else None
        outcome = files.import_decisions(db, [ImportDecision(local)], not existing or tracked is not None, item, mode)  # type: ignore[arg-type]
        ok = bool(outcome) and outcome[0].result == ImportResultType.Imported
        results.append({"path": path, "imported": ok, "errors": outcome[0].errors if outcome else []})
        if tracked is not None:
            imported_tracked.setdefault(tracked.download_item.download_id, []).append(ok)
    for download_id, oks in imported_tracked.items():
        tracked = tracked_downloads.find(download_id)
        if tracked is not None and all(oks):
            tracked.state = TrackedDownloadState.Imported
    return results
