"""Title metadata and the IMDb ratings dataset.

`MovieMetadataRow` follows Radarr src/NzbDrone.Core/Movies/MovieMetadata.cs (Radarr keeps metadata apart from the
library Movie, `MovieRow`). `SeriesMetadataRow` holds the metadata part of Sonarr's Series, filled
from TMDB instead of TVDB; seasons are a summary here; episodes are `EpisodeRow`. Ratings are flattened from
Radarr's Ratings (Imdb/Tmdb RatingChild) so they can be sorted and filtered in SQL.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Date, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class _TitleMetadata:
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tmdb_id: Mapped[int] = mapped_column(Integer, unique=True)
    imdb_id: Mapped[str | None] = mapped_column(String(16), index=True)
    title: Mapped[str] = mapped_column(String(512))
    original_title: Mapped[str | None] = mapped_column(String(512))
    original_language: Mapped[str | None] = mapped_column(String(8))
    # ISO 3166-1 codes of where it was made (TMDB origin_country / production countries); None until refreshed
    origin_countries: Mapped[list[str] | None] = mapped_column(JSON)
    # ISO 639-1 codes of the languages spoken in it (TMDB spoken_languages), for the import's audio check; None until read
    spoken_languages: Mapped[list[str] | None] = mapped_column(JSON)
    clean_title: Mapped[str | None] = mapped_column(String(512), index=True)
    year: Mapped[int] = mapped_column(Integer, default=0)
    overview: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    runtime: Mapped[int] = mapped_column(Integer, default=0)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    keywords: Mapped[list[str]] = mapped_column(JSON, default=list)
    certification: Mapped[str | None] = mapped_column(String(16))
    certification_country: Mapped[str | None] = mapped_column(String(2))
    tmdb_rating: Mapped[float | None] = mapped_column(Float)
    tmdb_votes: Mapped[int | None] = mapped_column(Integer)
    imdb_rating: Mapped[float | None] = mapped_column(Float, index=True)
    imdb_votes: Mapped[int | None] = mapped_column(Integer)
    popularity: Mapped[float | None] = mapped_column(Float)
    poster_path: Mapped[str | None] = mapped_column(String(128))
    backdrop_path: Mapped[str | None] = mapped_column(String(128))
    youtube_trailer_id: Mapped[str | None] = mapped_column(String(32))
    website: Mapped[str | None] = mapped_column(String(512))
    last_info_sync: Mapped[datetime | None] = mapped_column(UTCDateTime())


class MovieMetadataRow(_TitleMetadata, Base):
    __tablename__ = "movie_metadata"

    # MovieMetadata.CleanOriginalTitle (OriginalTitle.CleanMovieTitle()), for matching releases.
    clean_original_title: Mapped[str | None] = mapped_column(String(512), index=True)
    secondary_year: Mapped[int | None] = mapped_column(Integer)
    in_cinemas: Mapped[date | None] = mapped_column(Date)
    digital_release: Mapped[date | None] = mapped_column(Date)
    physical_release: Mapped[date | None] = mapped_column(Date)
    studio: Mapped[str | None] = mapped_column(String(256))
    collection_tmdb_id: Mapped[int | None] = mapped_column(Integer)
    collection_title: Mapped[str | None] = mapped_column(String(512))
    # the first-billed cast [{id, name, profile_path}], stored on a full refresh (Explore > Six Degrees)
    top_cast: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON)


class AlternativeTitleRow(Base):
    """Radarr Movies/AlternativeTitles/AlternativeTitle.cs: other titles a movie or series is released under (from TMDB).
    Series titles stand in for Sonarr's scene mappings."""

    __tablename__ = "alternative_titles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_metadata_id: Mapped[int | None] = mapped_column(ForeignKey("movie_metadata.id", ondelete="CASCADE"), index=True)
    series_metadata_id: Mapped[int | None] = mapped_column(ForeignKey("series_metadata.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(512))
    clean_title: Mapped[str] = mapped_column(String(512), index=True)
    source_type: Mapped[str] = mapped_column(String(16), default="tmdb")


class SeriesMetadataRow(_TitleMetadata, Base):
    __tablename__ = "series_metadata"

    tvdb_id: Mapped[int | None] = mapped_column(Integer, index=True)
    tvmaze_id: Mapped[int | None] = mapped_column(Integer)
    first_aired: Mapped[date | None] = mapped_column(Date)
    last_aired: Mapped[date | None] = mapped_column(Date)
    network: Mapped[str | None] = mapped_column(String(256))
    # [{season_number, name, episode_count, air_date, poster_path}]
    seasons: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class ImdbRatingRow(Base):
    """One row of IMDb's title.ratings.tsv.gz, keyed by tconst."""

    __tablename__ = "imdb_ratings"
    __table_args__ = {"sqlite_with_rowid": False}

    tconst: Mapped[str] = mapped_column(String(16), primary_key=True)
    rating: Mapped[float] = mapped_column(Float)
    votes: Mapped[int] = mapped_column(Integer)
