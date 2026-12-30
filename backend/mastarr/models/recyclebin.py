"""File Management > Recycle Bin (Mastarr's take on Radarr's recycling bin): what was deleted, where it waits, and where
it goes back to."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class RecycledRow(Base):
    """One deletion: a file with its subtitles, or a title's folder."""

    __tablename__ = "recycle_bin"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, index=True)
    source: Mapped[str] = mapped_column(String(64))  # Duplicates, Downgrade, Library Import, Deleted in Mastarr
    media_type: Mapped[str | None] = mapped_column(String(8))
    title_id: Mapped[int | None] = mapped_column(Integer)  # the movie or series it belonged to
    title: Mapped[str] = mapped_column(String(512), default="")
    original_path: Mapped[str] = mapped_column(String(2048))  # the main file or the folder
    folder: Mapped[str] = mapped_column(String(2048))  # this deletion's folder in the bin
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)  # [{"original": path, "recycled": path}]
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    is_folder: Mapped[bool] = mapped_column(Boolean, default=False)
