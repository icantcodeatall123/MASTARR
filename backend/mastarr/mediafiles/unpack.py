"""Unpacking downloads that come as archives (Mastarr's addition: Radarr and Sonarr leave it to the download client or
Unpackerr, and without one a RAR release can't be imported).

A completed download whose archives hold a video (a RAR set: name.rar with name.r00, .r01 ... or name.part01.rar ...;
or a ZIP or 7-Zip archive) is unpacked into a folder of its own inside the download, `UNPACK_FOLDER`, on the same
drive, so the import hardlinks the video from there while the archives go on seeding. Unpacking runs in the
background, one download at a time; the download waits in the queue as "Unpacking" and is imported on the next pass
once it's done (a marker file says so, which also tells a half-finished folder from a finished one after a restart).
After the import the unpacked folder is deleted.

RAR and 7-Zip go through an unpacker on the system: `unar` (The Unarchiver: RAR 1.5 to 5, volumes, 7-Zip; in the
Docker image), else `unrar`, `7z` (the Windows app brings its own) or `bsdtar`. ZIP needs none. Tests replace `run` (the unpacker call) and `which`.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from mastarr import desktop, live
from mastarr.core import disk
from mastarr.core.paths import path_key
from mastarr.mediafiles import archives
from mastarr.mediafiles.models import ARCHIVE_EXTENSIONS, is_video_file

log = logging.getLogger(__name__)

UNPACK_FOLDER = "_unpacked"
MARKER = ".mastarr-unpacked"
TIMEOUT = 6 * 3600  # seconds one archive may take (a 4K remux over a slow share is tens of minutes)
SPACE_MARGIN = 1.05  # RAR releases are stored, not compressed: what comes out is about what went in
RETRY_AFTER = 600.0  # seconds before an unpack that failed for want of space or an unpacker is tried again


class UnpackError(Exception):
    pass


class BrokenArchive(UnpackError):
    """The archive itself is bad (damaged, a volume missing, a password): another release is the fix."""


@dataclass
class Waiting:
    """Why a download isn't ready to import yet: still unpacking, or unpacking failed (`broken`: the release's fault)."""

    message: str
    failed: bool = False
    broken: bool = False


@dataclass
class _Job:
    folder: str
    archives: list[str]
    size: int
    started: float = field(default_factory=time.monotonic)
    error: str | None = None
    broken: bool = False
    done: bool = False
    failed_at: float = 0.0


_jobs: dict[str, _Job] = {}
_lock = threading.Lock()
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="unpack")
on_done: Callable[[], None] | None = None  # set at startup: wakes the queue monitor so the import isn't left waiting

# Tests swap these.
which: Callable[[str], str | None] = shutil.which


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=TIMEOUT, check=False)


def destination(folder: str) -> str:
    return os.path.join(folder, UNPACK_FOLDER)


def _volumes(first: str) -> list[str]:
    """Every file of the archive `first` starts: its RAR volumes (.r00..., or .partN.rar), else just itself."""
    folder, name = os.path.split(first)
    lower = name.lower()
    if not lower.endswith(".rar"):
        return [first]
    stem = name[:-4]
    if ".part" in stem.lower():
        base = stem[: stem.lower().rfind(".part")]
        return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.lower().startswith(base.lower() + ".part") and f.lower().endswith(".rar"))
    return [first] + sorted(os.path.join(folder, f) for f in os.listdir(folder) if f[: len(stem)].lower() == stem.lower() and archives_part(f[len(stem) :]))


def archives_part(suffix: str) -> bool:
    """.r00-.r999 and .s00-.s99, the old RAR volume names after the first .rar."""
    s = suffix.lower()
    return len(s) in (4, 5) and s[:2] in (".r", ".s") and s[2:].isdigit()


def find(folder: str) -> list[str]:
    """The download's archives that hold a video, by their first volume (the unpacked folder itself left out)."""
    if not disk.folder_exists(folder):
        return []
    skip = path_key(destination(folder))
    found = []
    for file in disk.get_files(folder, True):
        if path_key(file).startswith(skip):
            continue
        name = file.lower()
        if not (name.endswith(".rar") or os.path.splitext(name)[1] in ARCHIVE_EXTENSIONS) or not archives.is_first_volume(file):
            continue
        report = archives.inspect(file)
        if report is not None and any(is_video_file(n) for n in report.names):
            found.append(file)
    return sorted(found)


def state(folder: str) -> Waiting | None:
    """None when the download can be imported as it is (no archives with a video in them, or they're unpacked);
    otherwise what it's waiting for. Starts unpacking the first time it's asked about a download that needs it."""
    key = path_key(folder)
    with _lock:
        job = _jobs.get(key)
        if job is not None and job.error and not job.broken and time.monotonic() - job.failed_at > RETRY_AFTER:
            del _jobs[key]
            job = None
    if job is None:
        if os.path.isfile(os.path.join(destination(folder), MARKER)):
            return None
        found = find(folder)
        if not found:
            return None
        job = _start(folder, found)
    if job.done:
        return None
    if job.error:
        return Waiting(job.error, failed=True, broken=job.broken)
    parts = len(job.archives)
    return Waiting(f"Unpacking {parts} archive{'' if parts == 1 else 's'} ({_size(job.size)}) before importing")


def retry(folder: str) -> None:
    """Forget a failed unpack so the next pass tries again (after the user fixed the space, say)."""
    with _lock:
        _jobs.pop(path_key(folder), None)


def cleanup(folder: str) -> None:
    """After the import: the unpacked copy goes (the library has its own, hardlinked or copied)."""
    with _lock:
        job = _jobs.pop(path_key(folder), None)
    if job is not None and not job.done and not job.error:
        return  # still unpacking: never pull the folder out from under it
    target = destination(folder)
    if os.path.isdir(target):
        try:
            shutil.rmtree(target)
        except OSError as e:
            log.warning("Couldn't delete the unpacked copy in %s: %s", folder, e)


def _start(folder: str, found: list[str]) -> _Job:
    size = 0
    for first in found:
        for part in _volumes(first):
            size += disk.file_size_if_exists(part) or 0
    job = _Job(folder, found, size)
    with _lock:
        existing = _jobs.get(path_key(folder))
        if existing is not None:
            return existing
        _jobs[path_key(folder)] = job
    _executor.submit(_unpack, job)
    return job


def _unpack(job: _Job) -> None:
    name = os.path.basename(job.folder.rstrip("\\/")) or job.folder
    with live.doing(f"Unpacking {name}") as activity:
        live.step(f"{len(job.archives)} archive{'s' if len(job.archives) != 1 else ''}, {_size(job.size)}")
        _unpack_job(job)
        activity.failed = job.error is not None
        live.step(job.error or "Unpacked")


def _unpack_job(job: _Job) -> None:
    target = destination(job.folder)
    try:
        free = disk.get_available_space(job.folder)
        if free is not None and free < job.size * SPACE_MARGIN:
            raise UnpackError(f"Not enough free space to unpack: {_size(job.size)} needed, {_size(free)} free")
        if os.path.isdir(target):
            shutil.rmtree(target)  # half done before a restart: start over
        os.makedirs(target, exist_ok=True)
        log.info("Unpacking %d archive(s) in %s", len(job.archives), job.folder)
        for first in job.archives:
            extract(first, target)
            for volume in _volumes(first):  # read once: don't leave gigabytes of archive in the page cache
                disk.drop_cache(volume)
        if not any(is_video_file(f) for f in disk.get_files(target, True)):
            raise BrokenArchive("The archives had no video in them after all")
        with open(os.path.join(target, MARKER), "w", encoding="utf-8") as f:
            f.write(",".join(os.path.basename(a) for a in job.archives))
        job.done = True
        log.info("Unpacked %s in %.0f s", job.folder, time.monotonic() - job.started)
    except Exception as e:  # noqa: BLE001 - the download waits with the reason; nothing else is affected
        job.error = f"Couldn't unpack: {e}"
        job.broken = isinstance(e, BrokenArchive)
        job.failed_at = time.monotonic()
        log.warning("Unpacking %s failed: %s", job.folder, e)
        shutil.rmtree(target, ignore_errors=True)
    if on_done is not None:
        try:
            on_done()
        except Exception:  # noqa: BLE001
            log.debug("Couldn't wake the queue monitor", exc_info=True)


def extract(archive: str, target: str) -> None:
    """Unpack one archive (from its first volume) into `target`. ZIP through the standard library (it drops absolute
    paths and ".." from names); anything else through the first unpacker installed."""
    if zipfile.is_zipfile(archive) and not archive.lower().endswith(".rar"):
        try:
            with zipfile.ZipFile(archive) as z:
                if any(i.flag_bits & 0x1 for i in z.infolist()):
                    raise BrokenArchive("the archive needs a password")
                z.extractall(target)
        except zipfile.BadZipFile as e:
            raise BrokenArchive(f"the archive is damaged ({e})") from e
        return
    command = _command(archive, target)
    if command is None:
        raise UnpackError("no unpacker is installed (unar, unrar, 7z or bsdtar)")
    try:
        result = run(command)
    except subprocess.TimeoutExpired as e:
        raise UnpackError(f"{os.path.basename(archive)} took longer than {TIMEOUT // 3600} hours") from e
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1] if detail else f"{command[0]} stopped with code {result.returncode}"
        raise BrokenArchive(f"{os.path.basename(archive)}: {message}")


def _command(archive: str, target: str) -> list[str] | None:
    """The unpacker's command line, never waiting for a password (an encrypted archive fails instead)."""
    if exe := which("unar"):
        return [exe, "-o", target, "-f", "-D", "-q", "-p", "", archive]
    if exe := which("unrar"):
        return [exe, "x", "-o+", "-p-", "-y", "-idq", archive, target + os.sep]
    if exe := which("7z") or which("7zz") or desktop.tool("7z.exe"):
        return [exe, "x", "-y", "-p", f"-o{target}", archive]
    if exe := which("bsdtar"):
        return [exe, "-xf", archive, "-C", target]
    return None


def _size(value: int) -> str:
    return f"{value / 1024**3:.1f} GB" if value >= 1024**3 else f"{max(1, round(value / 1024**2))} MB"
