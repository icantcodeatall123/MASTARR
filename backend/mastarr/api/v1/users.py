"""User management (admin), including importing Plex users the server is shared with."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr.api.v1.schemas import Message, UserOut
from mastarr.auth import plex as plex_auth
from mastarr.auth.deps import Principal, require_admin
from mastarr.auth.permissions import ASSIGNABLE, is_admin
from mastarr.db import get_db
from mastarr.models import User
from mastarr.plex.plextv import PlexTvError
from mastarr.realtime import broker

router = APIRouter(prefix="/users", tags=["users"])


class PermissionInfo(BaseModel):
    value: int
    key: str
    label: str
    description: str


class UserUpdate(BaseModel):
    display_name: str | None = Field(None, max_length=255)
    email: str | None = Field(None, max_length=255)
    permissions: int | None = Field(None, ge=0)
    movie_quota_limit: int | None = Field(None, ge=0)
    movie_quota_days: int | None = Field(None, ge=1)
    tv_quota_limit: int | None = Field(None, ge=0)
    tv_quota_days: int | None = Field(None, ge=1)
    min_imdb_rating: float | None = Field(None, ge=0, le=10)
    min_imdb_votes: int | None = Field(None, ge=0)
    allowed_certifications: list[str] | None = None
    content_rules_apply_manual: bool | None = None


@router.get("/plex")
async def importable_plex_users(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Seerr's GET /settings/plex/users: the server's shared users, and whether each is imported."""
    try:
        return await plex_auth.importable()
    except plex_auth.SignInError as e:
        raise HTTPException(e.status, str(e)) from e
    except PlexTvError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


class ImportPlexIn(BaseModel):
    plex_ids: list[int]


@router.post("/plex/import")
async def import_plex_users(body: ImportPlexIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        created = await plex_auth.import_users(body.plex_ids)
    except plex_auth.SignInError as e:
        raise HTTPException(e.status, str(e)) from e
    except PlexTvError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    broker.publish("user.updated", {"ids": created}, audience="admin")
    return {"imported": len(created)}


@router.get("/permissions", response_model=list[PermissionInfo])
def list_permissions(_: Principal = Depends(require_admin)) -> list[PermissionInfo]:
    return [PermissionInfo(value=int(p), key=p.name or "", label=label, description=desc) for p, label, desc in ASSIGNABLE]


@router.get("", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[UserOut]:
    return [UserOut.of(u) for u in db.query(User).order_by(User.id).all()]


def _get_user(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    return user


def _admin_count(db: Session) -> int:
    return sum(1 for u in db.query(User.permissions).all() if is_admin(u.permissions))


@router.get("/{user_id}", response_model=UserOut)
def get_user(user_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> UserOut:
    return UserOut.of(_get_user(db, user_id))


@router.put("/{user_id}", response_model=UserOut)
def update_user(
    user_id: int, body: UserUpdate, db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)
) -> UserOut:
    user = _get_user(db, user_id)
    changes: dict[str, Any] = body.model_dump(exclude_unset=True)
    if "permissions" in changes and changes["permissions"] is not None:
        removing_admin = is_admin(user.permissions) and not is_admin(changes["permissions"])
        if removing_admin and _admin_count(db) <= 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one admin must remain")
        if removing_admin and principal.user_id == user.id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot remove your own admin permission")
    elif "permissions" in changes:
        changes.pop("permissions")
    if "allowed_certifications" in changes and changes["allowed_certifications"] is not None:
        changes["allowed_certifications"] = sorted({c.strip().upper() for c in changes["allowed_certifications"] if c.strip()})
    for key, value in changes.items():
        setattr(user, key, value)
    db.flush()
    broker.publish("user.updated", {"id": user.id}, audience=user.id)
    return UserOut.of(user)


@router.delete("/{user_id}", response_model=Message)
def delete_user(user_id: int, db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)) -> Message:
    user = _get_user(db, user_id)
    if principal.user_id == user.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "You cannot delete your own account")
    if is_admin(user.permissions) and _admin_count(db) <= 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one admin must remain")
    db.delete(user)
    return Message(message="User deleted")
