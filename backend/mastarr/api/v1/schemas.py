"""Shared API response models."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from mastarr.auth.permissions import is_admin
from mastarr.models import User


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    username: str | None
    display_name: str | None
    email: str | None
    avatar: str | None
    user_type: str
    plex_username: str | None
    plex_linked: bool
    jellyfin_username: str | None = None
    permissions: int
    is_admin: bool
    movie_quota_limit: int | None
    movie_quota_days: int | None
    tv_quota_limit: int | None
    tv_quota_days: int | None
    min_imdb_rating: float | None
    min_imdb_votes: int | None
    allowed_certifications: list[str] | None
    content_rules_apply_manual: bool
    created_at: datetime

    @classmethod
    def of(cls, user: User) -> UserOut:
        return cls(
            id=user.id,
            name=user.name,
            username=user.username,
            display_name=user.display_name,
            email=user.email,
            avatar=user.avatar,
            user_type=user.user_type,
            plex_username=user.plex_username,
            jellyfin_username=user.jellyfin_username,
            plex_linked=user.plex_id is not None,
            permissions=user.permissions,
            is_admin=is_admin(user.permissions),
            movie_quota_limit=user.movie_quota_limit,
            movie_quota_days=user.movie_quota_days,
            tv_quota_limit=user.tv_quota_limit,
            tv_quota_days=user.tv_quota_days,
            min_imdb_rating=user.min_imdb_rating,
            min_imdb_votes=user.min_imdb_votes,
            allowed_certifications=user.allowed_certifications,
            content_rules_apply_manual=user.content_rules_apply_manual,
            created_at=user.created_at,
        )


class Message(BaseModel):
    message: str
