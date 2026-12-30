"""Settings > NAS (Mastarr's addition): network shares Mastarr mounts inside its container, each shown as a drive letter."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class NasShareRow(Base):
    __tablename__ = "nas_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    letter: Mapped[str] = mapped_column(String(1), unique=True)  # mounted at /nas/<letter>, shown as <letter>:\
    protocol: Mapped[str] = mapped_column(String(8))  # smb | nfs
    host: Mapped[str] = mapped_column(String(255))
    share: Mapped[str] = mapped_column(String(1024))  # SMB share name, or NFS export path
    username: Mapped[str] = mapped_column(String(255), default="")
    password: Mapped[str | None] = mapped_column(String(2048))  # encrypted (core.crypto)
    options: Mapped[str] = mapped_column(String(1024), default="")  # extra mount options
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
