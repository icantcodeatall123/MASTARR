"""The people the admin's Plex server is shared with, as Mastarr users. They never sign in: Mastarr reads their Plex
watchlists through the admin's account (`requests.watchlist`, Friends' Watchlists) and requests what they add, in their
name and under their quotas and content rules.

Ported from Seerr's GET /settings/plex/users and POST /user/import-from-plex: the owner's shared users with access to
the selected server, imported with the default permissions.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.indexers.base import db_call
from mastarr.models import User
from mastarr.models.user import UserType
from mastarr.plex import plextv
from mastarr.plex import service as plex
from mastarr.settings.sections import UserDefaultSettings


class SignInError(Exception):
    """Plex isn't linked, or the server isn't chosen (the status code to answer with)."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


async def importable() -> list[dict[str, object]]:
    """Seerr GET /settings/plex/users: the owner's shared users with access to the selected server."""
    value, token = await db_call(lambda db: (plex.plex_settings(db), plex.owner_token(db)))
    if not token or not value.machine_id:
        raise SignInError(409, "Link Plex and choose a server first.")
    users = await plextv.get_shared_users(value.client_id, token)
    known = await db_call(lambda db: {u.plex_id for u in db.query(User).filter(User.plex_id.is_not(None))})
    return [{**u, "imported": u["id"] in known} for u in users if value.machine_id in u["servers"]]


async def import_users(plex_ids: list[int]) -> list[int]:
    """Seerr POST /user/import-from-plex: users the server is shared with, with the default permissions."""
    available = {u["id"]: u for u in await importable()}

    def create(db: Session) -> list[int]:
        defaults = settings.get(db, UserDefaultSettings).default_permissions
        created = []
        for plex_id in plex_ids:
            found = available.get(plex_id)
            if found is None or db.query(User).filter(User.plex_id == plex_id).first() is not None:
                continue
            user = User(user_type=UserType.PLEX, plex_id=plex_id, plex_username=found["username"] or found["title"], email=found["email"], avatar=found["thumb"], permissions=defaults)
            db.add(user)
            db.flush()
            created.append(user.id)
        return created

    return await db_call(create)
