"""Download clients, their failure status, remote path mappings and grabs.

Radarr src/NzbDrone.Core/Download/{DownloadClientDefinition,DownloadClientStatus}.cs and
RemotePathMappings/RemotePathMapping.cs. `GrabRow` records each release sent to the client; its id
goes into the qBittorrent tag so queue items can be traced back to the grab (phase 8 builds the
movie/episode history on top of it).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class DownloadClientRow(Base):
    __tablename__ = "download_clients"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    implementation: Mapped[str] = mapped_column(String(32))  # QBittorrent
    enable: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=1)
    # Completed download handling: remove torrents once imported and their seeding goals are met.
    remove_completed_downloads: Mapped[bool] = mapped_column(Boolean, default=True)
    remove_failed_downloads: Mapped[bool] = mapped_column(Boolean, default=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class DownloadClientStatusRow(Base):
    __tablename__ = "download_client_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("download_clients.id", ondelete="CASCADE"), unique=True)
    initial_failure: Mapped[datetime | None] = mapped_column(UTCDateTime())
    most_recent_failure: Mapped[datetime | None] = mapped_column(UTCDateTime())
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    disabled_till: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_failure_message: Mapped[str | None] = mapped_column(Text)


class RemotePathMappingRow(Base):
    __tablename__ = "remote_path_mappings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    host: Mapped[str] = mapped_column(String(255))
    remote_path: Mapped[str] = mapped_column(String(1024))
    local_path: Mapped[str] = mapped_column(String(1024))


class GrabRow(Base):
    __tablename__ = "grabs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | grabbed | failed
    message: Mapped[str | None] = mapped_column(Text)
    media_type: Mapped[str | None] = mapped_column(String(8))  # movie | tv
    title: Mapped[str] = mapped_column(String(1024))
    guid: Mapped[str] = mapped_column(String(2048))
    indexer_id: Mapped[int | None] = mapped_column(ForeignKey("indexers.id", ondelete="SET NULL"))
    indexer: Mapped[str] = mapped_column(String(128))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    info_url: Mapped[str | None] = mapped_column(String(2048))
    categories: Mapped[list[int]] = mapped_column(JSON, default=list)
    indexer_flags: Mapped[list[str]] = mapped_column(JSON, default=list)
    quality: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    download_client_id: Mapped[int | None] = mapped_column(ForeignKey("download_clients.id", ondelete="SET NULL"))
    download_client: Mapped[str | None] = mapped_column(String(128))
    # Info hash (upper-case hex), Radarr's DownloadId.
    download_id: Mapped[str | None] = mapped_column(String(64), index=True)
    protocol: Mapped[str] = mapped_column(String(16), default="torrent")
    rejections_overridden: Mapped[list[str]] = mapped_column(JSON, default=list)
    # The library movie the release was grabbed for (phase 8), and Radarr's ReleaseSourceType.
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="SET NULL"), index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), index=True)
    episode_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    release_source: Mapped[str | None] = mapped_column(String(32))
    publish_date: Mapped[datetime | None] = mapped_column(UTCDateTime())
