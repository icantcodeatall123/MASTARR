"""Following > Lists (admin): check a list's address, sync the lists now, connect Simkl, read an IMDb export
(mastarr.requests.lists). The lists themselves are saved with the requests settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from mastarr import settings
from mastarr.auth.deps import Principal, require_admin
from mastarr.core import crypto
from mastarr.indexers.base import db_call
from mastarr.plex.watchlist import describe
from mastarr.requests import lists
from mastarr.scheduler import scheduler
from mastarr.settings.sections import RequestSettings

router = APIRouter(prefix="/importlist", tags=["requests"])


class ListTestIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    trakt_client_id: str = Field("", max_length=256, description="Empty or masked: the saved one")


def _given(value: str, saved: str) -> str:
    value = value.strip()
    return saved if not value or value == crypto.MASK else value


@router.post("/test")
async def test_list(body: ListTestIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Read the list now: what it is, how many titles, the first few."""
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    try:
        source, items = await lists.read(body.url, _given(body.trakt_client_id, config.trakt_client_id), preview=True, simkl=(config.simkl_client_id, config.simkl_token))
    except lists.ListError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    return {"site": source.site, "description": source.describe(), "count": len(items), "items": [describe(i) for i in items[:8]]}


class SimklPinIn(BaseModel):
    client_id: str = Field("", max_length=256, description="Empty or masked: the saved one")


@router.post("/simkl/pin")
async def simkl_pin(body: SimklPinIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Start connecting Simkl: the code to enter at simkl.com/pin. The Client ID given is saved."""
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    client_id = _given(body.client_id, config.simkl_client_id)
    try:
        pin = await lists.simkl_pin(client_id)
    except lists.ListError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    if client_id != config.simkl_client_id:
        await db_call(lambda db: settings.save(db, settings.get(db, RequestSettings).model_copy(update={"simkl_client_id": client_id})))
    return pin


@router.post("/simkl/pin/{user_code}")
async def simkl_poll(user_code: str, _: Principal = Depends(require_admin)) -> dict[str, bool]:
    """Whether the code was entered yet; once it was, the account is connected (its token kept, encrypted)."""
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    try:
        token = await lists.simkl_token(config.simkl_client_id, user_code)
    except lists.ListError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    if token:
        await db_call(lambda db: settings.save(db, settings.get(db, RequestSettings).model_copy(update={"simkl_token": token})))
    return {"connected": bool(token)}


@router.delete("/simkl", status_code=status.HTTP_204_NO_CONTENT)
async def simkl_disconnect(_: Principal = Depends(require_admin)) -> None:
    await db_call(lambda db: settings.save(db, settings.get(db, RequestSettings).model_copy(update={"simkl_token": ""})))


class ImdbExportIn(BaseModel):
    name: str = Field("", max_length=128)
    csv: str = Field(min_length=1, max_length=5_000_000)
    user_id: int
    rules_user_id: int | None = None


@router.post("/imdb")
async def import_imdb_export(body: ImdbExportIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """An IMDb list or watchlist export, requested once as `user_id` (IMDb's lists can't be read on a schedule)."""
    from mastarr.requests import watchlist

    try:
        items = lists.imdb_csv(body.csv)
    except lists.ListError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e)) from e
    owner = f"imdb:{(body.name.strip() or 'export').lower()[:48]}"
    counts = await watchlist.process(owner, body.user_id, body.rules_user_id, items, "list")
    return {"titles": len(items), **counts}


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
def sync_lists(_: Principal = Depends(require_admin)) -> dict[str, bool]:
    scheduler.run_now(lists.TASK)
    return {"started": True}
