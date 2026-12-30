"""Library > Posters (Mastarr's addition, mastarr/posters): every image made for a title, where its artwork came from,
and whether Plex has it."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String, UniqueConstraint, false, true
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime, utcnow


class PosterAssetRow(Base):
    __tablename__ = "poster_assets"
    __table_args__ = (UniqueConstraint("media_type", "title_id", "kind", "season_number", "episode_number", "name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(16))  # movie | tv | collection
    title_id: Mapped[int] = mapped_column(Integer, index=True)  # the movie or series (0 for a collection)
    kind: Mapped[str] = mapped_column(String(16))  # poster | background | season | titlecard
    season_number: Mapped[int] = mapped_column(Integer, default=-1)  # -1: not a season's or an episode's
    episode_number: Mapped[int] = mapped_column(Integer, default=-1)
    name: Mapped[str] = mapped_column(String(512), default="")  # a collection's name
    rating_key: Mapped[str | None] = mapped_column(String(32))  # what it was uploaded to in Plex
    source: Mapped[str] = mapped_column(String(16))  # tmdb | fanart | tvdb | plex | upload | url
    source_url: Mapped[str | None] = mapped_column(String(1024))
    language: Mapped[str | None] = mapped_column(String(8))  # xx: textless
    fallback: Mapped[bool] = mapped_column(Boolean, default=False)  # not from the first source in the order
    custom: Mapped[bool] = mapped_column(Boolean, default=False)  # chosen or uploaded by hand: runs leave it alone
    # put back to Plex's own artwork: runs don't upload it again until it's picked, made again or started over
    plex_own: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # the title is on it (Mastarr drew it, or the image came as it is): the library can leave it out under the poster
    titled: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    file: Mapped[str] = mapped_column(String(1024))  # inside the asset folder
    file_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    uploaded_at: Mapped[datetime | None] = mapped_column(UTCDateTime())
    uploaded_hash: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(String(512))
