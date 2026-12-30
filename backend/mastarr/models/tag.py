from __future__ import annotations

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base


class Tag(Base):
    """Radarr: src/NzbDrone.Core/Tags/Tag.cs (Id + Label). Usage links are added with movies/series."""

    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    label: Mapped[str] = mapped_column(String(128), unique=True)
