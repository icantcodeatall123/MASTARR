"""Folder moves waiting for the late-night slot (Mastarr's addition, mediafiles/move.py): a title keeps its folder until
then, so nothing is moved while someone may be watching from it."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class ScheduledMoveRow(Base):
    """One title's folder to move at `run_at`; `attempts` counts the moves that failed already (a file in use)."""

    __tablename__ = "scheduled_moves"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    title_id: Mapped[int] = mapped_column(Integer, index=True)
    source: Mapped[str] = mapped_column(String(2048))
    destination: Mapped[str] = mapped_column(String(2048))
    run_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    created: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
