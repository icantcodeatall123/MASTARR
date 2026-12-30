"""First-run setup, the admin's sign-in and the current user. Mastarr is the server owner's: only admins sign in
(everyone else's requests come from their Plex watchlists)."""

from __future__ import annotations

import time
from collections import defaultdict, deque

import json
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mastarr.api.v1.schemas import Message, UserOut
from mastarr.auth.deps import Principal, create_session, current_user, end_session, optional_principal
from mastarr import settings
from mastarr.auth.permissions import Permission, is_admin
from mastarr.core.security import hash_password, verify_password
from mastarr.db import get_db
from mastarr.models import User
from mastarr.models.user import UserType
from mastarr.settings.sections import GeneralSettings

router = APIRouter(prefix="/auth", tags=["auth"])

# Simple in-memory brute-force guard: max failures per client+username in a sliding window.
_FAIL_WINDOW = 15 * 60
_FAIL_LIMIT = 10
_failures: dict[str, deque[float]] = defaultdict(deque)


def _throttle_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "?"
    return f"{host}|{username.lower()}"


def _check_throttle(key: str) -> None:
    window = _failures[key]
    cutoff = time.monotonic() - _FAIL_WINDOW
    while window and window[0] < cutoff:
        window.popleft()
    if not window:
        del _failures[key]  # nothing recent: no entry kept for every address that ever signed in
        return
    if len(window) >= _FAIL_LIMIT:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed sign-in attempts. Try again later.")


class MediaServers(BaseModel):
    """Which media servers Mastarr works with (Settings > General)."""

    plex: bool
    jellyfin: bool


class AuthStatus(BaseModel):
    setup_required: bool
    authenticated: bool
    user: UserOut | None = None
    via_api_key: bool = False
    servers: MediaServers
    language: str = "en"  # Settings > General: the app's language (each user can pick theirs)


class SetupRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=8, max_length=256)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=256)


def _user_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User)) or 0


@router.get("/status", response_model=AuthStatus)
def auth_status(db: Session = Depends(get_db, scope="function"), principal: Principal | None = Depends(optional_principal)) -> AuthStatus:
    general = settings.get(db, GeneralSettings)
    return AuthStatus(
        setup_required=_user_count(db) == 0,
        authenticated=principal is not None,
        user=UserOut.of(principal.user) if principal and principal.user else None,
        via_api_key=bool(principal and principal.via_api_key),
        servers=MediaServers(plex=general.use_plex, jellyfin=general.use_jellyfin),
        language=general.language,
    )


@router.post("/setup", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def setup(body: SetupRequest, request: Request, response: Response, db: Session = Depends(get_db, scope="function")) -> UserOut:
    """Create the first (admin) account. Only allowed while no users exist."""
    if _user_count(db) > 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "Setup has already been completed")
    user = User(
        user_type=UserType.LOCAL,
        username=body.username.strip(),
        display_name=body.username.strip(),
        password_hash=hash_password(body.password),
        permissions=int(Permission.ADMIN),
    )
    db.add(user)
    db.flush()
    create_session(db, user, response, request.headers.get("user-agent"))
    return UserOut.of(user)


@router.post("/login", response_model=UserOut)
def login(body: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db, scope="function")) -> UserOut:
    key = _throttle_key(request, body.username)
    _check_throttle(key)
    user = db.query(User).filter(func.lower(User.username) == body.username.strip().lower()).one_or_none()
    # only admins sign in: the people the server is shared with request through their Plex watchlists
    if user is None or not is_admin(user.permissions) or not verify_password(user.password_hash, body.password):
        _failures[key].append(time.monotonic())
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Incorrect username or password")
    _failures.pop(key, None)
    create_session(db, user, response, request.headers.get("user-agent"))
    return UserOut.of(user)


@router.post("/logout", response_model=Message)
def logout(request: Request, response: Response, db: Session = Depends(get_db, scope="function")) -> Message:
    end_session(db, request, response)
    return Message(message="Signed out")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)) -> UserOut:
    return UserOut.of(user)


PREFERENCES_LIMIT = 64 * 1024  # bytes of JSON per user


@router.get("/me/preferences")
def preferences(user: User = Depends(current_user)) -> dict[str, Any]:
    """How the UI is set up for this user (`usePreference` in the UI)."""
    return dict(user.preferences or {})


@router.patch("/me/preferences")
def update_preferences(
    changes: dict[str, Any] = Body(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db, scope="function"),
) -> dict[str, Any]:
    """Merge preferences in; a null value forgets that one."""
    merged = dict(user.preferences or {})
    for key, value in changes.items():
        if not key or len(key) > 100:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Preference names are 1 to 100 characters")
        if value is None:
            merged.pop(key, None)
        else:
            merged[key] = value
    if len(json.dumps(merged)) > PREFERENCES_LIMIT:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Too many preferences")
    user = db.merge(user)
    user.preferences = merged
    return merged


@router.post("/me/password", response_model=Message)
def change_password(body: ChangePasswordRequest, user: User = Depends(current_user)) -> Message:
    if user.user_type != UserType.LOCAL:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plex accounts sign in through Plex and have no local password")
    if not verify_password(user.password_hash, body.current_password):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    user.password_hash = hash_password(body.new_password)
    return Message(message="Password changed")
