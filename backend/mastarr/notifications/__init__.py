"""Alerts: in-app notifications (the top bar's bell).

`alert` is what features call for something an admin must see: one in-app notification per admin. `level` says how
serious it is. Each notification has a kind from `KINDS`, and everyone turns off the kinds they don't want (`muted`).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from typing import Any, Literal

from sqlalchemy.orm import Session

from mastarr.auth.permissions import Permission, is_admin
from mastarr.db import session_scope
from mastarr.models import Notification, User
from mastarr.realtime import broker

log = logging.getLogger(__name__)

Level = Literal["info", "success", "warning", "critical"]

# What the bell tells people, by kind (Mastarr's): (group, the switch's label). Admins hear about every kind, everyone
# else only about their own requests (`PERSONAL`)
KINDS: dict[str, tuple[str, str]] = {
    "download_client": ("Downloads", "The download client stops or starts answering"),
    "manual_import": ("Downloads", "A download needs a manual import"),
    "stalled": ("Downloads", "Stalled downloads were removed"),
    "rar_guard": ("Downloads", "A RAR release was deleted"),
    "drives": ("Drives", "A drive goes offline or comes back"),
    "nas": ("Drives", "A NAS share disconnects or reconnects"),
    "collections": ("Library", "Movies were added from monitored collections"),
    "people": ("Library", "Titles were added from people and studios you follow"),
    "upgrades": ("Library", "Titles stopped being searched for upgrades"),
    "request.pending": ("Requests", "A request is waiting for approval"),
    "request.failed": ("Requests", "A request failed"),
    "request.auto": ("Requests", "Something was requested from your watchlist"),
    "request.approved": ("Requests", "Your request was approved"),
    "request.declined": ("Requests", "Your request was declined"),
    "request.available": ("Requests", "Your request is ready to watch"),
    "summary": ("Mastarr", "Your week in Mastarr"),
    "updates": ("Mastarr", "A new version of Mastarr is out"),
    "system": ("Mastarr", "Mastarr was restored from a backup"),
}
PERSONAL = ("request.auto", "request.approved", "request.declined", "request.available", "request.failed")
OFF_KEY = "notifications.off"  # the user's preference: the kinds they turned off


def muted(user: User) -> set[str]:
    """The kinds someone turned off."""
    return {k for k in (user.preferences or {}).get(OFF_KEY) or [] if isinstance(k, str)}


def kinds_for(user: User) -> list[str]:
    """The kinds someone can get."""
    return list(KINDS) if is_admin(user.permissions) else list(PERSONAL)


def set_muted(user: User, off: Iterable[str]) -> None:
    """Turn off these kinds (of the ones they can get) and turn the rest back on."""
    chosen = set(off)
    user.preferences = {**(user.preferences or {}), OFF_KEY: [k for k in kinds_for(user) if k in chosen]}


def notification_to_dict(item: Notification) -> dict[str, Any]:
    return {
        "id": item.id,
        "kind": item.kind,
        "title": item.title,
        "body": item.body,
        "link": item.link,
        "created_at": item.created_at.isoformat(),
        "read_at": item.read_at.isoformat() if item.read_at else None,
    }


def notify(db: Session, user_id: int, kind: str, title: str, body: str | None = None, link: str | None = None) -> None:
    """Create an in-app notification and push it to the user's open sessions, unless they turned its kind off."""
    user = db.get(User, user_id)
    if user is not None and kind in muted(user):
        return
    item = Notification(user_id=user_id, kind=kind, title=title, body=body, link=link)
    db.add(item)
    db.flush()
    broker.publish("notification.new", notification_to_dict(item), audience=user_id)


def notify_admins(db: Session, kind: str, title: str, body: str | None = None, link: str | None = None) -> None:
    admins = db.query(User).filter(User.permissions.op("&")(int(Permission.ADMIN)) != 0).all()
    for user in admins:
        notify(db, user.id, kind, title, body, link)


async def alert(kind: str, title: str, body: str, *, level: Level = "warning", link: str | None = None) -> None:
    """Tell every admin in the app (the top bar's bell). Never raises: an alert must not break its caller."""

    def in_app() -> None:
        with session_scope() as db:
            notify_admins(db, kind, title, body, link)

    try:
        await asyncio.to_thread(in_app)
    except Exception:  # noqa: BLE001
        log.exception("Could not store the %s notification", kind)
