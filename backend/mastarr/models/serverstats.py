"""Server Stats (Mastarr's addition, after Tautulli): Plex's watch history and the streams Mastarr saw play.

`plex_plays` is Plex's own play history (/status/sessions/history/all), imported so the stats cover every user and
every kind of media from the start. `plex_streams` is Tautulli's session_history: what Mastarr saw while a stream
played (player, direct play or transcode, quality, bandwidth, paused time), written when the stream ends.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from mastarr.db import Base, UTCDateTime


class PlexPlayRow(Base):
    __tablename__ = "plex_plays"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)  # Plex's history id
    viewed_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    device_id: Mapped[int | None] = mapped_column(Integer)
    media_type: Mapped[str] = mapped_column(String(16), index=True)  # movie, episode, track, photo, clip, ...
    rating_key: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(512), default="")
    grandparent_title: Mapped[str | None] = mapped_column(String(512))  # the show, or a track's artist
    parent_title: Mapped[str | None] = mapped_column(String(512))  # the season, or a track's album
    season: Mapped[int | None] = mapped_column(Integer)
    episode: Mapped[int | None] = mapped_column(Integer)
    library_section_id: Mapped[int | None] = mapped_column(Integer, index=True)
    thumb: Mapped[str | None] = mapped_column(String(256))  # Plex image path: the movie's, show's or album's
    duration: Mapped[int | None] = mapped_column(Integer)  # ms, from the library (None: not known, or gone)
    # the recorded stream that stands for it (`history.match_streams`): 0 when none was recorded, None before recording
    stream_id: Mapped[int | None] = mapped_column(Integer, index=True)


class PlexStreamRow(Base):
    __tablename__ = "plex_streams"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_key: Mapped[str] = mapped_column(String(64))
    started: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    stopped: Mapped[datetime] = mapped_column(UTCDateTime())
    paused_seconds: Mapped[int] = mapped_column(Integer, default=0)
    account_id: Mapped[int] = mapped_column(Integer, index=True)
    user_name: Mapped[str] = mapped_column(String(256), default="")
    media_type: Mapped[str] = mapped_column(String(16))
    live: Mapped[bool] = mapped_column(Boolean, default=False)
    rating_key: Mapped[str | None] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(512), default="")
    grandparent_title: Mapped[str | None] = mapped_column(String(512))
    parent_title: Mapped[str | None] = mapped_column(String(512))
    library_section_id: Mapped[int | None] = mapped_column(Integer)
    player: Mapped[str] = mapped_column(String(256), default="")
    product: Mapped[str] = mapped_column(String(128), default="")
    platform: Mapped[str] = mapped_column(String(128), default="")
    location: Mapped[str] = mapped_column(String(8), default="")  # lan or wan
    decision: Mapped[str] = mapped_column(String(16), default="")  # direct play, copy (direct stream) or transcode
    video_decision: Mapped[str | None] = mapped_column(String(16))
    audio_decision: Mapped[str | None] = mapped_column(String(16))
    source_resolution: Mapped[str | None] = mapped_column(String(16))
    stream_resolution: Mapped[str | None] = mapped_column(String(16))
    bandwidth: Mapped[int | None] = mapped_column(Integer)  # kbps
    duration: Mapped[int | None] = mapped_column(Integer)  # ms
    view_offset: Mapped[int | None] = mapped_column(Integer)  # ms, where it stopped
