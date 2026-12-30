"""Activity history.

Radarr src/NzbDrone.Core/History/History.cs (MovieHistory). `movie_id` links movie events, `series_id` and
`episode_id` episode events (Sonarr's EpisodeHistory). Event types are strings rather than Radarr's MovieHistoryEventType numbers, and include
Mastarr's own `port_changed` (spec: Activity > History).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class HistoryEventType:
    GRABBED = "grabbed"  # Grabbed = 1
    IMPORTED = "imported"  # DownloadFolderImported = 3
    FAILED = "failed"  # DownloadFailed = 4
    DELETED = "deleted"  # MovieFileDeleted = 6 (Mastarr also uses it for downloads its tools delete)
    FOLDER_IMPORTED = "folder_imported"  # MovieFolderImported = 7 (library import, manual import, disk scan)
    RENAMED = "renamed"  # MovieFileRenamed = 8
    IGNORED = "ignored"  # DownloadIgnored = 9
    PORT_CHANGED = "port_changed"
    REQUEST_CREATED = "request_created"

    ALL = (GRABBED, IMPORTED, FAILED, DELETED, FOLDER_IMPORTED, RENAMED, IGNORED, PORT_CHANGED, REQUEST_CREATED)


class HistoryRow(Base):
    __tablename__ = "history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    date: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)
    media_type: Mapped[str | None] = mapped_column(String(8))
    source_title: Mapped[str] = mapped_column(String(1024))
    quality: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    download_id: Mapped[str | None] = mapped_column(String(64), index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    # Sonarr records one history row per episode.
    episode_id: Mapped[int | None] = mapped_column(ForeignKey("episodes.id", ondelete="CASCADE"), index=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    # Radarr's Data dictionary: indexer, downloadClient, size, message, port numbers, ...
    data: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
