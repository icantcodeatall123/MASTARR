"""The movie library: root folders, movies and their files.

Radarr src/NzbDrone.Core/{RootFolders/RootFolder,Movies/Movie,MediaFiles/MovieFile}.cs. A movie points at its
metadata row (movie_metadata, filled from TMDB in phase 6) the way Radarr's Movie points at MovieMetadata.
Root folders carry a media type so Sonarr's root folders (phase 9) live in the same table.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class RootFolderRow(Base):
    __tablename__ = "root_folders"
    __table_args__ = (UniqueConstraint("media_type", "path"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(String(1024))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class MovieRow(Base):
    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_metadata_id: Mapped[int] = mapped_column(ForeignKey("movie_metadata.id", ondelete="RESTRICT"), unique=True)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    # MovieStatusType name: tba | announced | inCinemas | released
    minimum_availability: Mapped[str] = mapped_column(String(16), default="released")
    # None: no profile (Mastarr: left that way by Library Import), so nothing is searched for it automatically
    quality_profile_id: Mapped[int | None] = mapped_column(ForeignKey("quality_profiles.id", ondelete="RESTRICT"), index=True)
    path: Mapped[str] = mapped_column(String(1024), unique=True)
    root_folder_path: Mapped[str] = mapped_column(String(1024))
    added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    tags: Mapped[list[int]] = mapped_column(JSON, default=list)
    # AddMovieOptions while the first search is pending: {"search_for_movie": bool, "monitor": str}
    add_options: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    last_search_time: Mapped[datetime | None] = mapped_column(UTCDateTime())
    # Mastarr: searches that found nothing while it had no file (`mastarr.missing`); a grab or an import starts again
    missing_searches: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Radarr keeps MovieFileId on the movie (0 = no file); movie_files.movie_id points back.
    movie_file_id: Mapped[int] = mapped_column(Integer, default=0)


class MovieFileRow(Base):
    __tablename__ = "movie_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    relative_path: Mapped[str] = mapped_column(String(1024))
    size: Mapped[int] = mapped_column(BigInteger, default=0)
    date_added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    original_file_path: Mapped[str | None] = mapped_column(String(2048))
    scene_name: Mapped[str | None] = mapped_column(String(1024))
    release_group: Mapped[str | None] = mapped_column(String(256))
    # QualityModel.to_dict(): {"quality": {...}, "revision": {"version", "real", "is_repack"}}
    quality: Mapped[dict[str, Any]] = mapped_column(JSON)
    indexer_flags: Mapped[int] = mapped_column(Integer, default=0)
    edition: Mapped[str | None] = mapped_column(String(256))
    languages: Mapped[list[int]] = mapped_column(JSON, default=list)
    # TODO(ref): MediaInfoModel (ffprobe) isn't read; the media info naming tokens stay empty.
    media_info: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class SubtitleFileRow(Base):
    """Extras/Subtitles/SubtitleFile.cs (an ExtraFile): subtitles imported next to a movie or episode file."""

    __tablename__ = "subtitle_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    movie_file_id: Mapped[int | None] = mapped_column(ForeignKey("movie_files.id", ondelete="CASCADE"), index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    episode_file_id: Mapped[int | None] = mapped_column(ForeignKey("episode_files.id", ondelete="CASCADE"), index=True)
    season_number: Mapped[int | None] = mapped_column(Integer)
    relative_path: Mapped[str] = mapped_column(String(1024))
    extension: Mapped[str] = mapped_column(String(16))
    language: Mapped[int] = mapped_column(Integer, default=0)
    language_tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    last_updated: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
