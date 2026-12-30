"""Settings > Dashboard Link (`mastarr.dashboardlink`): its status line and Test button. Admins only; nothing here is
reachable from the dashboard, which never calls Mastarr."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from mastarr import dashboardlink
from mastarr import settings as app_settings
from mastarr.auth.deps import Principal, require_admin
from mastarr.core.crypto import MASK
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.settings.sections import DashboardLinkSettings

router = APIRouter(tags=["dashboard-link"])


class LinkTestIn(BaseModel):
    # The form's unsaved values; the mask (or nothing) means "use the saved one".
    supabase_url: str | None = None
    anon_key: str | None = None
    sync_token: str | None = None


@router.get("/dashboard-link/status")
def link_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return dashboardlink.status(app_settings.get(db, DashboardLinkSettings))


@router.post("/dashboard-link/test")
async def test_link(body: LinkTestIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    saved = await db_call(lambda db: app_settings.get(db, DashboardLinkSettings))

    def pick(value: str | None, stored: str) -> str:
        return stored if value is None or value == MASK else value.strip()

    try:
        config = DashboardLinkSettings(
            enabled=True,
            supabase_url=pick(body.supabase_url, saved.supabase_url),
            anon_key=pick(body.anon_key, saved.anon_key),
            sync_token=pick(body.sync_token, saved.sync_token),
        )
    except ValidationError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The Supabase URL must be an https:// address") from e
    if not config.anon_key or not config.sync_token:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Fill in the anon key and the sync token")
    try:
        await dashboardlink.ping(config)
    except dashboardlink.LinkError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    if (config.supabase_url, config.anon_key, config.sync_token) == (saved.supabase_url, saved.anon_key, saved.sync_token):
        dashboardlink.accepted(saved)
    expires = dashboardlink.token_expiry(config.sync_token)
    return {"ok": True, "token_expires": expires.isoformat() if expires else None}
