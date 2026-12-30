"""Indexers and their failure/backoff status.

Radarr src/NzbDrone.Core/Indexers/{IndexerDefinition,IndexerStatus}.cs and
ThingiProvider/Status/ProviderStatusBase.cs. Prowlarr's per-indexer `Enable` flag is kept alongside
Radarr's RSS/automatic/interactive switches.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class IndexerRow(Base):
    __tablename__ = "indexers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    implementation: Mapped[str] = mapped_column(String(32))  # TorrentLeech | Torznab
    enable: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_rss: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_automatic_search: Mapped[bool] = mapped_column(Boolean, default=True)
    enable_interactive_search: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=25)
    # Implementation settings; secret fields are stored encrypted (enc:v1:...).
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)


class IndexerStatusRow(Base):
    __tablename__ = "indexer_status"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("indexers.id", ondelete="CASCADE"), unique=True)
    initial_failure: Mapped[datetime | None] = mapped_column(UTCDateTime())
    most_recent_failure: Mapped[datetime | None] = mapped_column(UTCDateTime())
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    disabled_till: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Short message for the UI/health check: why the last request failed.
    last_failure_message: Mapped[str | None] = mapped_column(Text)
    last_rss_sync_release_info: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Session cookies are credentials: encrypted JSON object.
    cookies: Mapped[str | None] = mapped_column(Text)
    cookies_expiration_date: Mapped[datetime | None] = mapped_column(UTCDateTime())

    def is_disabled(self, now: datetime | None = None) -> bool:
        return self.disabled_till is not None and self.disabled_till > (now or utcnow())
