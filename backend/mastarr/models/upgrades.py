"""Scheduled upgrade searches that grabbed nothing (Mastarr's `mastarr.upgrades`): per movie or episode, for the file
on disk and the profile it had then."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class UpgradeSearchRow(Base):
    __tablename__ = "upgrade_searches"
    __table_args__ = (UniqueConstraint("media_type", "item_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))  # movie | tv (an episode)
    item_id: Mapped[int] = mapped_column(Integer)  # the movie or the episode
    file_id: Mapped[int] = mapped_column(Integer, default=0)  # the file the searches were for
    profile_key: Mapped[str] = mapped_column(String(64), default="")  # the profile and its cutoff then
    searches: Mapped[int] = mapped_column(Integer, default=0)
    last_search: Mapped[datetime | None] = mapped_column(UTCDateTime())
    stopped_at: Mapped[datetime | None] = mapped_column(UTCDateTime())  # gave up: searched no more until reset
    # Every better release the last search found was over a size limit: its cutoff counts as met (upgrades.capped)
    capped_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    capped_key: Mapped[str] = mapped_column(String(64), default="", server_default="")  # the size limits then
