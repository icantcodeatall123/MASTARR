"""Authentication dependencies.

Two ways in, as in Radarr: the `X-Api-Key` header (or `apikey` query parameter) authenticates as
the API principal with admin rights; the `mastarr_session` cookie authenticates a signed-in admin. Mastarr is the
server owner's: other users never sign in (their requests come from their Plex watchlists).
"""

from __future__ import annotations

import hmac
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, joinedload

from mastarr import settings
from mastarr.auth.permissions import Permission, has_permission, is_admin
from mastarr.core.config import get_env
from mastarr.core.security import generate_session_token, hash_token
from mastarr.db import get_db, session_scope
from mastarr.models import User, UserSession
from mastarr.settings.sections import GeneralSettings

log = logging.getLogger(__name__)

SESSION_COOKIE = "mastarr_session"
SESSION_LIFETIME = timedelta(days=30)
# Refresh last_seen/expiry at most this often to avoid a write on every request.
SESSION_TOUCH_INTERVAL = timedelta(minutes=10)


@dataclass
class Principal:
    user: User | None  # None for the API key principal
    permissions: int
    via_api_key: bool = False

    @property
    def is_admin(self) -> bool:
        return is_admin(self.permissions)

    @property
    def user_id(self) -> int | None:
        return self.user.id if self.user else None


def _api_key_from(request: Request) -> str | None:
    return request.headers.get("X-Api-Key") or request.query_params.get("apikey")


def resolve_principal(request: Request, db: Session) -> Principal | None:
    supplied = _api_key_from(request)
    if supplied:
        expected = settings.get(db, GeneralSettings).api_key
        if expected and hmac.compare_digest(supplied, expected):
            return Principal(user=None, permissions=int(Permission.ADMIN), via_api_key=True)
        return None

    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    # the user comes in the same query (every request asks)
    session = db.query(UserSession).options(joinedload(UserSession.user)).filter(UserSession.token_hash == hash_token(token)).one_or_none()
    if session is None:
        return None
    now = datetime.now(UTC)
    expires = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=UTC)
    if expires < now:
        db.delete(session)
        return None
    last_seen = session.last_seen_at if session.last_seen_at.tzinfo else session.last_seen_at.replace(tzinfo=UTC)
    if now - last_seen > SESSION_TOUCH_INTERVAL:
        _touch(session.id, now)
    user = session.user
    if not is_admin(user.permissions):  # Mastarr is the owner's: nobody else signs in (an admin who lost the bit, say)
        return None
    return Principal(user=user, permissions=user.permissions)


def _touch(session_id: int, now: datetime) -> None:
    """Slide a session's expiry in a short transaction of its own, committed at once. Made in the request's session,
    the update held SQLite's one write lock until the endpoint returned: an async endpoint that awaits TMDB and stores
    what it fetched in another session (Discover's rows) then waited on its own request for the whole busy timeout,
    and every other request touching the same session queued behind it and failed with "database is locked"."""
    try:
        with session_scope() as db:
            db.query(UserSession).filter(UserSession.id == session_id).update({"last_seen_at": now, "expires_at": now + SESSION_LIFETIME}, synchronize_session=False)
    except OperationalError as e:  # busy: a later request slides it
        log.debug("Couldn't refresh session %s: %s", session_id, e)


def current_principal(request: Request, db: Session = Depends(get_db, scope="function")) -> Principal:
    principal = resolve_principal(request, db)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    return principal


def optional_principal(request: Request, db: Session = Depends(get_db, scope="function")) -> Principal | None:
    return resolve_principal(request, db)


def current_user(principal: Principal = Depends(current_principal)) -> User:
    if principal.user is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This endpoint needs a signed-in user, not the API key")
    return principal.user


def require_permission(*permissions: Permission, type: str = "and"):  # noqa: A002
    """Dependency factory mirroring Seerr's isAuthenticated(permissions, {type})."""

    def dependency(principal: Principal = Depends(current_principal)) -> Principal:
        if not has_permission(list(permissions), principal.permissions, type=type):  # type: ignore[arg-type]
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission to do this")
        return principal

    return dependency


require_admin = require_permission(Permission.ADMIN)


def create_session(db: Session, user: User, response: Response, user_agent: str | None) -> None:
    token = generate_session_token()
    now = datetime.now(UTC)
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            created_at=now,
            last_seen_at=now,
            expires_at=now + SESSION_LIFETIME,
            user_agent=(user_agent or "")[:512],
        )
    )
    user.last_login_at = now
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        httponly=True,
        samesite="lax",
        secure=get_env().secure_cookies,
        path="/",
    )


def end_session(db: Session, request: Request, response: Response) -> None:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        db.query(UserSession).filter(UserSession.token_hash == hash_token(token)).delete()
    response.delete_cookie(SESSION_COOKIE, path="/")
