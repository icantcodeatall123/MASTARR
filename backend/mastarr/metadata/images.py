"""TMDB image cache.

Ported from Seerr server/lib/imageproxy.ts and routes/imageproxy.ts: images are fetched from image.tmdb.org on
first use and kept under <config>/cache/images/tmdb/<sha256 of key, version and path>/ as
"<maxAge>.<expireAt>.<etag>.<ext>", served with Cache-Control: public, max-age=<maxAge>. A stale image is served
and revalidated in the background; the daily "Clean image cache" task deletes expired ones. Thumbnails are TMDB's
own renditions (w92 to w1280), each cached like any other image.
Mastarr keeps images longer than Seerr: a TMDB image path never changes what it points to, so the browser may keep it
for a year (`BROWSER_MAX_AGE`), the cache keeps a copy at least `MIN_MAX_AGE` before checking it again, and expired
copies stay on disk for `KEEP_EXPIRED` (still served, refreshed in the background) before the daily clean-up. The
library's posters are fetched ahead of time (`prefetch`, the "Cache library posters" task), so the poster grids
never wait on TMDB.
TODO(ref): Radarr's MediaCover keeps covers per library movie and resizes them locally (posters 500/250 px,
fanart 360/180 px); Mastarr uses TMDB's own renditions.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import mimetypes
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import regex

from mastarr import __version__
from mastarr.core.config import get_env
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

TMDB_IMAGE_BASE = "https://image.tmdb.org"
CACHE_VERSION = 1
DEFAULT_MAX_AGE = 86400
MIN_MAX_AGE = 30 * 86400  # seconds a cached image is used before it's checked again
KEEP_EXPIRED = 180 * 86400  # seconds an expired image stays (served while it's refreshed) before it's deleted
BROWSER_MAX_AGE = 365 * 86400  # TMDB image paths are immutable
LIBRARY_POSTER_SIZE = "w342"  # what the poster grids and cards show
TIMEOUT = 20.0
# Only TMDB image paths: /t/p/<size>/<file>. Keeps the proxy from fetching anything else.
VALID_PATH = regex.compile(r"^/t/p/(?:w\d{2,4}|h\d{2,4}|original|w\d{2,4}_and_h\d{2,4}_(?:bestv2|face|multi_faces))/[A-Za-z0-9_-]{1,64}\.(?:jpg|jpeg|png|svg|webp)$")

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class ImageError(Exception):
    pass


@dataclass
class CachedImage:
    content: bytes
    content_type: str
    max_age: int
    cache_key: str
    cache_miss: bool
    stale: bool


def cache_dir() -> Path:
    return get_env().cache_dir / "images" / "tmdb"


def cache_key(path: str) -> str:
    digest = hashlib.sha256()
    for item in ("tmdb", str(CACHE_VERSION), path):
        digest.update(item.encode())
    # See https://en.wikipedia.org/wiki/Base64#Filenames
    return base64.b64encode(digest.digest()).decode().replace("/", "-")


def _read(key: str) -> CachedImage | None:
    directory = cache_dir() / key
    try:
        files = list(directory.iterdir())
    except OSError:
        return None
    for file in files:
        parts = file.name.split(".")
        if len(parts) != 4:
            continue
        max_age_s, expire_s, _etag, extension = parts
        try:
            content = file.read_bytes()
            max_age, expire_at = int(max_age_s), int(expire_s)
        except (OSError, ValueError):
            continue
        content_type = mimetypes.types_map.get(f".{extension}", "application/octet-stream")
        return CachedImage(content, content_type, max_age, key, cache_miss=False, stale=time.time() * 1000 > expire_at)
    return None


def _write(key: str, extension: str, max_age: int, expire_at: int, etag: str, content: bytes) -> None:
    directory = cache_dir() / key
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{os.getpid()}.tmp"
    tmp.write_bytes(content)
    tmp.replace(directory / f"{max_age}.{expire_at}.{etag}.{extension}")


async def _fetch(path: str, key: str) -> CachedImage:
    client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": f"Mastarr/{__version__}"}, **client_args) as client:
            response = await client.get(TMDB_IMAGE_BASE + path)
    except httpx.HTTPError as e:
        raise ImageError(f"Couldn't fetch the image ({type(e).__name__})") from e
    if response.status_code >= 400:
        raise ImageError(f"TMDB returned HTTP {response.status_code} for the image")
    content_type = response.headers.get("content-type", "").split(";")[0].strip()
    if not content_type.startswith("image/"):
        raise ImageError("TMDB didn't return an image")
    extension = regex.sub(r"[^\w-]", "", (mimetypes.guess_extension(content_type) or "").lstrip("."))
    try:
        max_age = int((response.headers.get("cache-control") or "0").split("=")[1].split(",")[0])
    except (IndexError, ValueError):
        max_age = 0
    max_age = max(max_age or DEFAULT_MAX_AGE, MIN_MAX_AGE)
    expire_at = int(time.time() * 1000) + max_age * 1000
    etag = regex.sub(r"[^\w-]", "", response.headers.get("etag") or "")
    await asyncio.to_thread(_write, key, extension, max_age, expire_at, etag, response.content)
    return CachedImage(response.content, content_type, max_age, key, cache_miss=True, stale=False)


_revalidating: set[str] = set()
_background: set[asyncio.Task[Any]] = set()


async def get_image(path: str) -> CachedImage:
    """ImageProxy.getImage: cached copy, else fetch and cache; a stale copy is served and refreshed in the background."""
    if not VALID_PATH.match(path):
        raise ImageError("Invalid image path")
    key = cache_key(path)
    cached = await asyncio.to_thread(_read, key)
    if cached is None:
        return await _fetch(path, key)
    if cached.stale and key not in _revalidating:
        _revalidating.add(key)

        async def revalidate() -> None:
            try:
                await _fetch(path, key)
            except ImageError as e:
                log.debug("Revalidating %s failed: %s", path, e)
            finally:
                _revalidating.discard(key)

        task = asyncio.get_running_loop().create_task(revalidate())
        _background.add(task)
        task.add_done_callback(_background.discard)
    return cached


def clear_stale() -> int:
    """ImageProxy.clearCache: delete images that expired more than `KEEP_EXPIRED` ago (the "Clean image cache"
    task). The library's posters are kept fresh by `prefetch`, so they're never deleted."""
    deleted = 0
    now = time.time() * 1000 - KEEP_EXPIRED * 1000
    root = cache_dir()
    if not root.is_dir():
        return 0
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        for file in directory.iterdir():
            parts = file.name.split(".")
            if len(parts) == 4 and parts[1].isdigit() and now > int(parts[1]):
                shutil.rmtree(directory, ignore_errors=True)
                deleted += 1
                break
    log.info("Cleared %d stale image(s) from the image cache", deleted)
    return deleted


def is_cached(path: str) -> bool:
    """A fresh copy is on disk."""
    cached = _read_meta(cache_key(path))
    return cached is not None and not cached


def _read_meta(key: str) -> bool | None:
    """None: not cached; True: cached but expired; False: cached and fresh. Reads the file name only."""
    directory = cache_dir() / key
    try:
        names = [f.name for f in directory.iterdir()]
    except OSError:
        return None
    for name in names:
        parts = name.split(".")
        if len(parts) == 4 and parts[1].isdigit():
            return time.time() * 1000 > int(parts[1])
    return None


async def prefetch(paths: list[str], concurrency: int = 4) -> int:
    """Fetch the images in `paths` (TMDB paths like /t/p/w342/abc.jpg) that aren't cached or have expired, a few at a
    time. Never raises; returns how many were fetched."""
    wanted = [p for p in dict.fromkeys(paths) if VALID_PATH.match(p)]
    missing = await asyncio.to_thread(lambda: [p for p in wanted if _read_meta(cache_key(p)) is not False])
    if not missing:
        return 0
    semaphore = asyncio.Semaphore(concurrency)
    fetched = 0

    async def one(path: str) -> None:
        nonlocal fetched
        async with semaphore:
            try:
                await _fetch(path, cache_key(path))
                fetched += 1
            except ImageError as e:
                log.debug("Couldn't cache %s: %s", path, e)

    await asyncio.gather(*(one(p) for p in missing))
    log.info("Cached %d of %d library image(s)", fetched, len(missing))
    return fetched


def stats() -> dict[str, int]:
    root = cache_dir()
    size = count = 0
    if root.is_dir():
        for directory in root.iterdir():
            if directory.is_dir():
                count += 1
                size += sum(f.stat().st_size for f in directory.iterdir() if f.is_file())
    return {"images": count, "size": size}
