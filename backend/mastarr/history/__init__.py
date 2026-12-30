"""Activity history (Radarr src/NzbDrone.Core/History/HistoryService.cs, the parts used so far).

`record` writes one event and pushes it to open browsers; `page` backs Activity > History. Phase 5 records
grabs, port changes and downloads removed by the qBittorrent tools; phases 8 and 9 add imports, renames and
the movie/episode links.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, func
from sqlalchemy.orm import Session

from mastarr.models import EpisodeRow, HistoryRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.realtime import broker


def not_upgrade() -> ColumnElement[bool]:
    """Mastarr: imports that brought something in new, not a better copy of a file already there (the importers
    record `upgrade` in the event's data). What Recently Added lists."""
    return func.coalesce(func.json_extract(HistoryRow.data, "$.upgrade"), 0) == 0


def record(
    db: Session,
    event_type: str,
    source_title: str,
    *,
    media_type: str | None = None,
    quality: dict[str, Any] | None = None,
    download_id: str | None = None,
    movie_id: int | None = None,
    series_id: int | None = None,
    episode_id: int | None = None,
    data: dict[str, Any] | None = None,
) -> HistoryRow:
    row = HistoryRow(
        movie_id=movie_id,
        series_id=series_id,
        episode_id=episode_id,
        event_type=event_type,
        source_title=source_title[:1024],
        media_type=media_type,
        quality=quality,
        download_id=download_id,
        data=data or {},
    )
    db.add(row)
    db.flush()
    if broker.subscriber_count:
        # the title as the History page names it (a Glow Up says "Heat (1995)", not the file's name)
        broker.publish(
            "history.added",
            {
                **to_dict(row),
                "movie_title": movie_titles(db, {movie_id}).get(movie_id) if movie_id else None,
                "series_title": series_titles(db, {series_id}).get(series_id) if series_id else None,
                "episode_label": episode_labels(db, {episode_id}).get(episode_id) if episode_id else None,
            },
            audience="admin",
        )
    return row


def to_dict(row: HistoryRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "date": row.date.isoformat(),
        "event_type": row.event_type,
        "media_type": row.media_type,
        "source_title": row.source_title,
        "quality": row.quality,
        "download_id": row.download_id,
        "movie_id": row.movie_id,
        "series_id": row.series_id,
        "episode_id": row.episode_id,
        "data": row.data or {},
    }


def page(
    db: Session,
    page: int,
    page_size: int,
    event_type: str | None = None,
    download_id: str | None = None,
    movie_id: int | None = None,
    series_id: int | None = None,
) -> dict[str, Any]:
    """HistoryController.GetHistory: newest first, optionally filtered by event type, download id or movie."""
    query = db.query(HistoryRow)
    if movie_id:
        query = query.filter(HistoryRow.movie_id == movie_id)
    if series_id:
        query = query.filter(HistoryRow.series_id == series_id)
    if event_type:
        query = query.filter(HistoryRow.event_type == event_type)
    if download_id:
        query = query.filter(HistoryRow.download_id == download_id.upper())
    total = query.count()
    rows = query.order_by(HistoryRow.date.desc(), HistoryRow.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    titles = movie_titles(db, {r.movie_id for r in rows if r.movie_id})
    shows = series_titles(db, {r.series_id for r in rows if r.series_id})
    episodes = episode_labels(db, {r.episode_id for r in rows if r.episode_id})
    records = [
        {**to_dict(r), "movie_title": titles.get(r.movie_id or 0), "series_title": shows.get(r.series_id or 0), "episode_label": episodes.get(r.episode_id or 0)} for r in rows
    ]
    return {"page": page, "page_size": page_size, "total": total, "records": records}


def series_titles(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    query = db.query(SeriesRow.id, SeriesMetadataRow.title).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
    return dict(query.filter(SeriesRow.id.in_(ids)).all())


def episode_labels(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return {i: f"S{s:02d}E{e:02d}" for i, s, e in db.query(EpisodeRow.id, EpisodeRow.season_number, EpisodeRow.episode_number).filter(EpisodeRow.id.in_(ids))}


def movie_titles(db: Session, ids: set[int]) -> dict[int, str]:
    """'Title (Year)' for library movies, for lists that link to them."""
    if not ids:
        return {}
    query = db.query(MovieRow.id, MovieMetadataRow.title, MovieMetadataRow.year).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
    return {movie_id: f"{title} ({year})" for movie_id, title, year in query.filter(MovieRow.id.in_(ids))}
