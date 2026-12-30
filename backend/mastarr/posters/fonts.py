"""The fonts posters can use: the ones that come with Mastarr (Bebas Neue, Montserrat, League Spartan, Lato, Open Sans, Roboto,
DejaVu: all open licences; the Dockerfile installs them, the Windows app brings them) and any .ttf/.otf added in Library > Posters (kept in
<config>/posters/fonts). Named by their family and style ("Montserrat Bold"); "Regular" is left off."""

from __future__ import annotations

import logging
import os
import threading
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from mastarr import desktop
from mastarr.core.config import get_env

log = logging.getLogger(__name__)

SYSTEM_DIRS = ["/usr/share/fonts", "/usr/local/share/fonts"]
EXTENSIONS = (".ttf", ".otf")
DEFAULT = "Bebas Neue"
_lock = threading.Lock()


def _folders() -> list[str]:
    bundled = desktop.bundle_dir()
    return [*SYSTEM_DIRS, *([str(bundled / "fonts")] if bundled else []), str(user_dir())]


def user_dir() -> Path:
    return get_env().config_dir / "posters" / "fonts"


def _name(path: str) -> str | None:
    try:
        family, style = ImageFont.truetype(path, 12).getname()
    except OSError:
        return None
    if not family:
        return None
    return family if not style or style.lower() in ("regular", "book", "normal") else f"{family} {style}"


@lru_cache(maxsize=1)
def _scan() -> dict[str, str]:
    found: dict[str, str] = {}
    for folder in _folders():
        if not os.path.isdir(folder):
            continue
        for root, _dirs, files in os.walk(folder):
            for file in sorted(files):
                if file.lower().endswith(EXTENSIONS):
                    path = os.path.join(root, file)
                    name = _name(path)
                    if name and name not in found:
                        found[name] = path
    return found


def available() -> list[str]:
    return sorted(_scan())


def forget() -> None:
    """After a font is added or removed."""
    _scan.cache_clear()
    _font.cache_clear()


@lru_cache(maxsize=256)
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = _scan().get(name) or _scan().get(DEFAULT)
    if path:
        try:
            return ImageFont.truetype(path, size)
        except OSError as e:
            log.warning("Couldn't load font %s: %s", name, e)
    return ImageFont.load_default(size)  # type: ignore[return-value]


def load(name: str, size: int) -> ImageFont.FreeTypeFont:
    with _lock:
        return _font(name, max(1, int(size)))


def add(file_name: str, data: bytes) -> str:
    """Keep an uploaded font; returns its name. Raises ValueError for something that isn't a font."""
    base = os.path.basename(file_name).strip()
    if not base.lower().endswith(EXTENSIONS):
        raise ValueError("Fonts are .ttf or .otf files")
    folder = user_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / base
    target.write_bytes(data)
    name = _name(str(target))
    if name is None:
        target.unlink(missing_ok=True)
        raise ValueError("That file isn't a font Mastarr can read")
    forget()
    return name
