from __future__ import annotations

from datetime import datetime

from sqlalchemy import Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class ScheduledTask(Base):
    """Persisted run history for a scheduled task (like Radarr's ScheduledTasks table)."""

    __tablename__ = "scheduled_tasks"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    interval_seconds: Mapped[int] = mapped_column(Integer)
    last_start: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_execution: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_duration_ms: Mapped[int | None] = mapped_column(Integer)
    last_status: Mapped[str | None] = mapped_column(String(16))  # success | failed
    last_error: Mapped[str | None] = mapped_column(Text)
