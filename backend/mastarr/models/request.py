"""Requests (Seerr's MediaRequest and SeasonRequest entities) and the watchlist sync bookkeeping.

Ported from Seerr server/entity/{MediaRequest,SeasonRequest}.ts and server/constants/media.ts (MediaRequestStatus),
without the 4K, server and language-profile columns. `source` replaces Seerr's isAutoRequest flag so the Requests page
can show where a request came from (manual, Plex watchlist, watchlist RSS). Overrides an admin picks when approving
(profile, root folder, minimum availability, series type) are kept on the request like Seerr's.
"""

from __future__ import annotations

from datetime import datetime
from enum import IntEnum
from typing import Any

from sqlalchemy import JSON, Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mastarr.db import Base, UTCDateTime, utcnow
from mastarr.models.media import MediaRow


class MediaRequestStatus(IntEnum):
    PENDING = 1
    APPROVED = 2
    DECLINED = 3
    FAILED = 4
    COMPLETED = 5


class MediaRequestRow(Base):
    __tablename__ = "media_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id", ondelete="CASCADE"), index=True)
    media_type: Mapped[str] = mapped_column(String(8))  # movie | tv
    status: Mapped[int] = mapped_column(Integer, default=MediaRequestStatus.PENDING, index=True)
    requested_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    modified_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    source: Mapped[str] = mapped_column(String(16), default="manual")  # manual | watchlist | rss | list
    profile_id: Mapped[int | None] = mapped_column(Integer)
    root_folder: Mapped[str | None] = mapped_column(String(1024))
    minimum_availability: Mapped[str | None] = mapped_column(String(16))
    series_type: Mapped[str | None] = mapped_column(String(16))
    tags: Mapped[list[int] | None] = mapped_column(JSON)
    ignore_quota: Mapped[bool] = mapped_column(Boolean, default=False)
    # Why sending it to the library failed (shown on the Requests page)
    failure: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    media: Mapped[MediaRow] = relationship()
    seasons: Mapped[list[SeasonRequestRow]] = relationship(back_populates="request", cascade="all, delete-orphan", order_by="SeasonRequestRow.id")


class SeasonRequestRow(Base):
    __tablename__ = "season_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("media_requests.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[int] = mapped_column(Integer, default=MediaRequestStatus.PENDING)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    request: Mapped[MediaRequestRow] = relationship(back_populates="seasons")


class WatchlistItemRow(Base):
    """One watchlist item, processed once per owner (spec: "at most once per user unless I manually reset it").
    `owner` is `user:<id>` for a user's Plex watchlist or `rss:<feed id>` for a watchlist RSS feed."""

    __tablename__ = "watchlist_items"
    __table_args__ = (UniqueConstraint("owner", "media_type", "tmdb_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    media_type: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(512))
    result: Mapped[str] = mapped_column(String(16))  # requested | skipped
    reason: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[int | None] = mapped_column(ForeignKey("media_requests.id", ondelete="SET NULL"))
    processed_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class WatchlistSyncRow(Base):
    """The last sync per owner (Settings > Plex shows it with the item counts)."""

    __tablename__ = "watchlist_syncs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner: Mapped[str] = mapped_column(String(64), unique=True)
    synced_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    error: Mapped[str | None] = mapped_column(Text)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSON)
