"""The update check (Mastarr's addition): tells the admins when a newer Mastarr is out.

Mastarr is a Docker image built from its repository, so a newer Mastarr is a newer release of that repository.
Settings > Updates names it (owner/name on GitHub); the `check_for_updates` job reads its releases (GitHub's API, no
account needed), compares the newest one's version with this one's and, once per version, alerts the admins with a
link to the release notes. Updating stays in the person's hands (`git pull`, `docker compose up -d --build`): an app
that replaces its own image needs Docker's socket, which Mastarr doesn't ask for.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import httpx
import regex

from mastarr import __version__, notifications, settings
from mastarr.core import tls
from mastarr.db import session_scope, utcnow
from mastarr.settings.sections import UpdateSettings

log = logging.getLogger(__name__)

TASK = "check_for_updates"
LINK = "/system/updates"
API = "https://api.github.com"
# 1, 1.2, 1.2.3, 1.2.3.4567 (a build number, as Radarr tags), then -beta.1 or rc1 for a pre-release, +meta ignored
_VERSION = regex.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:[-.]?([A-Za-z][0-9A-Za-z.-]*|[0-9A-Za-z.-]*[A-Za-z][0-9A-Za-z.-]*))?(?:\+.*)?$")
_REPOSITORY = regex.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

# Tests replace this with httpx.MockTransport.
transport: httpx.AsyncBaseTransport | None = None


class UpdateError(Exception):
    pass


def parse_version(text: str) -> tuple[int, int, int, int, int, str] | None:
    """(major, minor, patch, build, 1 for a release / 0 for a pre-release, the pre-release label); None for no
    version."""
    match = _VERSION.match(text.strip())
    if match is None:
        return None
    numbers = [int(match.group(i) or 0) for i in range(1, 5)]
    pre = match.group(5) or ""
    return numbers[0], numbers[1], numbers[2], numbers[3], 0 if pre else 1, pre


def newer(candidate: str, current: str = __version__) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


def repository(value: str) -> str:
    """owner/name from what a person typed (also a github.com URL)."""
    text = value.strip().removesuffix(".git").rstrip("/")
    text = regex.sub(r"^(?:https?://)?(?:www\.)?github\.com/", "", text, flags=regex.IGNORECASE)
    if text and not _REPOSITORY.match(text):
        raise UpdateError("Give the repository as owner/name, e.g. someone/mastarr")
    return text


async def latest(repo: str, prereleases: bool) -> dict[str, Any] | None:
    """The newest release of `repo` (by version), or None when it has none."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"Mastarr/{__version__}", "X-GitHub-Api-Version": "2022-11-28"}
    async with httpx.AsyncClient(transport=transport, verify=tls.ssl_context(), timeout=20, headers=headers) as client:
        try:
            response = await client.get(f"{API}/repos/{repo}/releases", params={"per_page": 20})
        except httpx.HTTPError as e:
            raise UpdateError(f"GitHub couldn't be reached: {e}") from e
    if response.status_code == 404:
        raise UpdateError(f"GitHub has no repository {repo} (or it's private)")
    if response.status_code in (403, 429):
        raise UpdateError("GitHub is limiting requests from this address; Mastarr will try again later")
    if response.status_code != 200:
        raise UpdateError(f"GitHub answered {response.status_code}")
    best: tuple[tuple[int, int, int, int, int, str], dict[str, Any]] | None = None
    for release in response.json():
        if release.get("draft") or (release.get("prerelease") and not prereleases):
            continue
        version = parse_version(str(release.get("tag_name") or release.get("name") or ""))
        if version is None or (version[4] == 0 and not prereleases):
            continue
        if best is None or version > best[0]:
            best = (version, release)
    if best is None:
        return None
    release = best[1]
    return {
        "version": str(release.get("tag_name")).lstrip("vV"),
        "name": release.get("name") or release.get("tag_name"),
        "url": release.get("html_url"),
        "notes": (release.get("body") or "")[:4000],
        "published_at": release.get("published_at"),
    }


def status(cfg: UpdateSettings | None = None) -> dict[str, Any]:
    if cfg is None:
        with session_scope() as db:
            cfg = settings.get(db, UpdateSettings)
    available = bool(cfg.latest_version) and newer(cfg.latest_version)
    return {
        "current": __version__,
        "repository": cfg.repository,
        "prereleases": cfg.prereleases,
        "latest": cfg.latest_version or None,
        "latest_name": cfg.latest_name or None,
        "latest_url": cfg.latest_url or None,
        "latest_notes": cfg.latest_notes or None,
        "published_at": cfg.latest_published_at,
        "checked_at": cfg.checked_at,
        "error": cfg.error or None,
        "update_available": available,
    }


async def check() -> dict[str, Any]:
    """Look for a newer Mastarr now; alert the admins once per new version."""
    from mastarr.indexers.base import db_call

    cfg: UpdateSettings = await db_call(lambda db: settings.get(db, UpdateSettings))
    if not cfg.repository:
        return status(cfg)
    found: dict[str, Any] | None = None
    error = ""
    try:
        found = await latest(cfg.repository, cfg.prereleases)
    except UpdateError as e:
        error = str(e)
        log.warning("Update check: %s", error)
    alert = False

    def save(db: Any) -> UpdateSettings:
        nonlocal alert
        value = settings.get(db, UpdateSettings)
        value.checked_at = utcnow()
        value.error = error
        if not error:
            value.latest_version = found["version"] if found else ""
            value.latest_name = (found["name"] or "") if found else ""
            value.latest_url = (found["url"] or "") if found else ""
            value.latest_notes = (found["notes"] or "") if found else ""
            value.latest_published_at = datetime.fromisoformat(found["published_at"]) if found and found.get("published_at") else None
            if found and newer(found["version"]) and value.notified_version != found["version"]:
                value.notified_version = found["version"]
                alert = True
        settings.save(db, value)
        return value

    saved = await db_call(save)
    if alert and found is not None:
        await notifications.alert(
            "updates",
            f"Mastarr {found['version']} is out",
            f"You have {__version__}. To update, in Mastarr's folder: git pull, then docker compose up -d --build. Your library and settings stay as they are.",
            level="info",
            link=LINK,
        )
    return status(saved)


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    async def task() -> None:
        await check()

    scheduler.register(TASK, "Check for a newer Mastarr", schedules.interval("update_check"), task, persist=False, live=False)
