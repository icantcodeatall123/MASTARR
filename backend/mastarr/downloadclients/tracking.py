"""Tracked downloads and completed/failed download handling.

Ported from Radarr src/NzbDrone.Core/Download/{TrackedDownloads/{TrackedDownload,TrackedDownloadService,
DownloadMonitoringService,TrackedDownloadAlreadyImported},CompletedDownloadService,FailedDownloadService,
RedownloadFailedDownloadService,RejectedImportService,DownloadProcessingService,DownloadEventHub}.cs and
History/HistoryService.Handle(DownloadFailedEvent), Blocklisting/BlocklistService.Handle(DownloadFailedEvent).

The download state comes from the history (Radarr's DownloadHistory: the latest imported/failed/ignored event for the
download id), so a restart doesn't re-import or re-fail anything. All functions here are sync and take a session;
the queue monitor runs them in a worker thread.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history, offline, settings
from mastarr.core.ospath import OsPathKind
from mastarr.db import utcnow
from mastarr.decisions.movie.models import RemoteMovie
from mastarr.decisions.tv.models import RemoteEpisode
from mastarr.downloadclients.models import DownloadClientItem, DownloadItemStatus
from mastarr.indexers.release import ReleaseInfo
from mastarr.mediafiles import unpack
from mastarr.mediafiles.models import ImportRejectionReason
from mastarr.models import GrabRow, HistoryEventType, HistoryRow
from mastarr.movies import blocklist
from mastarr.movies.library import MovieLibrary, MultipleMoviesFoundError
from mastarr.movies.parsing import ParsingService
from mastarr.parser.movie import parser as movie_parser
from mastarr.settings.sections import DownloadClientsConfig, MediaManagementSettings, TorrentToolsSettings

log = logging.getLogger(__name__)


# Rejections that mean the release itself is bad: the download fails (blocklisted, searched for again) instead of
# waiting for a manual import. Radarr fails dangerous and executable files; Mastarr's bad release detection adds the rest.
FAKE_RELEASE_REASONS = frozenset(
    {
        ImportRejectionReason.DangerousFile,
        ImportRejectionReason.ExecutableFile,
        ImportRejectionReason.PasswordProtected,
        ImportRejectionReason.RuntimeMismatch,
        ImportRejectionReason.WrongAudioLanguage,
        ImportRejectionReason.Sample,
    }
)
# Mastarr: a download Mastarr grabbed never waits for a manual import. Rejections that pass by themselves make it wait
# and try again; it's done when everything in it was imported already; anything else fails it (blocklisted, searched
# for again), with the reason.
PASSING_REASONS = frozenset(
    {
        ImportRejectionReason.FileLocked,
        ImportRejectionReason.MinimumFreeSpace,
        ImportRejectionReason.Unpacking,
        ImportRejectionReason.TitleMissing,
        ImportRejectionReason.TitleTba,
        ImportRejectionReason.Error,
        ImportRejectionReason.DecisionError,
    }
)
DONE_REASONS = frozenset({ImportRejectionReason.MovieAlreadyImported, ImportRejectionReason.EpisodeAlreadyImported})


class TrackedDownloadState(Enum):
    Downloading = "downloading"
    ImportBlocked = "importBlocked"
    ImportPending = "importPending"
    Importing = "importing"
    Imported = "imported"
    FailedPending = "failedPending"
    Failed = "failed"
    Ignored = "ignored"


@dataclass
class StatusMessage:
    title: str
    messages: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {"title": self.title, "messages": self.messages}


@dataclass
class TrackedDownload:
    download_client: int
    download_item: DownloadClientItem
    import_item: DownloadClientItem | None = None
    state: TrackedDownloadState = TrackedDownloadState.Downloading
    status: str = "ok"  # ok | warning | error
    status_messages: list[StatusMessage] = field(default_factory=list)
    remote_movie: RemoteMovie | None = None
    # Sonarr: the series and episodes of a TV download (media_type "tv")
    remote_episode: RemoteEpisode | None = None
    media_type: str = "movie"
    indexer: str | None = None
    added: datetime | None = None
    is_trackable: bool = True
    has_notified_manual_interaction_required: bool = False
    # Mastarr: when qBittorrent started reporting an error for it, and why it failed
    error_since: datetime | None = None
    failure_message: str | None = None
    # Mastarr: it failed because its archives couldn't be unpacked (Torrent tools' "Search again after deleting a RAR
    # release" searches again for those)
    archive_failed: bool = False
    # Mastarr: queue polls in a row it was missing from its client (`TrackedDownloadService.prune`)
    missing_polls: int = 0
    # Mastarr: imports that failed in a row, and when the next may be tried (`_import_failed`)
    failed_imports: int = 0
    retry_import_at: float = 0.0

    @property
    def movie_id(self) -> int | None:
        return self.remote_movie.movie.id if self.remote_movie is not None and self.remote_movie.movie is not None else None

    @property
    def series_id(self) -> int | None:
        return self.remote_episode.series.id if self.remote_episode is not None and self.remote_episode.series is not None else None

    def warn(self, message: str | None = None, *messages: StatusMessage) -> None:
        self.status = "warning"
        self.status_messages = list(messages) if messages else [StatusMessage(self.download_item.title, [message or ""])]

    def fail(self) -> None:
        self.status = "error"
        self.state = TrackedDownloadState.FailedPending
        # Set CanBeRemoved to allow the failed item to be removed from the client
        self.download_item.can_be_removed = True

    def to_dict(self) -> dict[str, Any]:
        movie = self.remote_movie.movie if self.remote_movie is not None else None
        series = self.remote_episode.series if self.remote_episode is not None else None
        episodes = self.remote_episode.episodes if self.remote_episode is not None else []
        return {
            "state": self.state.value,
            "status": self.status,
            "status_messages": [m.to_dict() for m in self.status_messages],
            "movie_id": movie.id if movie is not None else None,
            "movie_title": f"{movie.title} ({movie.year})" if movie is not None else None,
            "series_id": series.id if series is not None else None,
            "series_title": series.title if series is not None else None,
            "episodes": [{"id": e.id, "season_number": e.season_number, "episode_number": e.episode_number, "title": e.title} for e in episodes],
        }


MISSING_POLLS = 3  # queue polls a download may be missing from its client before it's forgotten
# Mastarr: Radarr tries a blocked or waiting import again on every queue refresh, once a minute. Mastarr polls every few
# seconds while anything downloads, and each try reads the video again (its media info, the checks), so a failed import
# waits a minute, then twice as long after each failure, up to this.
IMPORT_RETRY = 60.0
IMPORT_RETRY_MAX = 900.0

_HISTORY_STATE = {
    HistoryEventType.IMPORTED: TrackedDownloadState.Imported,
    HistoryEventType.FAILED: TrackedDownloadState.Failed,
    HistoryEventType.IGNORED: TrackedDownloadState.Ignored,
}


class TrackedDownloadService:
    def __init__(self) -> None:
        self._cache: dict[str, TrackedDownload] = {}

    def reset(self) -> None:
        self._cache.clear()

    def find(self, download_id: str) -> TrackedDownload | None:
        return self._cache.get(download_id.upper())

    def all(self) -> list[TrackedDownload]:
        return list(self._cache.values())

    def track(self, db: Session, client_id: int, item: DownloadClientItem) -> TrackedDownload:
        """TrackedDownloadService.TrackDownload."""
        existing = self.find(item.download_id)
        if existing is not None and existing.state != TrackedDownloadState.Downloading:
            existing.download_item = item
            existing.is_trackable = True
            return existing
        tracked = TrackedDownload(
            client_id,
            item,
            has_notified_manual_interaction_required=existing.has_notified_manual_interaction_required if existing else False,
            error_since=existing.error_since if existing else None,
        )
        rows = db.query(HistoryRow).filter(HistoryRow.download_id == item.download_id.upper()).order_by(HistoryRow.date.desc(), HistoryRow.id.desc()).all()
        media_type = next((r.media_type for r in rows if r.media_type), None) or ("tv" if (item.category or "").lower().endswith("tv") else "movie")
        if media_type == "tv":
            self._track_tv(db, tracked, rows)
            self._cache[item.download_id.upper()] = tracked
            return tracked
        library = MovieLibrary(db)
        parsing = ParsingService(library)
        try:
            rows = (
                db.query(HistoryRow)
                .filter(HistoryRow.download_id == item.download_id.upper())
                .order_by(HistoryRow.date.desc(), HistoryRow.id.desc())
                .all()
            )
            latest = next((r for r in rows if r.event_type in (*_HISTORY_STATE, HistoryEventType.GRABBED)), None)
            if latest is not None:
                tracked.state = _HISTORY_STATE.get(latest.event_type, TrackedDownloadState.Downloading)
            parsed = movie_parser.parse_movie_title(item.title)
            # Mastarr: a download paired with a movie on the queue page is that movie's, whatever its title maps to
            paired = next((r for r in rows if r.event_type == HistoryEventType.GRABBED and r.movie_id and (r.data or {}).get("paired")), None)
            if parsed is not None:
                if latest is not None and latest.event_type == HistoryEventType.IMPORTED and latest.movie_id:
                    movie = library.get(latest.movie_id)
                elif paired is not None:
                    movie = library.get(paired.movie_id)
                else:
                    movie, _ = parsing.map(parsed, "", 0)
                tracked.remote_movie = RemoteMovie(parsed=parsed, movie=movie)
            if rows:
                first = rows[0]
                grabbed = next((r for r in rows if r.event_type == HistoryEventType.GRABBED), None)
                tracked.indexer = (grabbed.data or {}).get("indexer") if grabbed is not None else None
                tracked.added = grabbed.date if grabbed is not None else None
                if parsed is None or tracked.remote_movie is None or tracked.remote_movie.movie is None:
                    parsed = movie_parser.parse_movie_title(first.source_title)
                    if parsed is not None:
                        tracked.remote_movie = RemoteMovie(parsed=parsed, movie=library.get(first.movie_id) if first.movie_id else None)
                if tracked.remote_movie is not None:
                    release = ReleaseInfo(title=tracked.remote_movie.parsed.release_title or item.title, indexer=tracked.indexer or "", size=item.total_size)
                    grab = db.query(GrabRow).filter_by(download_id=item.download_id.upper()).order_by(GrabRow.id.desc()).first()
                    if grab is not None:
                        release.indexer_id = grab.indexer_id or 0
                        release.indexer_flags = list(grab.indexer_flags or [])
                        release.info_hash = item.download_id
                    tracked.remote_movie.release = release
        except MultipleMoviesFoundError as e:
            tracked.warn(f"Unable to import automatically, found multiple movies: {e}")
        except Exception:  # noqa: BLE001
            log.exception("Failed to find movie for %s", item.title)
            tracked.warn("Unable to parse movie from title")
        self._cache[item.download_id.upper()] = tracked
        return tracked

    @staticmethod
    def _track_tv(db: Session, tracked: TrackedDownload, rows: list[HistoryRow]) -> None:
        from mastarr.parser.tv import parser as tv_parser
        from mastarr.tv.library import SeriesLibrary
        from mastarr.tv.parsing import ParsingService as TvParsingService

        tracked.media_type = "tv"
        item = tracked.download_item
        latest = next((r for r in rows if r.event_type in (*_HISTORY_STATE, HistoryEventType.GRABBED)), None)
        if latest is not None:
            tracked.state = _HISTORY_STATE.get(latest.event_type, TrackedDownloadState.Downloading)
        try:
            library = SeriesLibrary(db)
            grabs = [r for r in rows if r.event_type == HistoryEventType.GRABBED]
            parsed = tv_parser.parse_title(item.title) or (tv_parser.parse_title(grabs[0].source_title) if grabs else None)
            if grabs and grabs[0].series_id:
                series = library.get(grabs[0].series_id)
                episode_ids = sorted({r.episode_id for r in grabs if r.episode_id})
                tracked.remote_episode = RemoteEpisode(parsed=parsed, series=series, episodes=library.episodes_by_ids(episode_ids) if series else [])
                tracked.indexer = (grabs[0].data or {}).get("indexer")
                tracked.added = grabs[0].date
            elif parsed is not None:
                tracked.remote_episode = TvParsingService(library).map(parsed)
            if tracked.remote_episode is not None and tracked.remote_episode.parsed is not None:
                tracked.remote_episode.release = ReleaseInfo(title=tracked.remote_episode.parsed.release_title or item.title, indexer=tracked.indexer or "", size=item.total_size, info_hash=item.download_id)
        except Exception:  # noqa: BLE001
            log.exception("Failed to find episodes for %s", item.title)
            tracked.warn("Unable to parse episodes from title")

    def update_trackable(self, tracked: list[TrackedDownload]) -> None:
        ids = {t.download_item.download_id.upper() for t in tracked}
        for t in self._cache.values():
            if t.download_item.download_id.upper() not in ids:
                t.is_trackable = False

    def forget(self, download_id: str) -> None:
        self._cache.pop(download_id.upper(), None)

    def prune(self, client_id: int, present: set[str]) -> None:
        """Mastarr's addition: forget a client's downloads that have been missing from it for MISSING_POLLS polls in a
        row (removed by Mastarr once seeded, by hand, or by the client). Radarr keeps them until it restarts; each holds
        its title, parse and profile, so with torrents coming and going the cache grew for as long as Mastarr ran. A
        few polls' grace keeps one that's only briefly missing (a client restarting) as it was."""
        for key, tracked in list(self._cache.items()):
            if tracked.download_client != client_id:
                continue
            if key in present:
                tracked.missing_polls = 0
            else:
                tracked.missing_polls += 1
                if tracked.missing_polls >= MISSING_POLLS:
                    del self._cache[key]


tracked_downloads = TrackedDownloadService()


def is_trackable(db: Session, tracked: TrackedDownload) -> bool:
    """DownloadMonitoringService.DownloadIsTrackable."""
    if tracked.state in (TrackedDownloadState.Imported, TrackedDownloadState.Failed, TrackedDownloadState.Ignored):
        return False
    cdh = settings.get(db, DownloadClientsConfig).enable_completed_download_handling
    return not (not cdh and tracked.download_item.status == DownloadItemStatus.COMPLETED)


def _grab_history(db: Session, download_id: str) -> list[HistoryRow]:
    return (
        db.query(HistoryRow)
        .filter(HistoryRow.download_id == download_id.upper(), HistoryRow.event_type == HistoryEventType.GRABBED)
        .order_by(HistoryRow.date.desc(), HistoryRow.id.desc())
        .all()
    )


# -- CompletedDownloadService ------------------------------------------------------------------------------------------


def _validate_path(tracked: TrackedDownload) -> bool:
    path = tracked.import_item.output_path if tracked.import_item is not None else tracked.download_item.output_path
    if path.is_empty:
        tracked.warn("Download doesn't contain intermediate path, Skipping.")
        return False
    windows = os.name == "nt"
    if (windows and path.kind != OsPathKind.WINDOWS) or (not windows and path.kind != OsPathKind.UNIX):
        tracked.warn(f"[{path}] is not a valid local path. You may need a Remote Path Mapping.")
        return False
    return True


def completed_check(db: Session, tracked: TrackedDownload) -> None:
    """CompletedDownloadService.Check."""
    item = tracked.download_item
    if item.status != DownloadItemStatus.COMPLETED:
        return
    tracked.import_item = tracked.import_item or item
    if tracked.state not in (TrackedDownloadState.Downloading, TrackedDownloadState.ImportBlocked):
        return
    if tracked.state == TrackedDownloadState.ImportBlocked and time.monotonic() < tracked.retry_import_at:
        return
    grabs = _grab_history(db, item.download_id)
    grab = grabs[0] if grabs else None
    if grab is None and not (item.category and item.category.strip()):
        tracked.warn("Download wasn't grabbed by Mastarr and not in a category, Skipping.")
        return
    if not _validate_path(tracked):
        return
    if tracked.media_type == "tv":
        from mastarr.tv.library import MultipleSeriesFoundError, SeriesLibrary
        from mastarr.tv.parsing import ParsingService as TvParsingService

        series_library = SeriesLibrary(db)
        try:
            series = TvParsingService(series_library).get_series(item.title)
        except MultipleSeriesFoundError as e:
            # Mastarr: a title several series share (three Battlestar Galacticas) is the series it was grabbed for;
            # Sonarr stops here
            series = None
            if grab is None or not grab.series_id:
                tracked.warn(f"Unable to import automatically, found multiple series: {e.titles}")
                _set_import_blocked(db, tracked)
                return
        if series is None and grab is not None and grab.series_id:
            series = series_library.get(grab.series_id)
        if series is None:
            tracked.warn("Series title mismatch; automatic import is not possible. Manual Import required.")
            _set_import_blocked(db, tracked)
            return
        if tracked.remote_episode is not None and tracked.remote_episode.series is None:
            tracked.remote_episode.series = series
        tracked.state = TrackedDownloadState.ImportPending
        return
    library = MovieLibrary(db)
    try:
        movie = ParsingService(library).get_movie(item.title)
    except MultipleMoviesFoundError as e:
        # Mastarr: a grab names its movie
        movie = library.get(grab.movie_id) if grab is not None and grab.movie_id else None
        if movie is None:
            tracked.warn(f"Unable to import automatically, found multiple movies: {e}")
            _set_import_blocked(db, tracked)
            return
    if movie is None:
        if grab is not None and grab.movie_id:
            movie = library.get(grab.movie_id)
        if movie is None:
            tracked.warn("Movie title mismatch, automatic import is not possible. Manual Import required.")
            _set_import_blocked(db, tracked)
            return
        # Radarr asks for a manual import when the grab matched the movie by ID (not interactively). Mastarr trusts its
        # own grab: the indexer answered a search for this movie's IMDb or TMDB id, and the usual mismatch is only the
        # year (a festival premiere a year before TMDB's date). The import's runtime check still fails a wrong film.
        if tracked.remote_movie is not None:
            tracked.remote_movie.movie = movie
    elif tracked.remote_movie is not None and tracked.remote_movie.movie is None:
        tracked.remote_movie.movie = movie
    tracked.state = TrackedDownloadState.ImportPending


def completed_import(db: Session, tracked: TrackedDownload) -> bool:
    """CompletedDownloadService.Import. Returns True when the download was imported."""
    from mastarr.mediafiles import service as media
    from mastarr.mediafiles.models import (
        ImportMode,
        ImportResultType,
    )

    tracked.import_item = tracked.import_item or tracked.download_item
    if not _validate_path(tracked):
        return False
    if tracked.media_type == "tv":
        return _completed_import_tv(db, tracked)
    if tracked.remote_movie is None or tracked.remote_movie.movie is None:
        tracked.warn("Unable to parse download, automatic import is not possible.")
        _set_import_blocked(db, tracked)
        return False
    output_path = tracked.import_item.output_path.full_path
    library = MovieLibrary(db)
    movie = library.get(tracked.remote_movie.movie.id) or tracked.remote_movie.movie
    if _waiting_for_drive(tracked, output_path, movie.path) or _waiting_to_unpack(db, tracked, output_path, tracked.remote_movie.release is not None):
        return False
    tracked.state = TrackedDownloadState.Importing
    results = media.process_path(db, output_path, ImportMode.AUTO, movie, tracked.import_item)
    if _verify_import(db, tracked, results):
        unpack.cleanup(output_path)
        return True
    tracked.state = TrackedDownloadState.ImportPending
    if not results:
        tracked.warn(f"No files found are eligible for import in {output_path}")
        if tracked.remote_movie.release is not None:
            _nothing_to_import(tracked, output_path)
        return False
    if tracked.remote_movie.release is not None and _grabbed_not_imported(db, tracked, results):
        return tracked.state == TrackedDownloadState.Imported
    if len(results) == 1:
        first = results[0]
        # RejectedImportService.Process (Mastarr has no FailDownloads indexer setting: warn)
        if first.result == ImportResultType.Rejected and tracked.remote_movie.release is not None:
            tracked.warn(None, StatusMessage(tracked.download_item.title, first.errors))
            fake = _fake_release(results)
            if fake is not None:
                tracked.failure_message = fake
                tracked.fail()
            return False
    fake = _fake_release(results) if tracked.remote_movie.release is not None else None
    if fake is not None:
        tracked.warn(None, StatusMessage(tracked.download_item.title, [fake]))
        tracked.failure_message = fake
        tracked.fail()
        return False
    messages = [StatusMessage("One or more movies expected in this release were not imported or missing", [])]
    messages += [
        StatusMessage(os.path.basename(r.decision.local_movie.path), r.errors)
        for r in sorted((r for r in results if r.result != ImportResultType.Imported and r.decision.local_movie is not None), key=lambda r: r.decision.local_movie.path)  # type: ignore[union-attr]
    ]
    tracked.warn(None, *messages)
    _import_failed(db, tracked)
    return False


def _nothing_to_import(tracked: TrackedDownload, output_path: str) -> None:
    """Mastarr: a download Mastarr grabbed has no video to import (an archive without one, only extras): it fails
    (blocklisted, searched for again). A path that isn't there yet (still being moved, a remote path mapping) waits."""
    if not os.path.exists(output_path):
        return
    message = "Nothing to import: no video file in the download"
    tracked.warn(None, StatusMessage(tracked.download_item.title, [message]))
    tracked.failure_message = message
    tracked.fail()


def _grabbed_not_imported(db: Session, tracked: TrackedDownload, results: list[Any]) -> bool:
    """Mastarr: a download Mastarr grabbed whose files weren't imported never waits for a manual import. Everything
    already imported: done. Only passing reasons (a locked file, low disk space, unpacking, an episode title not out
    yet, an error): it waits and tries again. Anything else fails it (blocklisted, searched for again) with the
    reason. Returns whether it handled the download."""
    from mastarr.mediafiles.models import ImportResultType

    rejections = [x for r in results if r.result != ImportResultType.Imported for x in r.decision.rejections]
    if rejections and all(x.reason in DONE_REASONS for x in rejections):
        tracked.state = TrackedDownloadState.Imported
        return True
    lasting = [x for x in rejections if x.reason not in PASSING_REASONS and x.reason not in DONE_REASONS]
    if not lasting:
        reasons = [x.message for x in rejections] or [e for r in results for e in r.errors]
        tracked.warn(None, StatusMessage(tracked.download_item.title, reasons or ["Waiting to try the import again"]))
        tracked.state = TrackedDownloadState.ImportPending
        _retry_later(tracked)
        return True
    message = f"Couldn't be imported: {lasting[0].message}"
    tracked.warn(None, StatusMessage(tracked.download_item.title, [message]))
    tracked.failure_message = message
    # archives left that couldn't be imported: a RAR release (Search again after deleting a RAR release)
    tracked.archive_failed = any(x.reason == ImportRejectionReason.ArchiveFile for x in lasting)
    tracked.fail()
    return True


def _fake_release(results: list[Any]) -> str | None:
    """Mastarr: why a download is a fake or broken release, or None. Every file in it has to be rejected for such a
    reason: a real file that just isn't an upgrade, next to its sample, doesn't fail the download."""
    from mastarr.mediafiles.models import ImportResultType

    if not results or any(r.result != ImportResultType.Rejected for r in results):
        return None
    reasons = []
    for result in results:
        fake = next((x for x in result.decision.rejections if x.reason in FAKE_RELEASE_REASONS), None)
        if fake is None:
            return None
        reasons.append(fake.message)
    return reasons[0]


def _waiting_to_unpack(db: Session, tracked: TrackedDownload, output_path: str, grabbed: bool) -> bool:
    """Mastarr: a download that came as archives (a RAR set, ZIP, 7-Zip) is unpacked before it's imported (Settings >
    Media Management > Unpack archives); it waits in the queue meanwhile. A damaged archive, a missing volume or a
    password fails a release Mastarr grabbed (blocklisted, searched again), like a fake; anything else waits for a
    manual import, and no space or no unpacker just waits, tried again now and then."""
    if not settings.get(db, MediaManagementSettings).unpack_archives:
        return False
    waiting = unpack.state(output_path)
    if waiting is None:
        return False
    tracked.state = TrackedDownloadState.ImportPending
    if waiting.broken and grabbed:
        tracked.warn(None, StatusMessage(tracked.download_item.title, [waiting.message]))
        tracked.failure_message = waiting.message
        tracked.archive_failed = True
        tracked.fail()
        unpack.retry(output_path)
    elif waiting.broken:
        tracked.warn(waiting.message)
        _set_import_blocked(db, tracked)
    else:
        tracked.warn(waiting.message)
    return True


def _waiting_for_drive(tracked: TrackedDownload, output_path: str, title_path: str) -> bool:
    """Offline drive protection: while the download's drive or the title's root folder is down, the import waits (no
    "No files found", no manual import required) and goes ahead once the drive is back."""
    outage = offline.drive_down(output_path) or offline.drive_down(title_path)
    if outage is None or outage.kind == "empty":
        return False
    tracked.state = TrackedDownloadState.ImportPending
    tracked.warn(f"Waiting for the drive to come back: {outage}")
    return True


def _verify_import(db: Session, tracked: TrackedDownload, results: list[Any]) -> bool:
    from mastarr.mediafiles.models import ImportResultType

    if any(r.result == ImportResultType.Imported for r in results):
        tracked.state = TrackedDownloadState.Imported
        return True
    # TrackedDownloadAlreadyImported: every movie in the release was imported before
    rows = db.query(HistoryRow).filter_by(download_id=tracked.download_item.download_id.upper()).order_by(HistoryRow.date.desc()).all()
    movie_id = tracked.movie_id
    imported = next((r for r in rows if r.movie_id == movie_id and r.event_type == HistoryEventType.IMPORTED), None)
    if movie_id and imported is not None:
        tracked.state = TrackedDownloadState.Imported
        return True
    return False


def _completed_import_tv(db: Session, tracked: TrackedDownload) -> bool:
    """Sonarr CompletedDownloadService.Import + VerifyImport + TrackedDownloadAlreadyImported."""
    from mastarr.mediafiles.models import ImportMode, ImportResultType
    from mastarr.tv import files as tv_files
    from mastarr.tv.library import SeriesLibrary

    remote = tracked.remote_episode
    if remote is None or remote.series is None:
        tracked.warn("Unable to parse download, automatic import is not possible.")
        _set_import_blocked(db, tracked)
        return False
    assert tracked.import_item is not None
    output_path = tracked.import_item.output_path.full_path
    series = SeriesLibrary(db).get(remote.series.id) or remote.series
    if _waiting_for_drive(tracked, output_path, series.path) or _waiting_to_unpack(db, tracked, output_path, remote.release is not None):
        return False
    tracked.state = TrackedDownloadState.Importing
    results = tv_files.process_path(db, output_path, ImportMode.AUTO, series, tracked.import_item)
    imported = [r for r in results if r.result == ImportResultType.Imported]
    if len({e.id for r in imported for e in r.decision.local.episodes}) >= max(1, len(remote.episodes)):
        tracked.state = TrackedDownloadState.Imported
        unpack.cleanup(output_path)
        return True
    if imported or not results:
        rows = db.query(HistoryRow).filter_by(download_id=tracked.download_item.download_id.upper()).order_by(HistoryRow.date.desc()).all()
        latest = {}
        for row in rows:
            latest.setdefault(row.episode_id, row.event_type)
        if remote.episodes and all(latest.get(e.id) == HistoryEventType.IMPORTED for e in remote.episodes):
            tracked.state = TrackedDownloadState.Imported
            unpack.cleanup(output_path)
            return True
    tracked.state = TrackedDownloadState.ImportPending
    if not results:
        tracked.warn(f"No files found are eligible for import in {output_path}")
        if remote.release is not None:
            _nothing_to_import(tracked, output_path)
        return False
    if remote.release is not None and imported:
        # Mastarr: some of a grabbed release's episodes went in; the rest weren't wanted (or were no better): done,
        # rather than a manual import (Wanted searches for any still missing)
        tracked.state = TrackedDownloadState.Imported
        unpack.cleanup(output_path)
        return True
    fake = _fake_release(results) if not imported and remote.release is not None else None
    if fake is not None:
        tracked.warn(None, StatusMessage(tracked.download_item.title, [fake]))
        tracked.failure_message = fake
        tracked.fail()
        return False
    if remote.release is not None and _grabbed_not_imported(db, tracked, results):
        return tracked.state == TrackedDownloadState.Imported
    messages = [StatusMessage("One or more episodes expected in this release were not imported or missing from the release", [])]
    messages += [StatusMessage(os.path.basename(r.decision.local.path), r.errors) for r in results if r.result != ImportResultType.Imported and r.decision.local is not None]
    tracked.warn(None, *messages)
    _import_failed(db, tracked)
    return False


def _retry_later(tracked: TrackedDownload) -> None:
    """Mastarr: the import ran and didn't finish: not tried again for a while (IMPORT_RETRY)."""
    tracked.failed_imports += 1
    wait = min(IMPORT_RETRY * 2 ** (tracked.failed_imports - 1), IMPORT_RETRY_MAX)
    tracked.retry_import_at = time.monotonic() + wait


def import_due(tracked: TrackedDownload) -> bool:
    """Mastarr: whether a pending import may run now, or is waiting after one that failed (`_retry_later`)."""
    return time.monotonic() >= tracked.retry_import_at


def _import_failed(db: Session, tracked: TrackedDownload) -> None:
    """The import ran and didn't finish: blocked as in Radarr, and not tried again for a while."""
    _retry_later(tracked)
    _set_import_blocked(db, tracked)


def _set_import_blocked(db: Session, tracked: TrackedDownload) -> None:
    """SetStateToImportBlocked (+ ManualInteractionRequiredEvent as an in-app notification)."""
    tracked.state = TrackedDownloadState.ImportBlocked
    if not tracked.has_notified_manual_interaction_required:
        tracked.has_notified_manual_interaction_required = True
        from mastarr import notifications

        reasons = "; ".join(m for s in tracked.status_messages for m in s.messages if m)
        notifications.notify_admins(db, "manual_import", "Manual import required", f"{tracked.download_item.title}: {reasons}", link="/activity/queue")


# -- FailedDownloadService -----------------------------------------------------------------------------------------------


def failed_check(db: Session, tracked: TrackedDownload) -> None:
    """FailedDownloadService.Check."""
    if tracked.state not in (TrackedDownloadState.Downloading, TrackedDownloadState.ImportBlocked):
        return
    item = tracked.download_item
    if item.is_encrypted or item.status == DownloadItemStatus.FAILED:
        if not _grab_history(db, item.download_id):
            tracked.warn(
                "Download is encrypted and wasn't grabbed by Mastarr, skipping automatic download handling"
                if item.is_encrypted
                else "Download has failed wasn't grabbed by Mastarr, skipping automatic download handling"
            )
            return
        tracked.state = TrackedDownloadState.FailedPending
        return
    _errored_check(db, tracked)


ERROR_STATES = frozenset({"error", "missingFiles"})


def _errored_check(db: Session, tracked: TrackedDownload) -> None:
    """Mastarr (spec: failed download handling "on an error or a stall"): Radarr only warns about qBittorrent's error
    and missingFiles states. A grabbed download that stays in one for the stall timeout fails like any other."""
    item = tracked.download_item
    if item.state not in ERROR_STATES:
        tracked.error_since = None
        return
    if item.state == "missingFiles" and not item.output_path.is_empty and offline.drive_down(item.output_path.full_path) is not None:
        # the client can't see its files because the drive is down, not because the download is broken
        tracked.error_since = None
        return
    now = stamp()
    tracked.error_since = tracked.error_since or now
    tools = settings.get(db, TorrentToolsSettings)
    protected = {t.strip().lower() for t in tools.protected_tags.split(",") if t.strip()}
    minutes = tools.stalled_minutes
    if not minutes or any(t.lower() in protected for t in item.tags) or now - tracked.error_since < timedelta(minutes=minutes):
        return
    if not _grab_history(db, item.download_id):
        return
    tracked.failure_message = f"{item.message or 'qBittorrent is reporting an error'} for {minutes} min"
    tracked.fail()  # removable, so "Remove failed downloads" clears it from qBittorrent


def process_failed(db: Session, tracked: TrackedDownload) -> Redownload | None:
    """FailedDownloadService.ProcessFailed. Returns the search to queue, if any."""
    if tracked.state != TrackedDownloadState.FailedPending:
        return None
    grabs = _grab_history(db, tracked.download_item.download_id)
    if not grabs:
        return None
    failure = "Failed download detected"
    item = tracked.download_item
    if item.is_encrypted:
        failure = "Encrypted download detected"
    elif item.status == DownloadItemStatus.FAILED and item.message and item.message.strip():
        failure = item.message
    elif tracked.failure_message:
        failure = tracked.failure_message
    tracked.state = TrackedDownloadState.Failed
    return publish_download_failed(db, grabs, failure, tracked.download_item.download_id, force_redownload=tracked.archive_failed and rar_search_again(db))


def rar_search_again(db: Session) -> bool:
    """Torrent tools' "Search again after deleting a RAR release"."""
    return settings.get(db, TorrentToolsSettings).rar_search_again


# What RedownloadFailedDownloadService queues: (command name, body)
Redownload = tuple[str, dict[str, Any]]


def publish_download_failed(
    db: Session, grabs: list[HistoryRow], message: str, torrent_hash: str | None, skip_redownload: bool = False, force_redownload: bool = False
) -> Redownload | None:
    """DownloadFailedEvent handlers: history (per episode for TV), blocklist, the grab row, and RedownloadFailedDownloadService.
    `force_redownload` (Mastarr, a RAR release): search again whatever Settings > Download Clients says."""
    grab = grabs[0]
    data = dict(grab.data or {})
    episode_ids = sorted({g.episode_id for g in grabs if g.episode_id})
    for episode_id in episode_ids or [None]:
        history.record(
            db,
            HistoryEventType.FAILED,
            grab.source_title,
            media_type=grab.media_type or "movie",
            quality=grab.quality,
            download_id=grab.download_id,
            movie_id=grab.movie_id,
            series_id=grab.series_id,
            episode_id=episode_id,
            data={**{k: data.get(k) for k in ("indexer", "download_client", "release_source", "size")}, "message": message},
        )
    blocklist.handle_download_failed(
        db, grab.movie_id, grab.source_title, grab.quality, data, message, torrent_hash or grab.download_id, series_id=grab.series_id, episode_ids=episode_ids
    )
    for row in db.query(GrabRow).filter_by(download_id=grab.download_id).all():
        row.status, row.message = "failed", message[:2000]
    db.flush()
    if skip_redownload or not (grab.movie_id or grab.series_id):
        return None
    config = settings.get(db, DownloadClientsConfig)
    if not force_redownload and not config.auto_redownload_failed:
        return None
    if not force_redownload and data.get("release_source") == "interactiveSearch" and not config.auto_redownload_failed_from_interactive_search:
        return None
    if grab.series_id:
        return "episode_search", {"series_id": grab.series_id, "episode_ids": episode_ids, "user_invoked": False}
    return "movies_search", {"movie_ids": [grab.movie_id], "user_invoked": False}


def push_redownload(redownload: Redownload | None) -> None:
    if redownload is None:
        return
    from mastarr.commands import commands

    try:
        commands.push(redownload[0], redownload[1], trigger="system")
    except (RuntimeError, KeyError):
        log.warning("Couldn't queue a search for the failed download")


def handle_removed_by_tools(db: Session, download_id: str, reason: str, force_redownload: bool = False) -> Redownload | None:
    """Mastarr: a download the qBittorrent tools removed (stalled, slow, RAR) fails like Radarr's failed downloads.
    `force_redownload`: a RAR release, searched again whatever Settings > Download Clients says."""
    grabs = _grab_history(db, download_id)
    tracked = tracked_downloads.find(download_id)
    if tracked is not None:
        tracked.state = TrackedDownloadState.Failed
    if not grabs:
        return None
    return publish_download_failed(db, grabs, reason, download_id, force_redownload=force_redownload)


def search_again_for(db: Session, client_id: int, item: DownloadClientItem, reason: str) -> Redownload | None:
    """Mastarr: a download Mastarr didn't grab that the RAR guard deleted: when it matches a library movie or episodes,
    blocklist the release (so the search doesn't find it again) and search for them."""
    tracked = tracked_downloads.find(item.download_id) or tracked_downloads.track(db, client_id, item)
    tracked.state = TrackedDownloadState.Failed
    data = {"size": item.total_size, "protocol": "torrent"}
    if tracked.remote_movie is not None and tracked.remote_movie.movie is not None:
        parsed = tracked.remote_movie.parsed
        quality = parsed.quality.to_dict() if parsed is not None and parsed.quality is not None else None
        blocklist.handle_download_failed(db, tracked.remote_movie.movie.id, item.title, quality, data, reason, item.download_id)
        return "movies_search", {"movie_ids": [tracked.remote_movie.movie.id], "user_invoked": False}
    remote = tracked.remote_episode
    if remote is not None and remote.series is not None and remote.episodes:
        quality = remote.parsed.quality.to_dict() if remote.parsed is not None and remote.parsed.quality is not None else None
        episode_ids = [e.id for e in remote.episodes]
        blocklist.handle_download_failed(db, None, item.title, quality, data, reason, item.download_id, series_id=remote.series.id, episode_ids=episode_ids)
        return "episode_search", {"series_id": remote.series.id, "episode_ids": episode_ids, "user_invoked": False}
    return None


def mark_as_failed(db: Session, download_id: str, skip_redownload: bool = False) -> Redownload | None:
    """FailedDownloadService.MarkAsFailed (queue "remove and blocklist")."""
    grabs = _grab_history(db, download_id)
    tracked = tracked_downloads.find(download_id)
    if tracked is not None:
        tracked.state = TrackedDownloadState.Failed
    if not grabs:
        return None
    return publish_download_failed(db, grabs, "Manually marked as failed", download_id, skip_redownload)


def ignore(db: Session, download_id: str) -> bool:
    """IgnoredDownloadService.IgnoreDownload."""
    tracked = tracked_downloads.find(download_id)
    if tracked is None or tracked.remote_movie is None or tracked.remote_movie.movie is None:
        return False
    history.record(
        db,
        HistoryEventType.IGNORED,
        tracked.download_item.title,
        media_type="movie",
        quality=tracked.remote_movie.parsed.quality.to_dict() if tracked.remote_movie.parsed and tracked.remote_movie.parsed.quality else None,
        download_id=download_id.upper(),
        movie_id=tracked.remote_movie.movie.id,
        data={"message": "Manually ignored"},
    )
    tracked.state = TrackedDownloadState.Ignored
    return True


def stamp() -> datetime:
    return utcnow()
