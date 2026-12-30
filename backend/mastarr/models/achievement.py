"""Achievements and milestones (Mastarr's addition, mastarr/achievements.py): when each badge was earned."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class AchievementRow(Base):
    __tablename__ = "achievements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(64), unique=True)
    unlocked_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # earned before Mastarr counted (the library already had 1,000 titles): listed, never celebrated
    quiet: Mapped[bool] = mapped_column(Boolean, default=False)
