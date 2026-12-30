"""Wanted for TV: missing episodes and episodes below the cutoff.

Ported from Sonarr src/NzbDrone.Core/Tv/EpisodeCutoffService.cs and Sonarr.Api.V3 Wanted/{MissingController,CutoffController}
(aired, monitored episodes of monitored series; newest air date first).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from mastarr import upgrades
from mastarr.db import utcnow
from mastarr.models import EpisodeFileRow, EpisodeRow, SeriesMetadataRow, SeriesRow
from mastarr.tv import service as tv_service


def cutoff_unmet_episode_ids(db: Session, monitored_only: bool = True) -> list[int]:
    """EpisodeCutoffService.EpisodesWhereCutoffUnmet: episodes whose file's quality is below the series profile's
    cutoff. Like Sonarr's, by quality alone; the episode's own page also weighs custom formats."""
    from mastarr.movies.wanted import qualities_below_cutoff

    below = qualities_below_cutoff(db, "tv")
    capped = upgrades.capped(db, "tv")  # at the best a size limit allows
    query = (
        db.query(EpisodeRow.id, SeriesRow.quality_profile_id, EpisodeFileRow.quality)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .join(EpisodeFileRow, EpisodeFileRow.id == EpisodeRow.episode_file_id)
    )
    if monitored_only:
        query = query.filter(SeriesRow.monitored.is_(True), EpisodeRow.monitored.is_(True))
    return [i for i, profile, quality in query.order_by(EpisodeRow.id) if (quality or {}).get("quality", {}).get("id") in below.get(profile, set()) and i not in capped]


def missing_count(db: Session) -> int:
    """Missing's total (`page`'s, for monitored episodes), without reading the queue or a page."""
    return (
        db.query(EpisodeRow.id)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .filter(SeriesRow.monitored.is_(True), EpisodeRow.monitored.is_(True))
        .filter(EpisodeRow.episode_file_id == 0, tv_service.aired_before(utcnow()), EpisodeRow.season_number > 0)
        .count()
    )


def page(db: Session, kind: str, page: int, page_size: int, monitored: bool = True, stuck: bool = False, not_queued: bool = False) -> dict[str, Any]:
    """`stuck` (Cutoff Unmet): only the episodes that are not upgrading (`upgrades.not_upgrading`). `not_queued`
    (Missing, Mastarr): only the ones without a download in the queue (as Search all leaves those out)."""
    query = db.query(EpisodeRow, SeriesRow, SeriesMetadataRow).join(SeriesRow, SeriesRow.id == EpisodeRow.series_id).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
    query = query.filter(SeriesRow.monitored.is_(True), EpisodeRow.monitored.is_(True)) if monitored else query.filter((SeriesRow.monitored.is_(False)) | (EpisodeRow.monitored.is_(False)))
    not_queued_total = None
    if kind == "missing":
        from mastarr.tv.search import queue_items

        query = query.filter(EpisodeRow.episode_file_id == 0, tv_service.aired_before(utcnow()), EpisodeRow.season_number > 0)
        queued = {e.id for q in queue_items(db) if q.remote_episode for e in q.remote_episode.episodes}
        waiting = query.filter(EpisodeRow.id.not_in(queued)) if queued else query
        not_queued_total = waiting.count()
        if not_queued:
            query = waiting
    else:
        query = query.filter(EpisodeRow.id.in_(cutoff_unmet_episode_ids(db, monitored_only=False)))
    stopped = upgrades.stopped(db, "tv") if kind == "cutoff" else set()
    counts = upgrades.searches(db, "tv") if kind == "cutoff" else {}
    not_upgrading = upgrades.not_upgrading(db, "tv", counts) if kind == "cutoff" else set()
    stuck_total = query.filter(EpisodeRow.id.in_(not_upgrading)).count() if not_upgrading else 0
    if stuck:
        query = query.filter(EpisodeRow.id.in_(not_upgrading))
    total = query.count()
    # Cutoff Unmet (Mastarr): by the year the series first came out, newest first, then series and episode order;
    # Missing: newest aired first
    order = (
        (SeriesMetadataRow.year.desc(), SeriesMetadataRow.title, SeriesRow.id, EpisodeRow.season_number, EpisodeRow.episode_number)
        if kind == "cutoff"
        else (EpisodeRow.air_date.desc(), EpisodeRow.id)
    )
    rows = query.order_by(*order).offset((page - 1) * page_size).limit(page_size).all()
    files = {f.id: f for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_({e.episode_file_id for e, _, _ in rows if e.episode_file_id}))}
    records = []
    for episode, series, meta in rows:
        record = tv_service.episode_resource(episode, files.get(episode.episode_file_id), series.path, kind == "cutoff")
        record["series"] = {"id": series.id, "title": meta.title, "year": meta.year, "poster_path": meta.poster_path, "monitored": series.monitored, "series_type": series.series_type}
        record["upgrade_stopped"] = episode.id in stopped
        if kind == "cutoff":
            record["upgrade_searches"] = counts.get(episode.id, (0, False))[0]
            record["not_upgrading"] = episode.id in not_upgrading
        records.append(record)
    out: dict[str, Any] = {"page": page, "page_size": page_size, "total": total, "records": records}
    if kind == "cutoff":
        out["stopped_total"] = query.filter(EpisodeRow.id.in_(stopped)).count() if stopped else 0
        out["stuck_total"] = stuck_total
    else:
        out["not_queued_total"] = not_queued_total
    return out
