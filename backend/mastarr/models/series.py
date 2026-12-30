"""The TV library: series, their episodes and episode files.

Sonarr src/NzbDrone.Core/{Tv/Series,Tv/Season,Tv/Episode,MediaFiles/EpisodeFile}.cs. A series points at its
metadata row (series_metadata, filled from TMDB) like movies do; seasons are stored on the series as JSON, as in
Sonarr. Episodes come from TMDB's season details instead of TVDB.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class SeriesRow(Base):
    __tablename__ = "series"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_metadata_id: Mapped[int] = mapped_column(ForeignKey("series_metadata.id", ondelete="RESTRICT"), unique=True)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    # NewItemMonitorTypes: all | none (new seasons found on refresh)
    monitor_new_items: Mapped[str] = mapped_column(String(8), default="all")
    # None: no profile (Mastarr: left that way by Library Import), so nothing is searched for it automatically
    quality_profile_id: Mapped[int | None] = mapped_column(ForeignKey("quality_profiles.id", ondelete="RESTRICT"), index=True)
    # SeriesTypes: standard | daily | anime (anime numbering is deferred)
    series_type: Mapped[str] = mapped_column(String(8), default="standard")
    season_folder: Mapped[bool] = mapped_column(Boolean, default=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True)
    root_folder_path: Mapped[str] = mapped_column(String(1024))
    added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    # [{"season_number": 1, "monitored": true}]
    seasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    # AddSeriesOptions while the first refresh is pending: {"monitor": str, "search_for_missing_episodes": bool, ...}
    add_options: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class EpisodeRow(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("series_id", "season_number", "episode_number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer)
    season_number: Mapped[int] = mapped_column(Integer)
    episode_number: Mapped[int] = mapped_column(Integer)
    absolute_episode_number: Mapped[int | None] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(512))
    overview: Mapped[str | None] = mapped_column(Text)
    air_date: Mapped[date | None] = mapped_column(Date, index=True)
    # The air time (UTC) from TVmaze when it agrees with TMDB's air date; None means only the day is known.
    air_date_utc: Mapped[datetime | None] = mapped_column(UTCDateTime(), index=True)
    runtime: Mapped[int] = mapped_column(Integer, default=0)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    # Sonarr keeps EpisodeFileId on the episode (0 = no file); several episodes can share one file.
    episode_file_id: Mapped[int] = mapped_column(Integer, default=0, index=True)
    last_search_time: Mapped[datetime | None] = mapped_column(UTCDateTime())


class EpisodeFileRow(Base):
    __tablename__ = "episode_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int] = mapped_column(Integer)
    relative_path: Mapped[str] = mapped_column(String(1024))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    date_added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    original_file_path: Mapped[str | None] = mapped_column(String(2048))
    scene_name: Mapped[str | None] = mapped_column(String(1024))
    release_group: Mapped[str | None] = mapped_column(String(256))
    quality: Mapped[dict[str, Any]] = mapped_column(JSON)
    indexer_flags: Mapped[int] = mapped_column(Integer, default=0)
    languages: Mapped[list[int]] = mapped_column(JSON, default=list)
    media_info: Mapped[dict[str, Any] | None] = mapped_column(JSON)
