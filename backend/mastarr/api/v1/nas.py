"""Settings > NAS (admin): the network shares Mastarr mounts, each shown as a drive letter (mastarr.nas)."""

from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from mastarr import nas
from mastarr.auth.deps import Principal, require_admin
from mastarr.core import crypto
from mastarr.db import get_db, session_scope
from mastarr.models import NasShareRow

router = APIRouter(tags=["nas"])


class NasShareIn(BaseModel):
    letter: str = Field(min_length=1, max_length=1, description="Drive letter it's shown as")
    protocol: Literal["smb", "nfs"] = "smb"
    host: str = Field(min_length=1, max_length=255, description="The NAS's name or address, e.g. 192.168.1.10")
    share: str = Field(min_length=1, max_length=1024, description="SMB share name, or NFS export path")
    username: str = Field("", max_length=255)
    password: str = Field("", max_length=1024)
    options: str = Field("", max_length=1024)
    enabled: bool = True

    @field_validator("letter")
    @classmethod
    def _letter(cls, value: str) -> str:
        value = value.strip().upper()
        if not ("A" <= value <= "Z"):
            raise ValueError("A drive letter from A to Z")
        return value

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip().removeprefix("smb://").removeprefix("nfs://").strip("/\\")
        if not value or any(c in value for c in "/\\ ,"):
            raise ValueError("Just the NAS's name or address, e.g. 192.168.1.10")
        return value

    @field_validator("share")
    @classmethod
    def _share(cls, value: str) -> str:
        return value.strip().replace("\\", "/")

    @field_validator("options")
    @classmethod
    def _options(cls, value: str) -> str:
        if "credentials=" in value:
            raise ValueError("Put the login in Username and Password")
        return value.strip()


class NasTestIn(NasShareIn):
    id: int | None = None


def _out(row: NasShareRow) -> dict[str, Any]:
    share = nas.to_share(row)
    st = nas.status(row.letter)
    free = total = None
    if st.mounted and nas.is_mounted(share.mount_point):
        try:
            usage = shutil.disk_usage(share.mount_point)
            free, total = usage.free, usage.total
        except OSError:
            pass
    return {
        "id": row.id,
        "letter": row.letter,
        "shown_as": share.shown_as,
        "protocol": row.protocol,
        "host": row.host,
        "share": row.share,
        "username": row.username or "",
        "password": crypto.mask(row.password),
        "options": row.options or "",
        "enabled": row.enabled,
        "status": st.to_dict() | {"free": free, "total": total},
    }


def _share(body: NasShareIn, stored: NasShareRow | None, share_id: int = 0) -> nas.NasShare:
    password = body.password
    if password == crypto.MASK:
        password = (crypto.decrypt(stored.password) or "") if stored is not None else ""
    return nas.NasShare(share_id, body.letter, body.protocol, body.host, body.share, body.username.strip(), password, body.options, body.enabled)


def _check_letter(db: Session, letter: str, share_id: int | None) -> None:
    other = db.query(NasShareRow).filter(NasShareRow.letter == letter).first()
    if other is not None and other.id != share_id:
        raise HTTPException(status.HTTP_409_CONFLICT, f"{letter}:\\ is already a NAS share")


async def _remount() -> None:
    await asyncio.to_thread(nas.mount_all)


@router.get("/nas")
def list_shares(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"available": nas.available(), "windows": os.name == "nt", "shares": [_out(r) for r in db.query(NasShareRow).order_by(NasShareRow.letter).all()]}


@router.post("/nas/test")
async def test_share(body: NasTestIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    stored = await asyncio.to_thread(_stored, body.id)
    return (await asyncio.to_thread(nas.test, _share(body, stored))).to_dict()


def _stored(share_id: int | None) -> NasShareRow | None:
    if share_id is None:
        return None
    with session_scope() as db:
        row = db.get(NasShareRow, share_id)
        if row is not None:
            db.expunge(row)
        return row


@router.post("/nas", status_code=201)
async def create_share(body: NasShareIn, force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    with session_scope() as db:
        _check_letter(db, body.letter, None)
    share = _share(body, None)
    if not force_save and nas.available():
        result = await asyncio.to_thread(nas.test, share)
        if not result.ok:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, result.message)
    with session_scope() as db:
        row = NasShareRow(
            letter=share.letter, protocol=share.protocol, host=share.host, share=share.share, username=share.username,
            password=crypto.encrypt(share.password) or None, options=share.options, enabled=share.enabled,
        )  # fmt: skip
        db.add(row)
        db.flush()
        share_id = row.id
    await _remount()
    with session_scope() as db:
        return _out(db.get(NasShareRow, share_id))  # type: ignore[arg-type]


@router.put("/nas/{share_id}")
async def update_share(share_id: int, body: NasShareIn, force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    stored = await asyncio.to_thread(_stored, share_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "NAS share not found")
    with session_scope() as db:
        _check_letter(db, body.letter, share_id)
    share = _share(body, stored, share_id)
    if not force_save and body.enabled and nas.available():
        result = await asyncio.to_thread(nas.test, share)
        if not result.ok:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, result.message)
    old = nas.to_share(stored)
    if (old.letter, old.source, old.username, old.password, old.options) != (share.letter, share.source, share.username, share.password, share.options):
        await asyncio.to_thread(nas.unmount, old.mount_point)  # mounted again with the new details
        nas.forget(old.letter)
    with session_scope() as db:
        row = db.get(NasShareRow, share_id)
        assert row is not None
        row.letter, row.protocol, row.host, row.share = share.letter, share.protocol, share.host, share.share
        row.username, row.password, row.options, row.enabled = share.username, crypto.encrypt(share.password) or None, share.options, share.enabled
    await _remount()
    with session_scope() as db:
        return _out(db.get(NasShareRow, share_id))  # type: ignore[arg-type]


@router.delete("/nas/{share_id}", status_code=204)
async def delete_share(share_id: int, _: Principal = Depends(require_admin)) -> Response:
    stored = await asyncio.to_thread(_stored, share_id)
    if stored is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "NAS share not found")
    await asyncio.to_thread(nas.unmount, nas.to_share(stored).mount_point)
    nas.forget(stored.letter)
    with session_scope() as db:
        db.query(NasShareRow).filter_by(id=share_id).delete()
    await _remount()
    return Response(status_code=204)


@router.post("/nas/{share_id}/connect")
async def connect_share(share_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Reconnect now instead of at the next check."""
    if await asyncio.to_thread(_stored, share_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "NAS share not found")
    await _remount()
    with session_scope() as db:
        return _out(db.get(NasShareRow, share_id))  # type: ignore[arg-type]


# -- Windows' mapped drives, all at once ---------------------------------------------------------------------------------


class MappedIn(BaseModel):
    text: str = Field(max_length=100_000)


class DriveIn(BaseModel):
    letter: str = Field(min_length=1, max_length=1)
    host: str = Field(min_length=1, max_length=255)
    share: str = Field(min_length=1, max_length=1024)


class ImportIn(BaseModel):
    drives: list[DriveIn] = Field(min_length=1, max_length=26)
    login_from: int | None = Field(None, description="Use this share's login")
    username: str = Field("", max_length=255)
    password: str = Field("", max_length=1024)


@router.post("/nas/mapped")
def mapped_drives(body: MappedIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The network drives in `net use`'s output, and the logins of the shares already set up (to use for them too)."""
    rows = db.query(NasShareRow).order_by(NasShareRow.letter).all()
    taken = {r.letter for r in rows}
    drives = [{"letter": d.letter, "host": d.host, "share": d.share, "added": d.letter in taken} for d in nas.parse_mapped(body.text)]
    logins = [{"id": r.id, "shown_as": f"{r.letter}:\\", "host": r.host, "username": r.username} for r in rows if r.protocol == "smb" and r.username]
    return {"drives": drives, "logins": logins}


@router.post("/nas/import")
async def import_drives(body: ImportIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Add Windows' mapped drives as NAS shares in one go: each is tested (when Mastarr can mount) and saved if it works."""
    username, password = body.username.strip(), body.password
    if body.login_from is not None:
        source = await asyncio.to_thread(_stored, body.login_from)
        if source is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "That share isn't set up any more")
        username, password = source.username or "", crypto.decrypt(source.password) or ""
    results = []
    added = False
    for drive in body.drives:
        try:
            spec = NasShareIn(letter=drive.letter, host=drive.host, share=drive.share, username=username, password=password)
        except ValueError as e:
            results.append({"letter": drive.letter.upper(), "ok": False, "message": str(e).splitlines()[-1]})
            continue
        with session_scope() as db:
            if db.query(NasShareRow).filter_by(letter=spec.letter).first() is not None:
                results.append({"letter": spec.letter, "ok": False, "message": f"{spec.letter}:\\ is already a NAS share"})
                continue
        share = _share(spec, None)
        message = "Added"
        if nas.available():
            result = await asyncio.to_thread(nas.test, share)
            if not result.ok:
                results.append({"letter": spec.letter, "ok": False, "message": result.message})
                continue
            message = result.message
        with session_scope() as db:
            db.add(
                NasShareRow(
                    letter=share.letter, protocol="smb", host=share.host, share=share.share, username=share.username,
                    password=crypto.encrypt(share.password) or None, options="", enabled=True,
                )  # fmt: skip
            )
        added = True
        results.append({"letter": spec.letter, "ok": True, "message": message})
    if added:
        await _remount()
    with session_scope() as db:
        shares = [_out(r) for r in db.query(NasShareRow).order_by(NasShareRow.letter).all()]
    return {"results": results, "shares": shares}
