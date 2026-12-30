"""Settings > NAS (Mastarr's addition): network shares Mastarr mounts inside its own container, so a NAS works like a
local drive. No Docker volume to set up, hardlinks between downloads and the library on the same share, and the share
shown everywhere as its drive letter (M:\\, mastarr.pathview).

Mounting needs root: the image's /usr/local/bin/mastarr-mount, the one command Mastarr may run with sudo, mounts SMB
(cifs) or NFS shares under /nas, and the container needs the SYS_ADMIN and DAC_READ_SEARCH capabilities
(docker-compose.yml). An SMB login goes to mount.cifs in a credentials file that's deleted as soon as it's mounted.
"""

from __future__ import annotations

import contextlib
import logging
import os
import secrets
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr import health, notifications, pathview
from mastarr.core import crypto
from mastarr.db import session_scope, utcnow
from mastarr.health import HealthResult, HealthType
from mastarr.models import NasShareRow

log = logging.getLogger(__name__)

MOUNT_ROOT = "/nas"
HELPER = "/usr/local/bin/mastarr-mount"
CREDENTIALS_DIR = "/run/mastarr"
MOUNT_TIMEOUT = 45  # seconds: a NAS waking its disks can take a while
CHECK_TASK = "check_nas"
LINK = "/settings/media-management#nas"


@dataclass
class NasShare:
    id: int
    letter: str
    protocol: str  # smb | nfs
    host: str
    share: str
    username: str = ""
    password: str = ""
    options: str = ""
    enabled: bool = True

    @property
    def mount_point(self) -> str:
        return f"{MOUNT_ROOT}/{self.letter}"

    @property
    def shown_as(self) -> str:
        return f"{self.letter}:\\"

    @property
    def source(self) -> str:
        if self.protocol == "nfs":
            return f"{self.host}:{'/' + self.share.strip('/')}"
        return f"//{self.host}/{self.share.strip('/')}"


@dataclass
class ShareStatus:
    mounted: bool = False
    error: str | None = None
    checked_at: datetime | None = None
    alerted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"mounted": self.mounted, "error": self.error, "checked_at": self.checked_at.isoformat() if self.checked_at else None}


@dataclass
class TestResult:
    ok: bool
    message: str
    can_write: bool = False
    hardlinks: bool = False
    folders: list[str] = field(default_factory=list)
    free: int | None = None
    total: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "can_write": self.can_write, "hardlinks": self.hardlinks, "folders": self.folders, "free": self.free, "total": self.total}


_status: dict[str, ShareStatus] = {}

# Tests replace these to run without sudo or a real mount.
run_helper = None
is_mounted = os.path.ismount


def available() -> bool:
    """Whether this Mastarr can mount shares itself: the Docker image, started with the capabilities it needs."""
    return os.path.exists(HELPER) and shutil.which("sudo") is not None


def status(letter: str) -> ShareStatus:
    return _status.setdefault(letter, ShareStatus())


def to_share(row: NasShareRow) -> NasShare:
    return NasShare(row.id, row.letter, row.protocol, row.host, row.share, row.username or "", crypto.decrypt(row.password) or "", row.options or "", row.enabled)


def load(db: Session) -> list[NasShare]:
    return [to_share(r) for r in db.query(NasShareRow).order_by(NasShareRow.letter).all()]


def refresh_paths(shares: list[NasShare]) -> None:
    """Every share shows as its drive letter, mounted or not (a library on a NAS that's away still reads M:\\)."""
    pathview.set_shares([(s.mount_point, s.shown_as) for s in shares])


# -- mounting --------------------------------------------------------------------------------------------------------


def _helper(*args: str) -> tuple[bool, str]:
    if run_helper is not None:
        return run_helper(*args)
    try:
        done = subprocess.run(["sudo", "-n", HELPER, *args], capture_output=True, text=True, timeout=MOUNT_TIMEOUT, check=False)
    except subprocess.TimeoutExpired:
        return False, f"No answer from the NAS within {MOUNT_TIMEOUT} seconds"
    except OSError as e:
        return False, str(e)
    output = (done.stderr or done.stdout or "").strip()
    return done.returncode == 0, _explain(output)


def _explain(output: str) -> str:
    """mount.cifs and mount.nfs speak in error numbers; say what they mean for a NAS."""
    lowered = output.lower()
    if "error(13)" in lowered or "permission denied" in lowered:
        return "The NAS refused the login (check the username and password, or the share's permissions)"
    if "error(2)" in lowered or "no such file" in lowered:
        return "The NAS has no share by that name"
    if "error(112)" in lowered or "host is down" in lowered or "error(113)" in lowered or "no route" in lowered:
        return "The NAS can't be reached at that address"
    if "error(95)" in lowered:
        return "The NAS doesn't speak that SMB version: set vers=2.1 or vers=1.0 in Options"
    if "access denied by server" in lowered:
        return "The NAS doesn't allow this computer: add it to the share's NFS permissions"
    if "operation not permitted" in lowered:
        return "Docker didn't give Mastarr the right to mount shares: start it with docker-compose.yml's cap_add"
    return output.splitlines()[-1] if output else "Mounting failed"


def _options(share: NasShare) -> tuple[str, str | None]:
    """The mount options, and the credentials file to delete afterwards."""
    extra = [o.strip() for o in share.options.split(",") if o.strip()]
    if share.protocol == "nfs":
        options = ([] if any(o.startswith(("vers=", "nfsvers=")) for o in extra) else ["vers=4.1"]) + extra
        return ",".join(options), None
    uid, gid = os.getuid() if hasattr(os, "getuid") else 0, os.getgid() if hasattr(os, "getgid") else 0
    options = [] if any(o.startswith("vers=") for o in extra) else ["vers=3.0"]
    options += [f"uid={uid}", f"gid={gid}", "forceuid", "forcegid", "file_mode=0775", "dir_mode=0775", "iocharset=utf8"]
    credentials = None
    if share.username:
        os.makedirs(CREDENTIALS_DIR, mode=0o700, exist_ok=True)
        credentials = os.path.join(CREDENTIALS_DIR, f"nas-{secrets.token_hex(8)}")
        domain, _, user = share.username.rpartition("\\")  # DOMAIN\user
        lines = [f"username={user}", f"password={share.password}"] + ([f"domain={domain}"] if domain else [])
        fd = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        options.append(f"credentials={credentials}")
    else:
        options.append("guest")
    return ",".join(options + extra), credentials


def mount(share: NasShare, target: str | None = None) -> str | None:
    """Mount the share (at its /nas/<letter> unless `target`). Returns why it failed, or None."""
    target = target or share.mount_point
    if is_mounted(target):
        return None
    options, credentials = _options(share)
    try:
        ok, output = _helper("mount", "nfs" if share.protocol == "nfs" else "cifs", share.source, target, options)
    finally:
        if credentials:
            with contextlib.suppress(OSError):
                os.remove(credentials)
    return None if ok else output


def unmount(target: str) -> None:
    if is_mounted(target) or target.startswith(f"{MOUNT_ROOT}/.test-"):
        ok, output = _helper("umount", target)
        if not ok:
            log.warning("Couldn't unmount %s: %s", target, output)


def _space(path: str) -> tuple[int | None, int | None]:
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None, None
    return usage.free, usage.total


def test(share: NasShare) -> TestResult:
    """Mount the share somewhere of its own, list it, write a file, hardlink it, then clean up."""
    if not available():
        return TestResult(False, "Mastarr can only mount shares in its Docker image")
    target = f"{MOUNT_ROOT}/.test-{secrets.token_hex(4)}"
    error = mount(share, target)
    if error is not None:
        unmount(target)
        return TestResult(False, error)
    try:
        folders = sorted(e.name for e in os.scandir(target) if e.is_dir() and not e.name.startswith((".", "@", "#")))[:12]
        free, total = _space(target)
        probe = os.path.join(target, f".mastarr-test-{secrets.token_hex(4)}")
        can_write = hardlinks = False
        try:
            with open(probe, "w", encoding="utf-8") as f:
                f.write("Mastarr checks it can write here and hardlink. This file is deleted straight away.\n")
            can_write = True
            try:
                os.link(probe, probe + ".link")
                hardlinks = os.stat(probe).st_nlink >= 2
            except OSError:
                hardlinks = False
        except OSError:
            can_write = False
        finally:
            for path in (probe + ".link", probe):
                with contextlib.suppress(OSError):
                    os.remove(path)
        if not can_write:
            message = "Connected, but Mastarr can't write there: give the account read and write access to the share"
        elif not hardlinks:
            message = "Connected and writable, but the NAS won't make hardlinks here: imports will copy instead"
        else:
            message = "Connected: Mastarr can read, write and hardlink"
        return TestResult(can_write, message, can_write, hardlinks, folders, free, total)
    finally:
        unmount(target)


def mount_all() -> None:
    """At start and from the check: mount enabled shares that aren't, unmount disabled ones."""
    with session_scope() as db:
        shares = load(db)
    refresh_paths(shares)
    if not available():
        return
    for share in shares:
        st = status(share.letter)
        st.checked_at = utcnow()
        if not share.enabled:
            unmount(share.mount_point)
            st.mounted, st.error = False, None
            continue
        st.error = mount(share)
        st.mounted = st.error is None and is_mounted(share.mount_point)
        if st.error:
            log.warning("NAS share %s (%s) isn't connected: %s", share.shown_as, share.source, st.error)


async def check() -> None:
    """The "check_nas" task: reconnect a share that dropped, and tell the admins when one stays away or comes back."""
    import asyncio

    before = {letter: s.mounted for letter, s in _status.items()}
    await asyncio.to_thread(mount_all)
    for letter, st in list(_status.items()):
        if not st.mounted and st.error and not st.alerted:
            st.alerted = True
            await notifications.alert("nas", f"{letter}:\\ isn't connected", f"Mastarr couldn't reach the NAS share: {st.error}", level="critical", link=LINK)
        elif st.mounted and st.alerted:
            st.alerted = False
            await notifications.alert("nas", f"{letter}:\\ is connected again", "The NAS share is back.", level="success", link=LINK)
        elif st.mounted and before.get(letter) is False:
            log.info("NAS share %s:\\ reconnected", letter)
    from mastarr import offline

    await offline.sweep()


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    scheduler.register(CHECK_TASK, "Check the NAS shares and root folders", schedules.interval("nas_check"), check, persist=False, live=False)


# -- Windows' mapped drives -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class MappedDrive:
    letter: str
    host: str
    share: str


# A drive letter, then \\host\share (or //host/share) up to two spaces, a tab or the end of the line: `net use`,
# PowerShell's Get-SmbMapping / Get-PSDrive, or "M: \\nas\media" typed by hand. A share name may hold single spaces.
_MAPPED = regex.compile(r"(?<![A-Za-z])([A-Za-z]):\\?[ \t=]*(?:\\\\|//)([^\\/\s]+)[\\/](\S(?:.*?\S)?)(?=\s{2,}|\t|\s*$)")


def parse_mapped(text: str) -> list[MappedDrive]:
    """The network drives in what `net use` (or Get-SmbMapping) printed on the Windows PC, one per letter."""
    found: dict[str, MappedDrive] = {}
    for line in text.splitlines():
        match = _MAPPED.search(line)
        if match is None:
            continue
        letter = match.group(1).upper()
        share = match.group(3).strip().replace("\\", "/").strip("/")
        if share:
            found.setdefault(letter, MappedDrive(letter, match.group(2), share))
    return [found[k] for k in sorted(found)]


def forget(letter: str) -> None:
    _status.pop(letter, None)


@health.register
def nas_check(db: Session) -> list[HealthResult]:
    results = []
    for row in db.query(NasShareRow).filter_by(enabled=True).all():
        st = _status.get(row.letter)
        if st is not None and st.error:
            results.append(HealthResult("NasCheck", HealthType.ERROR, f"NAS share {row.letter}:\\ isn't connected: {st.error}", LINK))
    return results
