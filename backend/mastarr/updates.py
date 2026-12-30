"""The update check (Mastarr's addition): tells the admins when a newer Mastarr is out.

A newer Mastarr is a newer release of its repository. The `check_for_updates` job reads the releases (GitHub's API, no
account needed), compares the newest one's version with this one's and, once per version, alerts the admins.

In Docker, System > Updates names the repository (owner/name) and updating stays in the person's hands (`git pull`,
`docker compose up -d --build`): an app that replaces its own image needs Docker's socket, which Mastarr doesn't ask
for.

The Windows app gets a release for every push to the repository's main branch. It only ever takes them from the
repository it was built from (mastarr.desktop.build), downloads the installer into <config>/updates, checks its SHA-256
against the one GitHub publishes, and then says "Mastarr X is ready: restart to update". Restarting runs the installer
quietly and opens Mastarr again; one left waiting is installed the next time the app starts.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import regex

from mastarr import __version__, desktop, notifications, settings
from mastarr.core import tls
from mastarr.core.config import get_env
from mastarr.db import session_scope, utcnow
from mastarr.realtime import broker
from mastarr.settings.sections import UpdateSettings

log = logging.getLogger(__name__)

TASK = "check_for_updates"
LINK = "/system/updates"
API = "https://api.github.com"
# 1, 1.2, 1.2.3, 1.2.3.4567 (a build number, as Radarr tags), then -beta.1 or rc1 for a pre-release, +meta ignored
_VERSION = regex.compile(r"^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?(?:[-.]?([A-Za-z][0-9A-Za-z.-]*|[0-9A-Za-z.-]*[A-Za-z][0-9A-Za-z.-]*))?(?:\+.*)?$")
_INSTALLER = regex.compile(r"^Mastarr-Setup-[0-9A-Za-z.\-]+\.exe$")
_SHA256 = regex.compile(r"^(?:sha256:)?([0-9a-f]{64})\b", regex.IGNORECASE)
MAX_INSTALLER = 1024**3  # bytes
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
        "installer": _installer(release),
    }


def _installer(release: dict[str, Any]) -> dict[str, str] | None:
    """The release's Windows installer: its name, address and published SHA-256."""
    for asset in release.get("assets") or []:
        name, digest = str(asset.get("name") or ""), _SHA256.match(str(asset.get("digest") or ""))
        url = str(asset.get("browser_download_url") or "")
        if _INSTALLER.match(name) and digest and url.startswith("https://"):
            return {"name": name, "url": url, "sha256": digest.group(1).lower()}
    return None


# -- the Windows app: installers downloaded ahead -----------------------------------------------------------------


def updates_dir() -> Path:
    return get_env().config_dir / "updates"


def _sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _hash_file(installer: Path) -> Path:
    return installer.with_name(installer.name + ".sha256")


def pending(version: str | None = None) -> tuple[str, Path] | None:
    """The newest downloaded and checked installer that is newer than this Mastarr (or the one for `version`)."""
    found: list[tuple[tuple[int, int, int, int, int, str], str, Path]] = []
    folder = updates_dir()
    if not folder.is_dir():
        return None
    for path in folder.glob("Mastarr-Setup-*.exe"):
        label = path.stem.removeprefix("Mastarr-Setup-")
        parsed = parse_version(label)
        if parsed is not None and newer(label) and version in (None, label) and _hash_file(path).is_file():
            found.append((parsed, label, path))
    if not found:
        return None
    _, label, path = max(found)
    return label, path


async def download(version: str, installer: dict[str, str]) -> Path:
    """Download a release's installer and keep it only when its SHA-256 is the published one."""
    folder = updates_dir()
    folder.mkdir(parents=True, exist_ok=True)
    target, partial = folder / f"Mastarr-Setup-{version}.exe", folder / "download.part"
    digest, size = hashlib.sha256(), 0
    headers = {"Accept": "application/octet-stream", "User-Agent": f"Mastarr/{__version__}"}
    try:
        async with (
            httpx.AsyncClient(transport=transport, verify=tls.ssl_context(), timeout=60, headers=headers, follow_redirects=True) as client,
            client.stream("GET", installer["url"]) as response,
        ):
            if response.status_code != 200:
                raise UpdateError(f"GitHub answered {response.status_code} for the download")
            with open(partial, "wb") as f:
                async for chunk in response.aiter_bytes(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_INSTALLER:
                        raise UpdateError("The download is far too big to be Mastarr's installer")
                    digest.update(chunk)
                    await asyncio.to_thread(f.write, chunk)
        if digest.hexdigest() != installer["sha256"]:
            raise UpdateError("The download doesn't match the checksum GitHub published for it, so it was thrown away")
        partial.replace(target)
        _hash_file(target).write_text(installer["sha256"], encoding="ascii")
    except httpx.HTTPError as e:
        raise UpdateError(f"The update couldn't be downloaded: {e}") from e
    except OSError as e:
        raise UpdateError(f"The update couldn't be saved: {e}") from e
    finally:
        partial.unlink(missing_ok=True)
    clean_up(keep=target)
    log.info("Mastarr %s is downloaded and ready to install", version)
    return target


def clean_up(keep: Path | None = None) -> None:
    """Delete installers that are no longer of use: this version's, older ones, and all but `keep` when given."""
    folder = updates_dir()
    if not folder.is_dir():
        return
    for path in folder.glob("Mastarr-Setup-*.exe"):
        if path != keep and (keep is not None or not newer(path.stem.removeprefix("Mastarr-Setup-"))):
            for stale in (path, _hash_file(path), path.with_name(path.name + ".tried")):
                try:
                    stale.unlink(missing_ok=True)
                except OSError:  # the installer that just ran can still be closing
                    log.debug("Couldn't delete %s yet", stale)


def _verified(path: Path) -> bool:
    try:
        return _sha256(path) == _hash_file(path).read_text(encoding="ascii").strip()
    except OSError:
        return False


def install() -> str:
    """Restart into the downloaded update; returns its version. The app runs the installer once this server stopped."""
    if not desktop.enabled():
        raise UpdateError("Only the Windows app updates itself")
    waiting = pending()
    if waiting is None:
        raise UpdateError("No update is downloaded")
    version, path = waiting
    if not _verified(path):
        path.unlink(missing_ok=True)
        _hash_file(path).unlink(missing_ok=True)
        raise UpdateError("The downloaded update was damaged; Mastarr will download it again at the next check")
    log.info("Installing Mastarr %s", version)
    desktop.send("install", path=str(path), version=version)
    return version


def install_at_start() -> bool:
    """Before the server starts: an update still waiting is installed first. Each is tried once this way, so an
    installer that fails can't keep Mastarr from starting."""
    try:
        waiting = pending()
        if waiting is None:
            return False
        tried = waiting[1].with_name(waiting[1].name + ".tried")
        if tried.exists():
            return False
        tried.touch()
        install()
        return True
    except (UpdateError, OSError):
        return False


def source(cfg: UpdateSettings) -> str:
    """The repository updates come from. The Windows app installs what it downloads, so it takes updates only from the
    repository it was built from, whatever the setting says."""
    return desktop.build().get("repository", "") if desktop.enabled() else cfg.repository


def status(cfg: UpdateSettings | None = None) -> dict[str, Any]:
    if cfg is None:
        with session_scope() as db:
            cfg = settings.get(db, UpdateSettings)
    available = bool(cfg.latest_version) and newer(cfg.latest_version)
    waiting = pending() if desktop.enabled() else None
    return {
        "current": __version__,
        "desktop": desktop.enabled(),
        "ready": waiting[0] if waiting else None,
        "repository": source(cfg),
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
    repo = source(cfg)
    if not repo:
        return status(cfg)
    found: dict[str, Any] | None = None
    error = ""
    try:
        found = await latest(repo, cfg.prereleases)
        if desktop.enabled() and found and newer(found["version"]) and pending(found["version"]) is None:
            if found["installer"] is None:
                raise UpdateError(f"Mastarr {found['version']} has no Windows installer yet")
            await download(found["version"], found["installer"])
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
    if alert and found is not None and desktop.enabled():
        desktop.send("update", version=found["version"])
        await notifications.alert(
            "updates",
            f"Mastarr {found['version']} is ready",
            "Restart Mastarr to update. Your library and settings stay as they are.",
            level="info",
            link=LINK,
        )
    elif alert and found is not None:
        await notifications.alert(
            "updates",
            f"Mastarr {found['version']} is out",
            f"You have {__version__}. To update, in Mastarr's folder: git pull, then docker compose up -d --build. Your library and settings stay as they are.",
            level="info",
            link=LINK,
        )
    result = status(saved)
    broker.publish("updates.changed", result)
    return result


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    async def task() -> None:
        await check()

    clean_up()
    # the Windows app looks as it opens too: a PC that is on for an hour a day still gets its updates
    scheduler.register(TASK, "Check for a newer Mastarr", schedules.interval("update_check"), task, persist=False, live=False, run_on_start=desktop.enabled())
