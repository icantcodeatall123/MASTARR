"""Monitored movie collections (Radarr Movies/Collections/MovieCollection.cs).

Mastarr lists collections straight from the movies' metadata (`movie_metadata.collection_tmdb_id`), so a row here only
exists once you've set a collection up: whether it's monitored and what its movies are added with.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class MovieCollectionRow(Base):
    __tablename__ = "movie_collections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tmdb_id: Mapped[int] = mapped_column(Integer, unique=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    monitored: Mapped[bool] = mapped_column(Boolean, default=False)
    quality_profile_id: Mapped[int | None] = mapped_column(Integer)  # None: added without a profile (managed by hand)
    root_folder_path: Mapped[str] = mapped_column(String(1024), default="")
    minimum_availability: Mapped[str] = mapped_column(String(16), default="released")
    search_on_add: Mapped[bool] = mapped_column(Boolean, default=True)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    # TMDB ids of its movies you deleted from the library: monitoring doesn't add them back (Radarr's import list
    # exclusions); adding one yourself takes it off
    excluded: Mapped[list[int]] = mapped_column(JSON, default=list)
    added: Mapped[datetime | None] = mapped_column(UTCDateTime())
    last_sync: Mapped[datetime | None] = mapped_column(UTCDateTime())
