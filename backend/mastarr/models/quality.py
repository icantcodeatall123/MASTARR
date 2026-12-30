"""Quality definitions and quality profiles.

Movies and TV keep separate rows (media_type) because Radarr and Sonarr use different quality IDs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class QualityDefinitionRow(Base):
    """Radarr/Sonarr Qualities/QualityDefinition.cs. Sizes are MB per minute of runtime."""

    __tablename__ = "quality_definitions"
    __table_args__ = (UniqueConstraint("media_type", "quality_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))  # movie | tv
    quality_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(64))
    group_name: Mapped[str | None] = mapped_column(String(64))
    weight: Mapped[int] = mapped_column(Integer)
    min_size: Mapped[float | None] = mapped_column(Float)
    max_size: Mapped[float | None] = mapped_column(Float)
    preferred_size: Mapped[float | None] = mapped_column(Float)


class QualityProfileRow(Base):
    """Radarr/Sonarr Profiles/Qualities/QualityProfile.cs.

    `items` holds QualityProfileQualityItem trees as JSON:
    {"quality_id": int|None, "id": group id|None, "name": str|None, "allowed": bool, "items": [...]}.
    `format_items` holds [{"format_id": int, "score": int}] once custom formats exist (phase 7).
    """

    __tablename__ = "quality_profiles"
    __table_args__ = (UniqueConstraint("media_type", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(128))
    upgrade_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    cutoff: Mapped[int] = mapped_column(Integer)
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    min_format_score: Mapped[int] = mapped_column(Integer, default=0)
    cutoff_format_score: Mapped[int] = mapped_column(Integer, default=0)
    min_upgrade_format_score: Mapped[int] = mapped_column(Integer, default=1)
    format_items: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # Radarr only (movies): profile language; Language.Original (-2) by default.
    language: Mapped[int | None] = mapped_column(Integer)
    # Mastarr: the largest release the profile grabs, in GiB (a series: per episode); None = no limit.
    max_file_size: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
