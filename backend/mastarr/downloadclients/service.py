"""Download client service: definitions, grabbing, the live queue and health checks.

Grabbing follows Radarr src/NzbDrone.Core/Download/DownloadService.DownloadReport (2 grabs/second per host,
indexer and client success/failure recording) and Indexers/SeedConfigProvider (seed goals from the indexer).
The queue is Radarr's DownloadMonitoringService loop reduced to what phase 4 needs: poll the client,
record client failures with backoff, and push the items over the realtime channel.
Health checks port HealthCheck/Checks/{DownloadClientCheck,DownloadClientStatusCheck}.cs.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import regex
from sqlalchemy.orm import Session

from mastarr import health, history, notifications
from mastarr import settings as app_settings
from mastarr.db import utcnow
from mastarr.downloadclients import remote_path_mappings, status
from mastarr.downloadclients.base import DownloadClientDefinition, TorrentClient
from mastarr.downloadclients.deluge.client import Deluge
from mastarr.downloadclients.exceptions import DownloadClientException, GrabException
from mastarr.downloadclients.models import TorrentSeedConfiguration, TransferInfo
from mastarr.downloadclients.qbittorrent.client import QBittorrent, item_to_dict
from mastarr.downloadclients.settings import (
    ClientSettings,
    DelugeSettings,
    QBittorrentSettings,
    TransmissionSettings,
)
from mastarr.downloadclients.transmission.client import Transmission
from mastarr.health import HealthResult, HealthType
from mastarr.indexers import service as indexer_service
from mastarr.indexers import status as indexer_status
from mastarr.indexers.base import db_call
from mastarr.indexers.describe import describe_release
from mastarr.indexers.exceptions import (
    ReleaseDownloadException,
    ReleaseUnavailableException,
    TooManyRequestsException,
)
from mastarr.indexers.http import rate_limiter
from mastarr.indexers.release import ReleaseInfo
from mastarr.models import DownloadClientRow, GrabRow, HistoryEventType, IndexerRow
from mastarr.realtime import broker
from mastarr.settings.secrets import (
    decrypt_model,
    encrypt_model,
    merge_model,
    public_model,
)
from mastarr.settings.sections import DownloadClientsConfig, TorrentToolsSettings

log = logging.getLogger(__name__)

IMPLEMENTATIONS: dict[str, tuple[type[TorrentClient], type[ClientSettings]]] = {
    "QBittorrent": (QBittorrent, QBittorrentSettings),
    "Transmission": (Transmission, TransmissionSettings),
    "Deluge": (Deluge, DelugeSettings),
}
# Mastarr used to tag every grab mastarr-<grab id> in qBittorrent; downloads are matched by info hash now (as Radarr
# does), and the tags still on older torrents are only read, until "Remove Mastarr's tags" clears them.
GRAB_TAG = regex.compile(r"^mastarr-(\d+)$")


class UnknownImplementationError(ValueError):
    pass


# -- definitions ------------------------------------------------------------------------------------


def settings_model(implementation: str) -> type[ClientSettings]:
    try:
        return IMPLEMENTATIONS[implementation][1]
    except KeyError as e:
        raise UnknownImplementationError(f"Unknown download client: {implementation}") from e


def decrypt_settings(implementation: str, stored: dict[str, Any]) -> ClientSettings:
    return decrypt_model(settings_model(implementation), stored)


def encrypt_settings(value: ClientSettings) -> dict[str, Any]:
    return encrypt_model(value)


def public_settings(value: ClientSettings) -> dict[str, Any]:
    return public_model(value)


def merge_settings(implementation: str, stored: dict[str, Any] | None, payload: dict[str, Any]) -> ClientSettings:
    return merge_model(settings_model(implementation), stored, payload)


def to_definition(row: DownloadClientRow) -> DownloadClientDefinition:
    return DownloadClientDefinition(
        id=row.id,
        name=row.name,
        implementation=row.implementation,
        settings=decrypt_settings(row.implementation, row.settings),
        enable=row.enable,
        priority=row.priority,
        remove_completed_downloads=row.remove_completed_downloads,
        remove_failed_downloads=row.remove_failed_downloads,
        tags=tuple(row.tags or ()),
    )


def build(definition: DownloadClientDefinition, db: Session | None = None) -> TorrentClient:
    cls = IMPLEMENTATIONS[definition.implementation][0]
    protected = protected_tags(app_settings.get(db, TorrentToolsSettings)) if db is not None else frozenset()
    return cls(definition, remote_path_mappings.mapper(db), protected_tags=protected)


def protected_tags(tools: TorrentToolsSettings) -> frozenset[str]:
    return frozenset(t.strip().lower() for t in tools.protected_tags.split(",") if t.strip())


def load_definition(db: Session) -> DownloadClientDefinition | None:
    """The download client to use: the enabled one with the best priority (single client for now)."""
    row = db.query(DownloadClientRow).filter_by(enable=True).order_by(DownloadClientRow.priority, DownloadClientRow.id).first()
    return to_definition(row) if row is not None else None


# -- the live queue -----------------------------------------------------------------------------------


@dataclass
class QueueSnapshot:
    configured: bool = False
    client_id: int | None = None
    client_name: str | None = None
    client_type: str | None = None  # QBittorrent, Transmission, Deluge
    items: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    blocked_until: datetime | None = None
    updated_at: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "configured": self.configured,
            "client_id": self.client_id,
            "client_name": self.client_name,
            "client_type": self.client_type,
            "items": self.items,
            "error": self.error,
            "blocked_until": self.blocked_until.isoformat() if self.blocked_until else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


_snapshot = QueueSnapshot()
_last_published: str | None = None

# What's left of QBitTools's watchdog in a container: Mastarr can't restart a torrent client running outside it, so it tells
# the admins when the client hasn't answered for this long, and when it answers again.
UNANSWERED_ALERT = timedelta(minutes=2)
_unanswered_since: datetime | None = None
_unanswered_alerted = False


def current_queue() -> QueueSnapshot:
    return _snapshot


def reset_queue() -> None:
    global _snapshot, _last_published
    from mastarr.downloadclients.tracking import tracked_downloads

    _snapshot = QueueSnapshot()
    _last_published = None
    _watch_client(None, None)
    tracked_downloads.reset()


def grab_to_dict(row: GrabRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "created_at": row.created_at.isoformat(),
        "status": row.status,
        "message": row.message,
        "media_type": row.media_type,
        "title": row.title,
        "indexer_id": row.indexer_id,
        "indexer": row.indexer,
        "size": row.size,
        "info_url": row.info_url,
        "categories": row.categories,
        "indexer_flags": row.indexer_flags,
        "quality": row.quality,
        "download_client": row.download_client,
        "download_id": row.download_id,
        "rejections_overridden": row.rejections_overridden,
    }


def _grabs_for(db: Session, items: list[Any]) -> tuple[dict[int, GrabRow], dict[str, GrabRow]]:
    ids = {int(m.group(1)) for item in items for t in item.tags if (m := GRAB_TAG.match(t))}
    hashes = {item.download_id for item in items}
    rows = db.query(GrabRow).filter((GrabRow.id.in_(ids)) | (GrabRow.download_id.in_(hashes))).order_by(GrabRow.id).all() if (ids or hashes) else []
    return {r.id: r for r in rows}, {r.download_id: r for r in rows if r.download_id}  # a torrent grabbed again: the latest


def queue_entry(item: Any, settings: ClientSettings, by_id: dict[int, GrabRow], by_hash: dict[str, GrabRow]) -> dict[str, Any]:
    entry = item_to_dict(item)
    grab = next((by_id[int(m.group(1))] for t in item.tags if (m := GRAB_TAG.match(t)) and int(m.group(1)) in by_id), None)
    grab = grab or by_hash.get(item.download_id)
    media_type = grab.media_type if grab is not None else None
    if media_type is None:
        if item.category and item.category == settings.tv_category:
            media_type = "tv"
        elif item.category and item.category == settings.movie_category:
            media_type = "movie"
    entry["media_type"] = media_type
    entry["grab"] = grab_to_dict(grab) if grab is not None else None
    return entry


def download_order(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The queue as the client works through it: unfinished downloads in its queue order (qBittorrent's # column),
    those without a position after them, newest first, then finished and seeding ones, newest first."""

    def newest(entry: dict[str, Any]) -> str:
        return entry.get("added_on") or ""

    unfinished = [e for e in entries if e.get("status") != "completed"]
    finished = sorted((e for e in entries if e.get("status") == "completed"), key=newest, reverse=True)
    placed = sorted((e for e in unfinished if e.get("queue_position")), key=lambda e: e["queue_position"])
    loose = sorted((e for e in unfinished if not e.get("queue_position")), key=newest, reverse=True)
    return placed + loose + finished


async def refresh_queue() -> QueueSnapshot:
    """One DownloadMonitoringService pass: poll the client and publish the queue if it changed."""
    global _snapshot

    def load(db: Session) -> tuple[DownloadClientDefinition | None, Any]:
        definition = load_definition(db)
        blocked = None
        if definition is not None:
            s = status.get_status(db, definition.id)
            if status.is_disabled(s):
                blocked = (s.disabled_till, s.last_failure_message)
        return definition, blocked

    definition, blocked = await db_call(load)
    snapshot = QueueSnapshot(updated_at=utcnow())
    if definition is not None:
        snapshot.configured = True
        snapshot.client_id, snapshot.client_name, snapshot.client_type = definition.id, definition.name, definition.implementation
        if blocked is not None:
            # GetDownloadClients(filterBlockedClients: true): blocked clients aren't polled until the backoff ends.
            snapshot.blocked_until = blocked[0]
            snapshot.error = blocked[1] or "Unavailable due to recent failures"
            snapshot.items = _snapshot.items if _snapshot.client_id == definition.id else []
        else:
            client = await db_call(lambda db: build(definition, db))
            try:
                items = await client.get_items()
                await db_call(status.record_success, definition.id)
                # QBitTools qBittorrent tools: stalled/slow flags, automatic removal, the RAR guard.
                from mastarr.torrenttools.service import tools

                flags, removed = await tools.on_queue(client, items)
                items = [i for i in items if i.download_id not in removed]

                def join(db: Session) -> list[dict[str, Any]]:
                    from mastarr.downloadclients.processing import track_items

                    tracked = track_items(db, definition.id, items)
                    by_id, by_hash = _grabs_for(db, items)
                    return [
                        queue_entry(i, definition.settings, by_id, by_hash) | {"flag": flags.get(i.download_id), "tracked": tracked.get(i.download_id)}
                        for i in items
                    ]

                snapshot.items = download_order(await db_call(join))
            except Exception as e:  # noqa: BLE001
                # TODO(ref): Stop tracking items for the offline client (Radarr's TODO too)
                message = str(e) or type(e).__name__
                await db_call(status.record_failure, definition.id, message)
                log.warning("Unable to retrieve queue and history items from %s: %s", definition.name, message)
                snapshot.error = message
                snapshot.items = _snapshot.items if _snapshot.client_id == definition.id else []
    _snapshot = snapshot
    _publish(snapshot)
    await _alert_unanswered(definition, snapshot)
    return snapshot


def _watch_client(failing_since: datetime | None, alerted: bool | None) -> None:
    global _unanswered_since, _unanswered_alerted
    _unanswered_since, _unanswered_alerted = failing_since, bool(alerted)


async def _alert_unanswered(definition: DownloadClientDefinition | None, snapshot: QueueSnapshot) -> None:
    kind = IMPLEMENTATIONS[definition.implementation][0].name if definition is not None else ""
    if definition is None or snapshot.error is None:
        if _unanswered_alerted and definition is not None:
            await notifications.alert("download_client", f"{kind} is answering again", "Downloads and grabs carry on.", level="success", link="/activity/queue")
        _watch_client(None, False)
        return
    now = snapshot.updated_at or utcnow()
    since = _unanswered_since or now
    _watch_client(since, _unanswered_alerted)
    if not _unanswered_alerted and now - since >= UNANSWERED_ALERT:
        _watch_client(since, True)
        minutes = int((now - since).total_seconds() // 60)
        await notifications.alert(
            "download_client",
            f"{kind} isn't answering",
            f"No answer for {minutes} minutes ({snapshot.error}). Mastarr runs in its own container and can't restart it: check {kind} on the computer it runs on.",
            level="critical",
            link="/settings/download-client",
        )


def _publish(snapshot: QueueSnapshot) -> None:
    global _last_published
    payload = snapshot.to_dict()
    fingerprint = json.dumps({k: v for k, v in payload.items() if k != "updated_at"}, sort_keys=True, default=str)
    if fingerprint != _last_published:
        _last_published = fingerprint
        broker.publish("queue.updated", payload, audience="admin")


def _queued(download_id: str) -> dict[str, Any]:
    item = next((i for i in _snapshot.items if i["download_id"] == download_id.upper()), None)
    if item is None:
        raise KeyError(download_id)
    return item


async def _client() -> TorrentClient:
    client = await client_or_none()
    if client is None:
        raise GrabException("No download client is configured")
    return client


async def client_or_none() -> TorrentClient | None:
    """The configured download client, ready to use, or None."""

    def load(db: Session) -> TorrentClient | None:
        definition = load_definition(db)
        return build(definition, db) if definition is not None else None

    return await db_call(load)


async def pause(download_id: str) -> None:
    _queued(download_id)
    await (await _client()).pause_item(download_id)


async def resume(download_id: str) -> None:
    _queued(download_id)
    await (await _client()).resume_item(download_id)


async def move_to_top(download_ids: list[str]) -> None:
    for download_id in download_ids:
        _queued(download_id)
    await (await _client()).move_to_top(download_ids)


async def pause_all() -> None:
    await (await _client()).pause_all()


async def resume_all() -> None:
    await (await _client()).resume_all()


async def transfer() -> TransferInfo:
    return await (await _client()).transfer()


async def set_slow_mode(on: bool, download_limit: int | None = None, upload_limit: int | None = None) -> None:
    await (await _client()).set_slow_mode(on, download_limit, upload_limit)


async def remove(download_id: str, delete_data: bool) -> None:
    _queued(download_id)
    await (await _client()).remove_item(download_id, delete_data)


# -- grabbing ---------------------------------------------------------------------------------------


@dataclass
class GrabResult:
    grab: dict[str, Any]
    download_id: str | None


async def grab(
    guid: str,
    media_type: str | None = None,
    overridden_rejections: list[str] | None = None,
    movie_id: int | None = None,
    release_source: str = "interactiveSearch",
    series_id: int | None = None,
    episode_ids: list[int] | None = None,
) -> GrabResult:
    """Grab a release from a recent search (Radarr ReleaseController.Create)."""
    release = indexer_service.find_release(guid)
    if release is None:
        raise GrabException("Release not found. Search again; results are kept for 30 minutes.")
    extra: dict[str, Any] = {}
    if movie_id is not None:
        extra = await db_call(lambda db: _movie_grab_data(db, movie_id, release))
    return await download_release(release, media_type, overridden_rejections, movie_id, release_source, extra, series_id, episode_ids)


def _movie_grab_data(db: Session, movie_id: int, release: ReleaseInfo) -> dict[str, Any]:
    """The custom format score and match type an interactive grab for a library movie records."""
    from mastarr.customformats import calculation
    from mastarr.movies.library import MovieLibrary

    movie = MovieLibrary(db).get(movie_id)
    if movie is None:
        raise GrabException("Movie not found")
    formats = MovieLibrary(db).formats()
    parsed = calculation.movie_parse(release.title)
    source = calculation.movie_input(parsed, release.size, int(release.movie_flags()), list(parsed.languages), title_year=movie.year, original_language=movie.metadata.original_language)
    score = movie.quality_profile.calculate_custom_format_score(calculation.parse_custom_formats(source, formats))
    return {"custom_format_score": score, "movie_match_type": "Id"}


async def download_release(
    release: ReleaseInfo,
    media_type: str | None = None,
    overridden_rejections: list[str] | None = None,
    movie_id: int | None = None,
    release_source: str | None = None,
    extra_history: dict[str, Any] | None = None,
    series_id: int | None = None,
    episode_ids: list[int] | None = None,
) -> GrabResult:
    """DownloadService.DownloadReport: send the release to the download client and record the grab."""

    def load(db: Session) -> tuple[DownloadClientDefinition | None, Any, str]:
        row = db.get(IndexerRow, release.indexer_id)
        indexer_definition = indexer_service.to_definition(row) if row is not None else None
        timezone = indexer_service.load_definitions(db, None, False)[1]
        return load_definition(db), indexer_definition, timezone

    definition, indexer_definition, timezone = await db_call(load)
    if definition is None:
        raise GrabException("Torrent download client isn't configured yet")
    indexer = indexer_service.build(indexer_definition, timezone) if indexer_definition is not None else None
    described = describe_release(release, media_type)
    media_type = described["media_type"]

    # SeedConfigProvider: seed goals come from the indexer's settings
    seed = None
    if indexer_definition is not None:
        s = indexer_definition.settings
        seed = TorrentSeedConfiguration(ratio=s.seed_ratio, seed_time=timedelta(minutes=s.seed_time) if s.seed_time is not None else None)

    def create(db: Session) -> int:
        row = GrabRow(
            status="pending",
            media_type=media_type,
            title=release.title,
            guid=release.guid,
            indexer_id=release.indexer_id or None,
            indexer=release.indexer,
            size=release.size,
            info_url=release.info_url,
            categories=release.categories,
            indexer_flags=release.indexer_flags,
            quality=described["quality"],
            download_client_id=definition.id,
            download_client=definition.name,
            protocol=release.download_protocol,
            rejections_overridden=list(overridden_rejections or []),
            movie_id=movie_id,
            series_id=series_id,
            episode_ids=list(episode_ids or []),
            release_source=release_source,
            publish_date=release.publish_date if release.publish_date.year > 1 else None,
        )
        db.add(row)
        db.flush()
        return row.id

    grab_id = await db_call(create)
    client = await db_call(lambda db: build(definition, db))

    # Limit grabs to 2 per second.
    if release.download_url and not release.download_url.startswith("magnet:"):
        await rate_limiter.wait_and_pulse(f"grab:{urlsplit(release.download_url).hostname}", 2.0)

    try:
        download_id = await client.download(release, indexer, definition.settings.category_for(media_type), [], seed, media_type=media_type)
    except ReleaseUnavailableException as e:
        log.debug("Release %s no longer available on indexer.", release.title)
        await _fail_grab(grab_id, "Release is no longer available on the indexer")
        raise GrabException("Release is no longer available on the indexer") from e
    except ReleaseDownloadException as e:
        cause = e.__cause__
        retry = cause.retry_after if isinstance(cause, TooManyRequestsException) and cause.retry_after > timedelta(0) else timedelta(0)
        message = f"Downloading the torrent failed: {cause or e}"
        await db_call(indexer_status.record_failure, release.indexer_id, retry, message)
        await _fail_grab(grab_id, message)
        raise GrabException(message) from e
    except DownloadClientException as e:
        message = f"{definition.name}: {e}"
        await _fail_grab(grab_id, message)
        raise GrabException(message) from e

    await db_call(status.record_success, definition.id)
    await db_call(indexer_status.record_success, release.indexer_id)

    def finish(db: Session) -> dict[str, Any]:
        row = db.get(GrabRow, grab_id)
        row.status = "grabbed"  # type: ignore[union-attr]
        row.download_id = download_id  # type: ignore[union-attr]
        db.flush()
        # HistoryService.Handle(MovieGrabbedEvent / EpisodeGrabbedEvent: one row per episode)
        for episode_id in episode_ids or [None]:
            _record_grab(db, release, described, media_type, download_id, movie_id, series_id, episode_id, definition.name, grab_id, release_source, extra_history)
        return grab_to_dict(row)  # type: ignore[arg-type]

    grabbed = await db_call(finish)
    log.info("Report sent to %s from indexer %s. %s", definition.name, release.indexer, release.title)
    broker.publish("grab.created", grabbed, audience="admin")
    from mastarr.downloadclients.monitor import monitor  # cycles at import time
    from mastarr.torrenttools.service import tools

    tools.order_soon()
    monitor.wake()  # automatic grabs (searches, RSS, requests) show in the queue at once, as manual ones do
    return GrabResult(grabbed, download_id)


def _record_grab(
    db: Session,
    release: ReleaseInfo,
    described: dict[str, Any],
    media_type: str | None,
    download_id: str | None,
    movie_id: int | None,
    series_id: int | None,
    episode_id: int | None,
    client_name: str,
    grab_id: int,
    release_source: str | None,
    extra_history: dict[str, Any] | None,
) -> None:
    history.record(
        db,
        HistoryEventType.GRABBED,
        release.title,
        media_type=media_type,
        quality=described["quality"],
        download_id=download_id,
        movie_id=movie_id,
        series_id=series_id,
        episode_id=episode_id,
        data={
            "indexer": release.indexer,
            "indexer_id": release.indexer_id,
            "download_client": client_name,
            "size": release.size,
            "release_group": described.get("release_group"),
            "info_url": release.info_url,
            "grab_id": grab_id,
            "protocol": release.download_protocol,
            "published_date": release.publish_date.isoformat() if release.publish_date.year > 1 else None,
            "indexer_flags": int(release.tv_flags() if media_type == "tv" else release.movie_flags()),
            "release_source": release_source,
            "tmdb_id": release.tmdb_id or None,
            "imdb_id": release.imdb_id or None,
            **(extra_history or {}),
        },
    )


async def _fail_grab(grab_id: int, message: str) -> None:
    def fail(db: Session) -> None:
        row = db.get(GrabRow, grab_id)
        if row is not None:
            row.status = "failed"
            row.message = message[:2000]
            db.flush()

    await db_call(fail)


def queue_poll_interval(db: Session) -> int:
    return app_settings.get(db, DownloadClientsConfig).queue_poll_interval


# -- health checks ----------------------------------------------------------------------------------


@health.register
def download_client_check(db: Session) -> list[HealthResult]:
    """DownloadClientCheck (uses the queue monitor's last poll instead of calling the client again)."""
    clients = db.query(DownloadClientRow).filter_by(enable=True).all()
    if not clients:
        return [HealthResult("DownloadClientCheck", HealthType.WARNING, "No download client is available", "/settings/download-client")]
    snapshot = _snapshot
    if snapshot.error and snapshot.blocked_until is None and snapshot.client_name:
        return [HealthResult("DownloadClientCheck", HealthType.ERROR, f"Unable to communicate with {snapshot.client_name}. {snapshot.error}", "/settings/download-client")]
    return []


@health.register
def download_client_status_check(db: Session) -> list[HealthResult]:
    enabled = db.query(DownloadClientRow).filter_by(enable=True).all()
    blocked = {s.provider_id for s in status.get_blocked_providers(db)}
    backoff = [r for r in enabled if r.id in blocked]
    if not backoff:
        return []
    if len(backoff) == len(enabled):
        return [HealthResult("DownloadClientStatusCheck", HealthType.ERROR, "All download clients are unavailable due to failures", "/settings/download-client")]
    names = ", ".join(r.name for r in backoff)
    return [HealthResult("DownloadClientStatusCheck", HealthType.WARNING, f"Download clients unavailable due to failures: {names}", "/settings/download-client")]
