"""When Mastarr last looked for a subtitle (Mastarr's, like Bazarr's wanted lists): one row per file and language, so
the scheduled search waits longer after each miss instead of asking the sites about the same file every run."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class SubtitleSearchRow(Base):
    __tablename__ = "subtitle_searches"
    __table_args__ = (UniqueConstraint("kind", "file_id", "language"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))  # movie | episode
    file_id: Mapped[int] = mapped_column(Integer, index=True)  # movie_files.id / episode_files.id
    language: Mapped[str] = mapped_column(String(8))  # ISO 639-1
    searches: Mapped[int] = mapped_column(Integer, default=0)
    last_search: Mapped[datetime | None] = mapped_column(UTCDateTime())
    result: Mapped[str | None] = mapped_column(String(512))  # what the last search found or why it found nothing
