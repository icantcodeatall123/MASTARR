"""Series (admin): the TV library, episodes, episode files, renaming, searching and wanted lists.

Mirrors Sonarr's /api/v3/series, /series/import, /episode, /episode/monitor, /episodefile, /rename, /release
(episode and season interactive search) and /wanted/{missing,cutoff}. Adding a series stores its TMDB details, then
queues a refresh that loads the episodes, applies the monitor option, scans the folder and runs the search options.
"""

from __future__ import annotations

import os
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import library_cache, upgrades
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.core.aio import prefetch
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.mediafiles import move
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import EpisodeFileRow, EpisodeRow, QualityDefinitionRow, SeriesMetadataRow, SeriesRow
from mastarr.tv import files, search, wanted
from mastarr.tv import service as tv_service
from mastarr.tv.library import SeriesLibrary

router = APIRouter(tags=["series"])

SeriesType = Literal["standard", "daily", "anime"]
Monitor = Literal["all", "future", "missing", "existing", "pilot", "firstSeason", "lastSeason", "recent", "monitorSpecials", "unmonitorSpecials", "none"]


class SeriesIn(BaseModel):
    tmdb_id: int = Field(ge=1)
    quality_profile_id: int | None  # None: no profile (Mastarr: Library Import can leave it unset), managed by hand
    root_folder_path: str | None = None
    path: str | None = None
    monitored: bool = True
    series_type: SeriesType = "standard"
    season_folder: bool = True
    tags: list[int] = []
    monitor: Monitor = "all"
    monitor_new_items: Literal["all", "none"] = "all"
    search_for_missing_episodes: bool = False
    search_for_cutoff_unmet_episodes: bool = False


class SeasonIn(BaseModel):
    season_number: int
    monitored: bool


class SeriesUpdate(BaseModel):
    monitored: bool | None = None
    monitor_new_items: Literal["all", "none"] | None = None
    quality_profile_id: int | None = None
    series_type: SeriesType | None = None
    season_folder: bool | None = None
    tags: list[int] | None = None
    path: str | None = None
    root_folder_path: str | None = None
    seasons: list[SeasonIn] | None = None


def _load(db: Session, series_id: int) -> SeriesRow:
    row = db.get(SeriesRow, series_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Series not found")
    return row


# Library import: titles whose TMDB details are fetched at the same time.
IMPORT_FETCHES = 6


async def _store_metadata(tmdb_id: int) -> None:
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    try:
        await lookup.fetch(tmdb, "tv", tmdb_id, country, full=True)
    except TmdbNotFoundError as e:
        raise HTTPException(422, [{"field": "tmdb_id", "message": "A series with this ID was not found."}]) from e
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e


@router.get("/series", response_model=None)
def list_series(request: Request, tmdb_id: int | None = Query(None), since: str | None = Query(None, max_length=64), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Any:
    if tmdb_id is not None:
        row = db.query(SeriesRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesMetadataRow.tmdb_id == tmdb_id).first()
        return [tv_service.series_resource(db, SeriesLibrary(db), row)] if row is not None else []
    # the whole library: kept until it changes, or what changed since the browser's copy (library_cache)
    if since:
        return library_cache.changes("tv", db, request, tv_service.all_resources, since)
    return library_cache.respond("tv", db, request, tv_service.all_resources)


@router.get("/series/{series_id}")
def get_series(series_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return tv_service.series_resource(db, SeriesLibrary(db), _load(db, series_id), include_episodes=True)


async def _add(body: SeriesIn, *, stored: bool = False) -> dict[str, Any]:
    if not stored:
        await _store_metadata(body.tmdb_id)

    def add(db: Session) -> dict[str, Any]:
        try:
            row = tv_service.add_series(db, **body.model_dump())
        except tv_service.SeriesValidationError as e:
            raise HTTPException(422, e.errors) from e
        return tv_service.series_resource(db, SeriesLibrary(db), row)

    return await db_call(add)


@router.post("/series", status_code=201)
async def add_series(body: SeriesIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    resource = await _add(body)
    commands.push("refresh_series", {"series_ids": [resource["id"]]}, trigger="system")
    return resource


@router.post("/series/import", status_code=201)
async def import_series(body: list[SeriesIn] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Library import: existing series folders (SeriesImportController); each is scanned in place. The details of the
    next few are fetched from TMDB while one is added."""
    added, errors = [], []

    async def store(item: SeriesIn) -> HTTPException | None:
        try:
            await _store_metadata(item.tmdb_id)
        except HTTPException as e:
            return e
        return None

    async for item, failed in prefetch(body, store, IMPORT_FETCHES):
        try:
            if failed is not None:
                raise failed
            added.append(await _add(item, stored=True))
        except HTTPException as e:
            errors.append({"tmdb_id": item.tmdb_id, "path": item.path, "errors": e.detail})
    if added:
        commands.push("refresh_series", {"series_ids": [s["id"] for s in added]}, trigger="system")
    return {"added": added, "errors": errors}


class SeriesEditorIn(BaseModel):
    """Sonarr's SeriesEditorResource (PUT): what to change on every series in `series_ids`; None leaves it as it is."""

    series_ids: list[int] = Field(min_length=1)
    monitored: bool | None = None
    monitor_new_items: Literal["all", "none"] | None = None
    quality_profile_id: int | None = None
    series_type: SeriesType | None = None
    season_folder: bool | None = None
    no_quality_profile: bool = False  # Mastarr: take the profile away (managed by hand)
    root_folder_path: str | None = None
    tags: list[int] | None = None
    apply_tags: Literal["add", "remove", "replace"] = "add"
    move_files: bool = False
    move_at: Literal["now", "late"] = "now"  # Mastarr: "late", the late-night slot (Settings > Media Management)


class SeriesEditorDelete(BaseModel):
    series_ids: list[int] = Field(min_length=1)
    delete_files: bool = False


@router.put("/series/editor")
def edit_series(body: SeriesEditorIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """SeriesEditorController.SaveAll (the series list's select mode)."""
    before = dict(db.query(SeriesRow.id, SeriesRow.quality_profile_id).filter(SeriesRow.id.in_(body.series_ids)))
    try:
        moves = tv_service.edit_series(db, body.series_ids, body.model_dump(exclude={"series_ids", "move_files", "move_at"}), body.move_files)
    except tv_service.SeriesValidationError as e:
        raise HTTPException(422, e.errors) from e
    late = move.schedule(db, "tv", moves) if body.move_files and body.move_at == "late" else None  # they keep their folders till then
    db.commit()  # saved before the searches and moves below read it
    upgrades.after_profile_change(db, "tv", before)
    if body.move_files and moves and late is None:
        move.queue("tv", moves)
    moving = len(moves) if body.move_files else 0
    if late:
        return {"updated": len(body.series_ids), "moving": 0, "scheduled": moving, "scheduled_at": late}
    return {"updated": len(body.series_ids), "moving": moving}


@router.delete("/series/editor")
def delete_series_bulk(body: SeriesEditorDelete = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """SeriesEditorController.DeleteSeries: their folders go to the Recycle Bin when the files are deleted too."""
    rows = db.query(SeriesRow).filter(SeriesRow.id.in_(body.series_ids)).all()
    for row in rows:
        tv_service.delete_series(db, row, body.delete_files)
    return {"deleted": len(rows)}


@router.put("/series/{series_id}")
def update_series(
    series_id: int,
    body: SeriesUpdate,
    move_files: bool = Query(False),
    move_at: Literal["now", "late"] = Query("now"),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    row = _load(db, series_id)
    changes = body.model_dump(exclude_unset=True)
    if body.seasons is not None:
        changes["seasons"] = [s.model_dump() for s in body.seasons]
    old_path, old_profile = row.path, row.quality_profile_id
    try:
        tv_service.update_series(db, row, changes)
    except tv_service.SeriesValidationError as e:
        raise HTTPException(422, e.errors) from e
    if row.quality_profile_id != old_profile:
        db.commit()
        upgrades.after_profile_change(db, "tv", {series_id: old_profile})
    resource = tv_service.series_resource(db, SeriesLibrary(db), row, include_episodes=True)
    if move_files and move_at == "late":
        # Mastarr: moved at the late-night slot; the series keeps its folder till then
        move.schedule(db, "tv", [(series_id, old_path, resource["path"])])
        db.commit()
        return tv_service.series_resource(db, SeriesLibrary(db), row, include_episodes=True)
    if move_files:
        db.commit()  # the move reverts the path on failure, so it must run after this change is saved
        move.queue("tv", [(series_id, old_path, resource["path"])])
    return resource


@router.delete("/series/{series_id}", status_code=204)
def delete_series(series_id: int, delete_files: bool = Query(False), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    tv_service.delete_series(db, _load(db, series_id), delete_files)
    return Response(status_code=204)


@router.post("/naming/tv/examples")
def tv_naming_examples(body: dict[str, Any] = Body(default_factory=dict), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Sonarr's NamingConfigController.GetExamples for the (unsaved) episode naming settings in the body."""
    from pydantic import ValidationError

    from mastarr import settings
    from mastarr.organizer import samples
    from mastarr.organizer.tv_naming import TvNamingConfig
    from mastarr.settings.sections import TvNamingSettings

    try:
        value = TvNamingSettings.model_validate({**settings.get(db, TvNamingSettings).model_dump(), **body})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    titles = {r.quality_id: r.title for r in db.query(QualityDefinitionRow).filter_by(media_type="tv")}
    return samples.tv_examples(TvNamingConfig.from_settings(value), titles)


# -- episodes and files -------------------------------------------------------------------------------------------


class EpisodeMonitorIn(BaseModel):
    episode_ids: list[int]
    monitored: bool


@router.put("/episode/monitor")
def monitor_episodes(body: EpisodeMonitorIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"episode_ids": tv_service.set_episodes_monitored(db, body.episode_ids, body.monitored), "monitored": body.monitored}


@router.delete("/episodefile/{file_id}", status_code=204)
def delete_episode_file(file_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    row = db.get(EpisodeFileRow, file_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Episode file not found")
    from mastarr import recyclebin

    series_id = row.series_id
    meta = db.query(SeriesMetadataRow).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id == series_id).first()
    episodes = sorted((e.season_number, e.episode_number) for e in db.query(EpisodeRow).filter_by(episode_file_id=row.id))
    code = f"S{episodes[0][0]:02d}" + "".join(f"E{n:02d}" for _, n in episodes) if episodes else os.path.basename(row.relative_path)
    files.delete_episode_file(db, row, "manual", recycle=recyclebin.Origin("Deleted in Mastarr", "tv", series_id, f"{meta.title if meta else ''} · {code}"))
    from mastarr.realtime import broker

    broker.publish("series.updated", {"id": series_id}, audience="admin")
    return Response(status_code=204)


@router.get("/series/{series_id}/rename")
def rename_preview(series_id: int, season_number: int | None = Query(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    _load(db, series_id)
    return files.rename_previews(db, series_id, season_number)


# -- interactive search -----------------------------------------------------------------------------------------------


@router.get("/release/episode")
async def episode_releases(
    series_id: int = Query(...), episode_id: int | None = Query(None), season_number: int | None = Query(None), replace: bool = Query(False), _: Principal = Depends(require_admin)
) -> dict[str, Any]:
    """ReleaseController.GetEpisodeReleases / GetSeasonReleases: the full engine and Sonarr's comparer order.
    `replace`: a search for Replace file, without the rejections the files on disk cause."""
    from mastarr import replace as replacing
    from mastarr.api.v1.indexers import release_out
    from mastarr.decisions.tv.comparer import prioritize

    if episode_id is None and season_number is None:
        raise HTTPException(422, [{"field": "episode_id", "message": "Choose an episode or a season"}])
    try:
        outcome = await search.search(series_id, [episode_id] if episode_id else [], True, True, season_number)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e

    def present(db: Session) -> dict[str, Any]:
        library = SeriesLibrary(db)
        mapped = [d for d in outcome.decisions if d.subject.series is not None]
        ranked = prioritize(mapped, search.library_context(db, library))
        search.store_search(db, ranked, "interactiveSearch")
        profile_id = db.get(SeriesRow, series_id).quality_profile_id  # type: ignore[union-attr]
        out = []
        for weight, decision in enumerate([*ranked, *(d for d in outcome.decisions if d.subject.series is None)], start=1):
            remote = decision.subject
            rejections, temporarily = replacing.evaluation(decision) if replace else ([r.message for r in decision.rejections], decision.temporarily_rejected)
            evaluation = {
                "custom_formats": [f.name for f in remote.custom_formats],
                "custom_format_score": remote.custom_format_score,
                "rejections": rejections,
                "temporarily_rejected": temporarily,
                "release_weight": weight,
                "profile_id": profile_id,
            }
            data = release_out(remote.release, "tv", evaluation)
            data.update(series_id=remote.series.id if remote.series else None, episode_ids=[e.id for e in remote.episodes], full_season=bool(remote.parsed and remote.parsed.full_season))
            out.append(data)
        return {"releases": out, "indexers": [o.__dict__ for o in outcome.indexers], "profiles": {"tv": profile_id}}

    return await db_call(present)


# -- wanted --------------------------------------------------------------------------------------------------------


@router.get("/wanted/tv/{kind}")
def wanted_episodes(
    kind: Literal["missing", "cutoff"],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    monitored: bool = Query(True),
    stuck: bool = Query(False),
    not_queued: bool = Query(False),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """`not_queued` (Missing): only the episodes without a download in the queue."""
    return wanted.page(db, kind, page, page_size, monitored, stuck, not_queued)


@router.get("/episode")
def list_episodes(series_id: int = Query(...), season_number: int | None = Query(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    row = _load(db, series_id)
    query = db.query(EpisodeRow).filter_by(series_id=series_id)
    if season_number is not None:
        query = query.filter_by(season_number=season_number)
    episodes = query.order_by(EpisodeRow.season_number, EpisodeRow.episode_number).all()
    by_id = {f.id: f for f in db.query(EpisodeFileRow).filter_by(series_id=series_id)}
    return [tv_service.episode_resource(e, by_id.get(e.episode_file_id), row.path) for e in episodes]
