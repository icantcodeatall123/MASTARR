"""Stored decision engine evaluations.

Spec: every evaluation is stored with human-readable rejection reasons. One row per release per evaluation
(interactive search now; RSS sync and automatic searches from phase 8). Housekeeping prunes old rows.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class ReleaseEvaluationRow(Base):
    __tablename__ = "release_evaluations"
    __table_args__ = (Index("ix_release_evaluations_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    # Radarr ReleaseSourceType: rss | search | userInvokedSearch | interactiveSearch | releasePush
    source: Mapped[str] = mapped_column(String(32))
    media_type: Mapped[str] = mapped_column(String(8))
    guid: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    indexer_id: Mapped[int | None] = mapped_column(Integer)
    indexer: Mapped[str] = mapped_column(String(128), default="")
    profile_id: Mapped[int | None] = mapped_column(Integer)
    quality: Mapped[str | None] = mapped_column(String(64))
    custom_formats: Mapped[list[str]] = mapped_column(JSON, default=list)
    custom_format_score: Mapped[int] = mapped_column(Integer, default=0)
    approved: Mapped[bool] = mapped_column(Boolean)
    # [{"reason": DownloadRejectionReason name, "message": str, "type": "permanent" | "temporary"}]
    rejections: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
