"""In-app notifications for the signed-in user (top-bar bell), and the kinds they turned off."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from mastarr import notifications
from mastarr.api.v1.schemas import Message
from mastarr.auth.deps import current_user
from mastarr.db import get_db
from mastarr.models import Notification, User
from mastarr.notifications import notify as notify  # re-exported for callers of the old location

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    kind: str
    title: str
    body: str | None
    link: str | None
    created_at: datetime
    read_at: datetime | None


class KindOut(BaseModel):
    kind: str
    group: str
    label: str
    on: bool


class KindsIn(BaseModel):
    off: list[str]


@router.get("", response_model=list[NotificationOut])
def list_notifications(db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> list[Notification]:
    """The latest, leaving out the kinds turned off since."""
    return (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.kind.not_in(notifications.muted(user)))
        .order_by(Notification.created_at.desc())
        .limit(50)
        .all()
    )


@router.post("/{notification_id}/read", response_model=Message)
def mark_read(notification_id: int, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> Message:
    item = db.get(Notification, notification_id)
    if item is None or item.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    item.read_at = item.read_at or datetime.now(UTC)
    return Message(message="ok")


@router.post("/read-all", response_model=Message)
def mark_all_read(db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> Message:
    db.query(Notification).filter(Notification.user_id == user.id, Notification.read_at.is_(None)).update(
        {Notification.read_at: datetime.now(UTC)}
    )
    return Message(message="ok")


def _kinds(user: User) -> list[KindOut]:
    off = notifications.muted(user)
    return [KindOut(kind=k, group=notifications.KINDS[k][0], label=notifications.KINDS[k][1], on=k not in off) for k in notifications.kinds_for(user)]


@router.get("/kinds", response_model=list[KindOut])
def kinds(user: User = Depends(current_user)) -> list[KindOut]:
    """What the bell can tell this user, and whether it does."""
    return _kinds(user)


@router.put("/kinds", response_model=list[KindOut])
def set_kinds(body: KindsIn, db: Session = Depends(get_db, scope="function"), user: User = Depends(current_user)) -> list[KindOut]:
    """Turn these kinds off and the rest on."""
    user = db.merge(user)
    notifications.set_muted(user, body.off)
    return _kinds(user)
