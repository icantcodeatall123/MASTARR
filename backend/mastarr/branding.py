"""Branding (Mastarr's addition, Settings > General): your own name and logo in place of Mastarr's, in the sidebar and
on the sign-in page, with "A Mastarr System" under them once either is yours. The name is General's instance name; the
logo an uploaded image (PNG, JPEG, WebP, GIF or SVG) kept in <config>/branding.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.core.config import get_env
from mastarr.settings.sections import GeneralSettings

DEFAULT_NAME = "Mastarr"
MAX_LOGO = 2 * 1024 * 1024
TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}


class LogoError(ValueError):
    pass


def folder() -> Path:
    return get_env().config_dir / "branding"


def logo() -> Path | None:
    """The uploaded logo, if there is one."""
    return next((p for p in sorted(folder().glob("logo.*")) if p.suffix in TYPES), None)


def _kind(data: bytes) -> str | None:
    """An image's file extension, from its first bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    head = data[:1024].lstrip().lower()
    if head.startswith((b"<svg", b"<?xml")) and b"<svg" in head:
        return ".svg"
    return None


def save_logo(data: bytes) -> None:
    if not data:
        raise LogoError("Choose an image")
    if len(data) > MAX_LOGO:
        raise LogoError("Logos up to 2 MB")
    kind = _kind(data)
    if kind is None:
        raise LogoError("A logo is a PNG, JPEG, WebP, GIF or SVG image")
    delete_logo()
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / f"logo{kind}").write_bytes(data)


def delete_logo() -> None:
    for p in folder().glob("logo.*"):
        p.unlink(missing_ok=True)


def resource(db: Session) -> dict[str, Any]:
    """What the sidebar and the sign-in page show: the name, the logo's address (changing with the file), and whether
    either is yours (then "A Mastarr System" goes under them)."""
    name = settings.get(db, GeneralSettings).instance_name.strip() or DEFAULT_NAME
    path = logo()
    url = f"/api/v1/branding/logo?v={int(path.stat().st_mtime)}" if path is not None else None
    return {"name": name, "logo": url, "custom": name != DEFAULT_NAME or url is not None}
