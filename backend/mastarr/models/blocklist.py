"""Blocklisted releases (Radarr src/NzbDrone.Core/Blocklisting/Blocklist.cs).

`movie_id` links movies; TV adds its series and episode columns in phase 9.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class BlocklistRow(Base):
    __tablename__ = "blocklist"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8), default="movie")
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    episode_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    source_title: Mapped[str] = mapped_column(String(1024))
    quality: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    date: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    published_date: Mapped[datetime | None] = mapped_column(UTCDateTime())
    size: Mapped[int | None] = mapped_column(BigInteger)
    protocol: Mapped[str] = mapped_column(String(16), default="torrent")
    indexer: Mapped[str | None] = mapped_column(String(128))
    indexer_flags: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str | None] = mapped_column(Text)
    torrent_info_hash: Mapped[str | None] = mapped_column(String(64), index=True)
    languages: Mapped[list[int]] = mapped_column(JSON, default=list)
