"""Download client (admin): CRUD, test, remote path mappings, the live queue and grabs.

Mirrors Radarr's /api/v3/downloadclient (test on save unless forceSave), /remotepathmapping, /queue
and POST /release (grab a release from a recent search).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db
from mastarr.downloadclients import remote_path_mappings as rpm
from mastarr.downloadclients import service
from mastarr.downloadclients import status as client_status
from mastarr.downloadclients.exceptions import DownloadClientException, GrabException
from mastarr.downloadclients.monitor import monitor
from mastarr.downloadclients.base import DownloadClientDefinition
from mastarr.downloadclients.qbittorrent.client import QBittorrent
from mastarr.downloadclients.qbittorrent.proxy import QueueingDisabledException
from mastarr.indexers.base import db_call
from mastarr.models import DownloadClientRow, DownloadClientStatusRow
from mastarr.realtime import broker
from mastarr.torrenttools.service import tools

router = APIRouter(tags=["downloads"])

Implementation = Literal["QBittorrent", "Transmission", "Deluge"]

IMPLEMENTATION_INFO: dict[str, dict[str, str]] = {
    "QBittorrent": {
        "name": "qBittorrent",
        "description": "qBittorrent 4.1 or later, through its Web UI (Tools > Options > Web UI). Mastarr's torrent tools work with qBittorrent only.",
        "info_link": "https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-4.1)",
    },
    "Transmission": {
        "name": "Transmission",
        "description": "Transmission 2.40 or later, with remote access on (Preferences > Remote). Categories are labels on Transmission 4.",
        "info_link": "https://github.com/transmission/transmission/blob/main/docs/rpc-spec.md",
    },
    "Deluge": {
        "name": "Deluge",
        "description": "Deluge through its web UI, with the Label plugin on for categories.",
        "info_link": "https://deluge.readthedocs.io/en/latest/reference/web.html",
    },
}


class DownloadClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    implementation: Implementation = "QBittorrent"
    enable: bool = True
    priority: int = Field(1, ge=1, le=50)
    remove_completed_downloads: bool = True
    remove_failed_downloads: bool = True
    settings: dict[str, Any] = Field(default_factory=dict)
    tags: list[int] = Field(default_factory=list)


class DownloadClientTestIn(DownloadClientIn):
    id: int | None = None


class ClientStatusOut(BaseModel):
    download_client_id: int
    initial_failure: datetime | None
    most_recent_failure: datetime | None
    escalation_level: int
    disabled_till: datetime | None
    last_failure_message: str | None


class DownloadClientOut(BaseModel):
    id: int
    name: str
    implementation: str
    enable: bool
    priority: int
    remove_completed_downloads: bool
    remove_failed_downloads: bool
    settings: dict[str, Any]
    tags: list[int]
    protocol: str
    status: ClientStatusOut | None
    created_at: datetime
    updated_at: datetime


class SchemaOut(BaseModel):
    implementation: str
    name: str
    description: str
    info_link: str
    json_schema: dict[str, Any]
    defaults: dict[str, Any]


class RemotePathMappingIn(BaseModel):
    host: str = Field(min_length=1, max_length=255)
    remote_path: str = Field(min_length=1, max_length=1024)
    local_path: str = Field(min_length=1, max_length=1024)


class RemotePathMappingOut(BaseModel):
    id: int
    host: str
    remote_path: str
    local_path: str


class GrabIn(BaseModel):
    guid: str = Field(min_length=1, max_length=4000)
    media_type: Literal["movie", "tv"] | None = None
    # Interactive search from a library movie or series: the grab is linked to it (and its episodes).
    movie_id: int | None = None
    series_id: int | None = None
    episode_ids: list[int] = Field(default_factory=list)
    # The grab button can override rejections; the reasons are kept on the grab.
    override_rejections: list[str] = Field(default_factory=list)
    # Replace file: once it's in the download client, the file it replaces (the movie's, the episodes') goes to the Recycle Bin
    replace: bool = False


# -- helpers ---------------------------------------------------------------------------------------


def _status_out(row: DownloadClientStatusRow | None) -> ClientStatusOut | None:
    if row is None:
        return None
    return ClientStatusOut(
        download_client_id=row.provider_id,
        initial_failure=row.initial_failure,
        most_recent_failure=row.most_recent_failure,
        escalation_level=row.escalation_level,
        disabled_till=row.disabled_till,
        last_failure_message=row.last_failure_message,
    )


def _client_out(row: DownloadClientRow, status_row: DownloadClientStatusRow | None) -> DownloadClientOut:
    try:
        settings = service.public_settings(service.decrypt_settings(row.implementation, row.settings))
    except ValidationError:
        settings = {k: v for k, v in (row.settings or {}).items() if not str(v).startswith("enc:")}
    return DownloadClientOut(
        id=row.id,
        name=row.name,
        implementation=row.implementation,
        enable=row.enable,
        priority=row.priority,
        remove_completed_downloads=row.remove_completed_downloads,
        remove_failed_downloads=row.remove_failed_downloads,
        settings=settings,
        tags=list(row.tags or []),
        protocol="torrent",
        status=_status_out(status_row),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validation_error(exc: ValidationError) -> HTTPException:
    errors = [{"field": ".".join(str(p) for p in e["loc"]) or "settings", "message": e["msg"]} for e in exc.errors(include_url=False)]
    return HTTPException(422, errors)


def _load_row(db: Session, client_id: int) -> DownloadClientRow:
    row = db.get(DownloadClientRow, client_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Download client not found")
    return row


def _check_unique_name(db: Session, name: str, client_id: int | None) -> None:
    clash = db.query(DownloadClientRow).filter(DownloadClientRow.name == name, DownloadClientRow.id != (client_id or 0)).first()
    if clash is not None:
        raise HTTPException(422, [{"field": "name", "message": "Should be unique"}])


async def _stored(client_id: int | None, implementation: str) -> dict[str, Any] | None:
    def load(db: Session) -> dict[str, Any] | None:
        if not client_id:
            return None
        row = db.get(DownloadClientRow, client_id)
        return dict(row.settings) if row is not None and row.implementation == implementation else None

    return await db_call(load)


def _definition(body: DownloadClientIn, client_id: int | None, stored: dict[str, Any] | None) -> DownloadClientDefinition:
    try:
        settings = service.merge_settings(body.implementation, stored, body.settings)
    except ValidationError as exc:
        raise _validation_error(exc) from exc
    return DownloadClientDefinition(
        id=client_id or 0,
        name=body.name,
        implementation=body.implementation,
        settings=settings,
        enable=body.enable,
        priority=body.priority,
        remove_completed_downloads=body.remove_completed_downloads,
        remove_failed_downloads=body.remove_failed_downloads,
        tags=tuple(body.tags),
    )


async def _test(definition: DownloadClientDefinition) -> list[dict[str, Any]]:
    """DownloadClientFactory.Test: records success or failure for saved clients."""
    client = await db_call(lambda db: service.build(definition, db))
    failures = [f.to_dict() for f in await client.test()]
    if definition.id > 0:
        if any(not f["is_warning"] for f in failures):
            await db_call(client_status.record_failure, definition.id, failures[0]["message"])
        else:
            await db_call(client_status.record_success, definition.id)
    return failures


def _raise_on_failures(failures: list[dict[str, Any]]) -> None:
    if any(not f["is_warning"] for f in failures):
        raise HTTPException(400, failures)


# -- download clients --------------------------------------------------------------------------------


# -- the client as a whole (Mastarr's download clients panel, after Mediarium) -------------------------------


def _transfer_out(info: Any, name: str) -> dict[str, Any]:
    return {"client": name, **asdict(info)}


async def _client_action(action: Any, *args: Any) -> dict[str, Any]:
    client = await service.client_or_none()
    if client is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No download client is configured")
    try:
        if action is not None:
            await action(*args)
        return _transfer_out(await service.transfer(), client.definition.name)
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.get("/downloadclient/transfer")
async def client_transfer(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Speeds, limits and slow mode (alternative speed limits) of the download client."""
    return await _client_action(None)


@router.post("/downloadclient/pause-all")
async def client_pause_all(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    result = await _client_action(service.pause_all)
    monitor.wake()
    return result


@router.post("/downloadclient/resume-all")
async def client_resume_all(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    result = await _client_action(service.resume_all)
    monitor.wake()
    return result


class SlowModeIn(BaseModel):
    on: bool


@router.put("/downloadclient/slow-mode")
async def client_slow_mode(body: SlowModeIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Turn the client's alternative speed limits on or off by hand (the speed schedule turns them on and off too)."""
    return await _client_action(service.set_slow_mode, body.on)


@router.get("/downloadclient/schema", response_model=list[SchemaOut])
def download_client_schema(_: Principal = Depends(require_admin)) -> list[SchemaOut]:
    out = []
    for key, (_cls, model) in service.IMPLEMENTATIONS.items():
        defaults = {name: f.get_default(call_default_factory=True) for name, f in model.model_fields.items()}
        out.append(SchemaOut(implementation=key, json_schema=model.model_json_schema(), defaults=defaults, **IMPLEMENTATION_INFO[key]))
    return out


@router.get("/downloadclient", response_model=list[DownloadClientOut])
def list_download_clients(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[DownloadClientOut]:
    statuses = {s.provider_id: s for s in client_status.all_statuses(db)}
    rows = db.query(DownloadClientRow).order_by(DownloadClientRow.priority, DownloadClientRow.name).all()
    return [_client_out(r, statuses.get(r.id)) for r in rows]


@router.get("/downloadclient/{client_id}", response_model=DownloadClientOut)
def get_download_client(client_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> DownloadClientOut:
    row = _load_row(db, client_id)
    return _client_out(row, db.query(DownloadClientStatusRow).filter_by(provider_id=row.id).one_or_none())


@router.post("/downloadclient", response_model=DownloadClientOut, status_code=201)
async def create_download_client(body: DownloadClientIn = Body(...), force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> DownloadClientOut:
    await db_call(lambda db: _check_unique_name(db, body.name, None))
    definition = _definition(body, None, None)
    if not force_save:
        _raise_on_failures(await _test(definition))

    def save(db: Session) -> DownloadClientOut:
        _check_unique_name(db, body.name, None)
        row = DownloadClientRow(
            name=body.name,
            implementation=body.implementation,
            enable=body.enable,
            priority=body.priority,
            remove_completed_downloads=body.remove_completed_downloads,
            remove_failed_downloads=body.remove_failed_downloads,
            settings=service.encrypt_settings(definition.settings),
            tags=list(body.tags),
        )
        db.add(row)
        db.flush()
        return _client_out(row, None)

    out = await db_call(save)
    broker.publish("downloadclient.updated", {"id": out.id}, audience="admin")
    monitor.wake()
    return out


@router.put("/downloadclient/{client_id}", response_model=DownloadClientOut)
async def update_download_client(client_id: int, body: DownloadClientIn = Body(...), force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> DownloadClientOut:
    if not await db_call(lambda db: db.get(DownloadClientRow, client_id) is not None):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Download client not found")
    await db_call(lambda db: _check_unique_name(db, body.name, client_id))
    definition = _definition(body, client_id, await _stored(client_id, body.implementation))
    if not force_save and body.enable:
        _raise_on_failures(await _test(definition))

    def save(db: Session) -> DownloadClientOut:
        row = _load_row(db, client_id)
        row.name = body.name
        row.implementation = body.implementation
        row.enable = body.enable
        row.priority = body.priority
        row.remove_completed_downloads = body.remove_completed_downloads
        row.remove_failed_downloads = body.remove_failed_downloads
        row.settings = service.encrypt_settings(definition.settings)
        row.tags = list(body.tags)
        db.flush()
        return _client_out(row, db.query(DownloadClientStatusRow).filter_by(provider_id=row.id).one_or_none())

    out = await db_call(save)
    broker.publish("downloadclient.updated", {"id": out.id}, audience="admin")
    monitor.wake()
    return out


@router.delete("/downloadclient/{client_id}", status_code=204)
def delete_download_client(client_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    row = _load_row(db, client_id)
    db.query(DownloadClientStatusRow).filter_by(provider_id=row.id).delete()
    db.delete(row)
    db.flush()
    broker.publish("downloadclient.deleted", {"id": client_id}, audience="admin")
    monitor.wake()
    return Response(status_code=204)


@router.post("/downloadclient/test")
async def test_download_client(body: DownloadClientTestIn = Body(...), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    definition = _definition(body, body.id, await _stored(body.id, body.implementation))
    failures = await _test(definition)
    _raise_on_failures(failures)
    return failures


@router.get("/downloadclient/{client_id}/info")
async def download_client_info(client_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """DownloadClient.GetStatus: where completed downloads land, as Mastarr sees the path."""
    row = await db_call(lambda db: db.get(DownloadClientRow, client_id))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Download client not found")
    definition = await db_call(lambda db: service.to_definition(_load_row(db, client_id)))
    client = await db_call(lambda db: service.build(definition, db))
    try:
        info = await client.get_status()
        version = await client.get_version()
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return {
        "version": version,
        "is_localhost": info.is_localhost,
        "removes_completed_downloads": info.removes_completed_downloads,
        "output_root_folders": [p.full_path for p in info.output_root_folders],
    }


# -- remote path mappings --------------------------------------------------------------------------


def _mapping_out(m: rpm.RemotePathMapping) -> RemotePathMappingOut:
    return RemotePathMappingOut(id=m.id, host=m.host, remote_path=m.remote_path, local_path=m.local_path)


@router.get("/remotepathmapping", response_model=list[RemotePathMappingOut])
def list_remote_path_mappings(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[RemotePathMappingOut]:
    rpm.clear_cache()
    return [_mapping_out(m) for m in rpm.all_mappings(db)]


@router.post("/remotepathmapping", response_model=RemotePathMappingOut, status_code=201)
def create_remote_path_mapping(body: RemotePathMappingIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> RemotePathMappingOut:
    try:
        return _mapping_out(rpm.add(db, body.host, body.remote_path, body.local_path))
    except rpm.RemotePathMappingError as e:
        raise HTTPException(422, [{"field": "", "message": str(e)}]) from e


@router.put("/remotepathmapping/{mapping_id}", response_model=RemotePathMappingOut)
def update_remote_path_mapping(mapping_id: int, body: RemotePathMappingIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> RemotePathMappingOut:
    try:
        return _mapping_out(rpm.update(db, mapping_id, body.host, body.remote_path, body.local_path))
    except KeyError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Remote path mapping not found") from e
    except rpm.RemotePathMappingError as e:
        raise HTTPException(422, [{"field": "", "message": str(e)}]) from e


@router.delete("/remotepathmapping/{mapping_id}", status_code=204)
def delete_remote_path_mapping(mapping_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    rpm.remove(db, mapping_id)
    return Response(status_code=204)


# -- queue ---------------------------------------------------------------------------------------------


@router.get("/queue")
def get_queue(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    monitor.viewed()  # someone's looking: keep it current (new torrents show up without Refresh)
    return service.current_queue().to_dict()


@router.post("/queue/refresh")
async def refresh_queue(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return (await service.refresh_queue()).to_dict()


async def _queue_action(action: Any, *args: Any) -> dict[str, Any]:
    try:
        await action(*args)
    except KeyError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not in the queue") from e
    except (DownloadClientException, GrabException) as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return (await service.refresh_queue()).to_dict()


@router.post("/queue/{download_id}/pause")
async def pause_download(download_id: str, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await _queue_action(service.pause, download_id)


@router.post("/queue/{download_id}/resume")
async def resume_download(download_id: str, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await _queue_action(service.resume, download_id)


class QueueBulkIn(BaseModel):
    download_ids: list[str] = Field(min_length=1, max_length=500)
    action: Literal["pause", "resume", "top"]


@router.post("/queue/bulk")
async def queue_bulk(body: QueueBulkIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The queue's select mode: pause, resume or send to the top of the client's queue (the first selected on top)."""
    if body.action == "top":
        result = await _queue_action(service.move_to_top, body.download_ids)
        tools.pin(body.download_ids)
        return result

    async def each() -> None:
        for download_id in body.download_ids:
            await (service.pause if body.action == "pause" else service.resume)(download_id)

    return await _queue_action(each)


@router.post("/queue/{download_id}/top")
async def top_download(download_id: str, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    result = await _queue_action(service.move_to_top, [download_id])
    tools.pin([download_id])
    return result


@router.delete("/queue/{download_id}")
async def remove_download(
    download_id: str,
    delete_data: bool = Query(False),
    remove_from_client: bool = Query(True),
    blocklist: bool = Query(False),
    skip_redownload: bool = Query(False),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """QueueActionController.Remove: remove from the client, blocklist (mark as failed, then search again unless
    skipped), or neither, which ignores the download."""
    from mastarr.downloadclients import tracking

    if remove_from_client:
        result = await _queue_action(service.remove, download_id, delete_data)
    else:
        result = None
    if blocklist:
        tracking.push_redownload(await db_call(lambda db: tracking.mark_as_failed(db, download_id, skip_redownload)))
    elif not remove_from_client:
        await db_call(lambda db: tracking.ignore(db, download_id))
    tracking.tracked_downloads.forget(download_id)
    return result if result is not None else (await service.refresh_queue()).to_dict()


# -- qBittorrent tools (QBitTools) ------------------------------------------------------------------------------


async def _tools_client() -> Any:
    """The download client, for tools that need qBittorrent's API."""
    client = await service.client_or_none()
    if client is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "No download client is configured")
    if not isinstance(client, QBittorrent):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This works with qBittorrent only, and the download client is {client.name}")
    return client


@router.post("/queue/sort")
async def sort_queue(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Order Mastarr's downloads in qBittorrent's queue smallest first (QBitTools "Queue downloads smallest first")."""
    try:
        result = await tools.sort_smallest_first(await _tools_client())
    except QueueingDisabledException as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    monitor.wake()
    return {"downloads": result.downloads, "changed": result.changed, "in_order": result.in_order}


# -- seeding goals ---------------------------------------------------------------------------------------
# qBittorrent's own share limits (Options > BitTorrent > Seeding Limits), which Radarr's "Remove completed" waits for:
# a torrent that reaches one is stopped, and Mastarr removes it once it's imported.

_RATIO_ACTIONS = {0: "stop", 1: "remove", 2: "super_seeding", 3: "remove_files"}


class SeedingGoalsIn(BaseModel):
    """Empty means no goal of that kind."""

    ratio: float | None = Field(None, ge=0, le=1000)
    seeding_minutes: int | None = Field(None, ge=1, le=525_600)
    inactive_minutes: int | None = Field(None, ge=1, le=525_600)


class SeedingGoalsOut(SeedingGoalsIn):
    client: str
    action: Literal["stop", "remove", "super_seeding", "remove_files"]
    supports_inactive: bool


async def _seeding_goals(client: Any) -> SeedingGoalsOut:
    proxy = await client.selector.get_proxy(client.settings)
    prefs = await proxy.get_preferences(client.settings)
    on = lambda enabled, value: value if prefs.get(enabled) and value is not None and value >= 0 else None  # noqa: E731
    return SeedingGoalsOut(
        client=client.definition.name,
        ratio=on("max_ratio_enabled", prefs.get("max_ratio")),
        seeding_minutes=on("max_seeding_time_enabled", prefs.get("max_seeding_time")),
        inactive_minutes=on("max_inactive_seeding_time_enabled", prefs.get("max_inactive_seeding_time")),
        action=_RATIO_ACTIONS.get(int(prefs.get("max_ratio_act", 0)), "stop"),  # type: ignore[arg-type]
        supports_inactive="max_inactive_seeding_time" in prefs,
    )


@router.get("/seeding-goals", response_model=SeedingGoalsOut)
async def get_seeding_goals(_: Principal = Depends(require_admin)) -> SeedingGoalsOut:
    try:
        return await _seeding_goals(await _tools_client())
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.put("/seeding-goals", response_model=SeedingGoalsOut)
async def set_seeding_goals(body: SeedingGoalsIn, _: Principal = Depends(require_admin)) -> SeedingGoalsOut:
    """Writes the goals into qBittorrent. The action is always "stop": qBittorrent removing torrents itself could take
    a download away before it's imported."""
    client = await _tools_client()
    prefs: dict[str, Any] = {
        "max_ratio_enabled": body.ratio is not None,
        "max_ratio": body.ratio if body.ratio is not None else -1,
        "max_seeding_time_enabled": body.seeding_minutes is not None,
        "max_seeding_time": body.seeding_minutes if body.seeding_minutes is not None else -1,
        "max_ratio_act": 0,
    }
    try:
        proxy = await client.selector.get_proxy(client.settings)
        if "max_inactive_seeding_time" in await proxy.get_preferences(client.settings):
            prefs["max_inactive_seeding_time_enabled"] = body.inactive_minutes is not None
            prefs["max_inactive_seeding_time"] = body.inactive_minutes if body.inactive_minutes is not None else -1
        await proxy.set_preferences(prefs, client.settings)
        return await _seeding_goals(client)
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


def _leftover_out(item: Any) -> dict[str, Any]:
    return {"path": item.path, "display": item.display, "size": item.size, "reason": item.reason, "is_folder": item.is_folder}


@router.get("/queue/leftovers")
async def scan_leftovers(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """List what removed torrents left in qBittorrent's save folders. Only reads."""
    try:
        scan = await tools.scan_leftovers(await _tools_client())
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return {
        "roots": scan.roots,
        "skipped_roots": scan.skipped_roots,
        "protected_torrents": scan.protected_torrents,
        "items": [_leftover_out(i) for i in scan.items],
        "total_size": sum(i.size for i in scan.items),
    }


class LeftoverDeleteIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=10_000)


@router.post("/queue/leftovers/delete")
async def delete_leftovers(body: LeftoverDeleteIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Delete leftovers from the last scan (paths not in it are ignored)."""
    try:
        result = await tools.delete_leftovers(await _tools_client(), body.paths)
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return {"deleted": result.deleted, "bytes": result.bytes, "errors": result.errors}


# -- downloads added by hand -----------------------------------------------------------------------------


async def _all_torrents(client: Any) -> tuple[list[Any], set[str]]:
    """Every torrent in qBittorrent, and Mastarr's categories."""
    s = client.settings
    ours = {c for c in (s.movie_category, s.tv_category, s.movie_imported_category, s.tv_imported_category) if c.strip()}
    try:
        proxy = await client.selector.get_proxy(s)
        return await proxy.get_torrents(s), ours
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.get("/queue/outside")
async def outside_downloads(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Torrents added to qBittorrent by hand (in none of Mastarr's categories) and still downloading, each with the
    library movie its title maps to, to pair it with."""
    from mastarr.downloadclients import pairing

    torrents, ours = await _all_torrents(await _tools_client())
    return await db_call(lambda db: pairing.outside(db, torrents, ours))


class PairIn(BaseModel):
    download_id: str = Field(min_length=1, max_length=64)
    movie_id: int


@router.post("/queue/pair")
async def pair_download(body: PairIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Pair a download added by hand with a library movie (movies only): it moves into Mastarr's movie category and is
    imported into that movie when it's done. Refused (422) when its title doesn't read as that movie."""
    from mastarr.downloadclients import pairing

    client = await _tools_client()
    torrents, ours = await _all_torrents(client)
    torrent = next((t for t in torrents if t.hash.upper() == body.download_id.upper()), None)
    if torrent is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That download isn't in qBittorrent")
    if (torrent.category or "").strip() in ours:
        raise HTTPException(status.HTTP_409_CONFLICT, "That download is already one of Mastarr's")
    category = client.settings.movie_category.strip()
    if not category:
        raise HTTPException(status.HTTP_409_CONFLICT, "Set a movie category for the download client first")
    try:
        movie = await db_call(lambda db: pairing.check(db, body.movie_id, torrent.name))
    except pairing.PairingError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    try:
        proxy = await client.selector.get_proxy(client.settings)
        await proxy.set_torrent_label(torrent.hash, category, client.settings)
    except DownloadClientException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    await db_call(lambda db: pairing.record(db, movie, torrent.hash, torrent.name, client.name))
    monitor.wake()
    broker.publish("queue.updated", {}, audience="admin")
    return {"movie_id": movie.id, "movie_title": f"{movie.title} ({movie.year})" if movie.year else movie.title}


# -- grabs ---------------------------------------------------------------------------------------------


@router.post("/release", status_code=201)
async def grab_release(body: GrabIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Send a release from a recent search to the download client (Radarr ReleaseController.Create). `replace`
    (Mastarr's Replace file): then the file it replaces goes to the Recycle Bin."""
    from mastarr import replace

    if body.replace:
        try:
            await db_call(lambda db: replace.check(db, body.movie_id, body.series_id))
        except replace.ReplaceError as e:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(e)) from e
    try:
        result = await service.grab(body.guid, body.media_type, body.override_rejections, body.movie_id, series_id=body.series_id, episode_ids=body.episode_ids or None)
    except GrabException as e:
        message = str(e)
        code = status.HTTP_404_NOT_FOUND if message.startswith("Release not found") else status.HTTP_409_CONFLICT if "configured" in message else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(code, message) from e
    replaced = await db_call(lambda db: replace.discard(db, body.movie_id, body.series_id, body.episode_ids)) if body.replace else None
    monitor.wake()
    return {"grab": result.grab, "download_id": result.download_id, "replaced": replaced}
