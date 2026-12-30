"""The blocklist.

Ported from Radarr src/NzbDrone.Core/Blocklisting/{BlocklistService,BlocklistRepository}.cs and
Parser/ReleaseComparer.cs (SameTorrent): a torrent is the same when its info hash matches, else when the indexer
matches; titles are matched with Contains like the repository's query.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history
from mastarr.db import utcnow
from mastarr.decisions.movie.models import RemoteMovie
from mastarr.indexers.release import DownloadProtocol, ReleaseInfo
from mastarr.models import BlocklistRow
from mastarr.realtime import broker


def _same_torrent(item: BlocklistRow, release: ReleaseInfo) -> bool:
    if release.info_hash and release.info_hash.strip():
        return release.info_hash.casefold() == (item.torrent_info_hash or "").casefold()
    # HasSameIndexer
    if not item.indexer or not item.indexer.strip():
        return True
    return item.indexer.casefold() == (release.indexer or "").casefold()


def blocklisted(db: Session, movie_id: int | None, release: ReleaseInfo, series_id: int | None = None) -> bool:
    """BlocklistService.Blocklisted (Radarr by movie, Sonarr by series)."""
    if release.download_protocol != DownloadProtocol.TORRENT:
        # TODO(ref): Usenet (SameNzb) — Mastarr only grabs torrents.
        return False
    query = db.query(BlocklistRow).filter(BlocklistRow.series_id == series_id if series_id is not None else BlocklistRow.movie_id == movie_id)
    if release.info_hash and release.info_hash.strip():
        rows = query.filter(BlocklistRow.torrent_info_hash.contains(release.info_hash)).all()
        return any(_same_torrent(b, release) for b in rows)
    rows = query.filter(BlocklistRow.source_title.contains(release.title)).all()
    return any(_same_torrent(b, release) for b in rows if b.protocol == DownloadProtocol.TORRENT)


def block(db: Session, remote: RemoteMovie, message: str) -> BlocklistRow:
    """BlocklistService.Block (from the queue's "remove and blocklist")."""
    assert remote.movie is not None
    release = remote.release
    row = BlocklistRow(
        media_type="movie",
        movie_id=remote.movie.id,
        source_title=release.title,
        quality=remote.parsed.quality.to_dict() if remote.parsed is not None and remote.parsed.quality is not None else None,
        date=utcnow(),
        published_date=release.publish_date,
        size=release.size,
        indexer=release.indexer,
        protocol=release.download_protocol,
        message=message,
        torrent_info_hash=release.info_hash,
        indexer_flags=int(release.movie_flags()),
        languages=[lang.id for lang in (remote.parsed.languages if remote.parsed is not None else [])],
    )
    db.add(row)
    db.flush()
    broker.publish("blocklist.updated", {"id": row.id}, audience="admin")
    return row


def handle_download_failed(
    db: Session,
    movie_id: int | None,
    source_title: str,
    quality: dict[str, Any] | None,
    data: dict[str, Any],
    message: str,
    torrent_info_hash: str | None,
    languages: list[int] | None = None,
    series_id: int | None = None,
    episode_ids: list[int] | None = None,
) -> BlocklistRow:
    """BlocklistService.Handle(DownloadFailedEvent)."""
    published = data.get("published_date")
    row = BlocklistRow(
        media_type="tv" if series_id is not None else "movie",
        movie_id=movie_id,
        series_id=series_id,
        episode_ids=list(episode_ids or []),
        source_title=source_title,
        quality=quality,
        date=utcnow(),
        published_date=datetime.fromisoformat(published) if isinstance(published, str) and published else None,
        size=int(data.get("size") or 0),
        indexer=data.get("indexer"),
        protocol=data.get("protocol") or DownloadProtocol.TORRENT,
        message=message,
        torrent_info_hash=torrent_info_hash,
        indexer_flags=int(data.get("indexer_flags") or 0),
        languages=languages or [],
    )
    db.add(row)
    db.flush()
    broker.publish("blocklist.updated", {"id": row.id}, audience="admin")
    return row


def to_dict(row: BlocklistRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "movie_id": row.movie_id,
        "series_id": row.series_id,
        "media_type": row.media_type,
        "source_title": row.source_title,
        "quality": row.quality,
        "date": row.date.isoformat(),
        "published_date": row.published_date.isoformat() if row.published_date else None,
        "size": row.size,
        "protocol": row.protocol,
        "indexer": row.indexer,
        "message": row.message,
        "torrent_info_hash": row.torrent_info_hash,
    }


def page(db: Session, page: int, page_size: int, movie_id: int | None = None, series_id: int | None = None) -> dict[str, Any]:
    query = db.query(BlocklistRow)
    if movie_id:
        query = query.filter(BlocklistRow.movie_id == movie_id)
    if series_id:
        query = query.filter(BlocklistRow.series_id == series_id)
    total = query.count()
    rows = query.order_by(BlocklistRow.date.desc(), BlocklistRow.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    titles = history.movie_titles(db, {r.movie_id for r in rows if r.movie_id})
    shows = history.series_titles(db, {r.series_id for r in rows if r.series_id})
    return {
        "page": page,
        "page_size": page_size,
        "total": total,
        "records": [{**to_dict(r), "movie_title": titles.get(r.movie_id or 0), "series_title": shows.get(r.series_id or 0)} for r in rows],
    }


def delete(db: Session, ids: list[int]) -> int:
    count = db.query(BlocklistRow).filter(BlocklistRow.id.in_(ids)).delete(synchronize_session=False)
    broker.publish("blocklist.updated", {"deleted": ids}, audience="admin")
    return count


def clear(db: Session) -> int:
    count = db.query(BlocklistRow).delete()
    broker.publish("blocklist.updated", {"cleared": True}, audience="admin")
    return count
