"""Users and login sessions.

Fields follow Seerr's User entity (server/entity/User.ts), trimmed to what the spec needs:
Plex identity, permissions bitmask, quotas, plus Mastarr's per-user content rules.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import JSON, BigInteger, Boolean, Float, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from mastarr.db import Base, UTCDateTime, utcnow


class UserType(StrEnum):
    LOCAL = "local"
    PLEX = "plex"
    JELLYFIN = "jellyfin"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_type: Mapped[str] = mapped_column(String(16), default=UserType.LOCAL)
    username: Mapped[str | None] = mapped_column(String(128), unique=True)
    email: Mapped[str | None] = mapped_column(String(255))
    display_name: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    avatar: Mapped[str | None] = mapped_column(String(1024))

    plex_id: Mapped[int | None] = mapped_column(Integer, unique=True)
    plex_username: Mapped[str | None] = mapped_column(String(255))
    plex_token: Mapped[str | None] = mapped_column(String(1024))  # encrypted (mastarr.core.crypto)

    # Seerr's jellyfinUserId / jellyfinUsername: their account on the Jellyfin server (Settings > Jellyfin)
    jellyfin_user_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    jellyfin_username: Mapped[str | None] = mapped_column(String(255))

    permissions: Mapped[int] = mapped_column(BigInteger, default=0)

    # Seerr quota fields: None means "use the global default"
    movie_quota_limit: Mapped[int | None] = mapped_column(Integer)
    movie_quota_days: Mapped[int | None] = mapped_column(Integer)
    tv_quota_limit: Mapped[int | None] = mapped_column(Integer)
    tv_quota_days: Mapped[int | None] = mapped_column(Integer)

    # Content rules (spec: Users, auth, and permissions)
    min_imdb_rating: Mapped[float | None] = mapped_column(Float)
    min_imdb_votes: Mapped[int | None] = mapped_column(Integer)
    allowed_certifications: Mapped[list[str] | None] = mapped_column(JSON)
    content_rules_apply_manual: Mapped[bool] = mapped_column(Boolean, default=False)

    # How the UI is set up for them (poster options and sizes, views): Mastarr's own, kept with the user so it
    # survives a new browser, port or computer
    preferences: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, onupdate=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    sessions: Mapped[list[UserSession]] = relationship(back_populates="user", cascade="all, delete-orphan")

    @property
    def name(self) -> str:
        return self.display_name or self.plex_username or self.jellyfin_username or self.username or self.email or f"User {self.id}"


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime())
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
    user_agent: Mapped[str | None] = mapped_column(String(512))

    user: Mapped[User] = relationship(back_populates="sessions")
