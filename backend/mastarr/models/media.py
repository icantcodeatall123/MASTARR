"""Availability of titles, whether in Plex, the library, or requested (Seerr's Media and Season entities).

Ported from Seerr server/entity/{Media,Season}.ts and server/constants/media.ts, without the 4K and Jellyfin columns
(the spec has one Plex server and no 4K instance). Requests (phase 12) link to a media row by tmdb id and type.
"""

from __future__ import annotations

from datetime import datetime
from enum import IntEnum

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mastarr.db import Base, UTCDateTime, utcnow


class MediaStatus(IntEnum):
    UNKNOWN = 1
    PENDING = 2
    PROCESSING = 3
    PARTIALLY_AVAILABLE = 4
    AVAILABLE = 5
    BLOCKLISTED = 6
    DELETED = 7


class MediaRow(Base):
    __tablename__ = "media"
    __table_args__ = (UniqueConstraint("tmdb_id", "media_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))  # movie | tv
    tmdb_id: Mapped[int] = mapped_column(Integer, index=True)
    tvdb_id: Mapped[int | None] = mapped_column(Integer, index=True)
    imdb_id: Mapped[str | None] = mapped_column(String(16), index=True)
    status: Mapped[int] = mapped_column(Integer, default=MediaStatus.UNKNOWN, index=True)
    # Plex's ratingKey for the title, once a scan has seen it
    rating_key: Mapped[str | None] = mapped_column(String(32))
    # Jellyfin's item id for the title (Seerr's jellyfinMediaId), once a Jellyfin scan has seen it
    jellyfin_id: Mapped[str | None] = mapped_column(String(64))
    media_added_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_season_change: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    seasons: Mapped[list[MediaSeasonRow]] = relationship(back_populates="media", cascade="all, delete-orphan", order_by="MediaSeasonRow.season_number")


class MediaSeasonRow(Base):
    __tablename__ = "media_seasons"
    __table_args__ = (UniqueConstraint("media_id", "season_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_id: Mapped[int] = mapped_column(ForeignKey("media.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer)
    status: Mapped[int] = mapped_column(Integer, default=MediaStatus.UNKNOWN)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)

    media: Mapped[MediaRow] = relationship(back_populates="seasons")
