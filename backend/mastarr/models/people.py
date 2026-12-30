"""Followed and monitored people and studios (Mastarr's, after Radarr's TMDb Person and TMDb Company import lists): an
actor, director, writer or studio you follow. Monitored, their titles are added to the library as they come out, with
the options they're added with; followed only, you're told when they have something new out. A row exists while
someone's followed; their pages come straight from TMDB.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class MonitoredPersonRow(Base):
    __tablename__ = "monitored_people"
    __table_args__ = (UniqueConstraint("kind", "tmdb_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # person | company
    tmdb_id: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(512), default="")
    image_path: Mapped[str | None] = mapped_column(String(256))  # a person's profile, a studio's logo
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    # a person's credits that count: TMDB departments ("Acting", "Directing", "Writing", "Production", ...)
    departments: Mapped[list[str]] = mapped_column(JSON, default=list)
    movies: Mapped[bool] = mapped_column(Boolean, default=True)
    series: Mapped[bool] = mapped_column(Boolean, default=False)
    movie_quality_profile_id: Mapped[int | None] = mapped_column(Integer)  # None: added without one (managed by hand)
    movie_root_folder_path: Mapped[str] = mapped_column(String(1024), default="")
    minimum_availability: Mapped[str] = mapped_column(String(16), default="released")
    tv_quality_profile_id: Mapped[int | None] = mapped_column(Integer)
    tv_root_folder_path: Mapped[str] = mapped_column(String(1024), default="")
    search_on_add: Mapped[bool] = mapped_column(Boolean, default=True)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    # filters: released from this year on, rated at least this on TMDB, cameos and appearances as themselves too
    min_year: Mapped[int | None] = mapped_column(Integer)
    min_rating: Mapped[float | None] = mapped_column(Float)
    appearances: Mapped[bool] = mapped_column(Boolean, default=False)
    # "movie:123" / "tv:456": what monitoring added, and what you deleted from that (never added again)
    added_titles: Mapped[list[str]] = mapped_column(JSON, default=list)
    excluded: Mapped[list[str]] = mapped_column(JSON, default=list)
    # followed only: the titles you've been told about (None until the first check, which tells you about nothing)
    notified_titles: Mapped[list[str] | None] = mapped_column(JSON)
    added: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_sync: Mapped[datetime | None] = mapped_column(UTCDateTime())
