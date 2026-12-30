"""Custom formats.

Radarr/Sonarr src/NzbDrone.Core/CustomFormats/CustomFormat.cs. Movies and TV keep separate formats (media_type):
their condition types and values differ (Radarr's quality sources, Sonarr's release type...). `specifications`
is stored in the same shape Radarr/Sonarr import and export, so TRaSH JSON round-trips:
[{"name", "implementation", "negate", "required", "fields": {"value": ...}}].
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class CustomFormatRow(Base):
    __tablename__ = "custom_formats"
    __table_args__ = (UniqueConstraint("media_type", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    name: Mapped[str] = mapped_column(String(256))
    include_when_renaming: Mapped[bool] = mapped_column(Boolean, default=False)
    specifications: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
