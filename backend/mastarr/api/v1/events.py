"""Server-Sent Events stream. Browsers authenticate with the session cookie; API clients may pass ?apikey=."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from mastarr import live
from mastarr.auth.deps import Principal, require_admin, resolve_principal
from mastarr.db import session_scope
from mastarr.realtime import broker

router = APIRouter(tags=["events"])


def _identify(request: Request) -> tuple[int | None, bool] | None:
    # Resolved in a short-lived session so the long-running stream doesn't hold a DB connection.
    with session_scope() as db:
        principal = resolve_principal(request, db)
        return (principal.user_id, principal.is_admin) if principal else None


@router.get("/events")
async def events(request: Request) -> StreamingResponse:
    identity = await asyncio.to_thread(_identify, request)
    if identity is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    user_id, admin = identity

    async def stream():
        async for chunk in broker.stream(user_id, admin):
            if await request.is_disconnected():
                break
            yield chunk

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/live")
def live_activity(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What's running now and what finished last (the sidebar's live line; `live.updated` keeps it current)."""
    return live.snapshot()
