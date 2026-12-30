"""Settings › Import (admin): preview and run an import from Radarr or Sonarr (spec addendum).

The API key is held in memory for the import session only; it never goes into a command body, a response or a log.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from mastarr import arrimport
from mastarr.arrimport import common, radarr, sonarr
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.indexers.base import db_call

router = APIRouter(prefix="/arrimport", tags=["import"])


class MappingIn(BaseModel):
    source: str = Field(max_length=4096)
    target: str = Field(max_length=4096)


class ConnectionIn(BaseModel):
    app: Literal["radarr", "sonarr"]
    url: str = Field(min_length=1, max_length=512)
    api_key: str = Field(min_length=1, max_length=256)
    path_mappings: list[MappingIn] = []


class RunIn(ConnectionIn):
    history: bool = True
    blocklist: bool = True
    settings: bool = True


def _mappings(body: ConnectionIn) -> list[common.PathMapping]:
    return [common.PathMapping(m.source.strip(), m.target.strip()) for m in body.path_mappings if m.source.strip() and m.target.strip()]


def _client(body: ConnectionIn) -> common.ArrClient:
    url = body.url.strip()
    if not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    return common.ArrClient(url, body.api_key.strip())


def _module(app: str) -> Any:
    return sonarr if app == "sonarr" else radarr


async def _fetch(body: ConnectionIn) -> dict[str, Any]:
    try:
        return await _module(body.app).fetch(_client(body))
    except common.ArrError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.post("/preview")
async def preview(body: ConnectionIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    data = await _fetch(body)
    return await db_call(lambda db: _module(body.app).preview(db, data, _mappings(body)))


@router.post("/run", status_code=201)
async def run(body: RunIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    session = common.ImportSession(body.app, _client(body), _mappings(body), {"history": body.history, "blocklist": body.blocklist, "settings": body.settings})
    token = common.open_session(session)
    command = commands.push(arrimport.COMMAND, {"token": token, "app": body.app})
    return {"token": token, "command": command.to_dict()}
