"""System > Backups (Mastarr's addition, after Radarr's System > Backup): download the database in one click, keep
copies on the server, and restore one (from the server or a file).

A backup is a consistent copy of the database (SQLite's online backup, `migrate.copy_database`). Restoring never swaps
the database under a running Mastarr: the copy is checked (an SQLite file with Mastarr's tables, from this version or an
older one), staged next to the database, and Mastarr restarts; on start, before the migrations, `apply_staged` keeps
the current database as a "before restore" backup and puts the staged one in its place, then the migrations bring it up
to date. In Docker the container comes straight back (restart: unless-stopped); the Windows app starts its server again.

Stored passwords stay encrypted with the APP_SECRET_KEY they were saved with: a backup from another install needs its
key.
"""

from __future__ import annotations

import logging
import os
import shutil
import signal
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import regex

from mastarr import desktop
from mastarr.core.config import get_env
from mastarr.db.migrate import copy_database, current_revision, revisions

log = logging.getLogger(__name__)

STAGED = "mastarr.db.restore"
MANUAL_TO_KEEP = 10
REQUIRED_TABLES = {"alembic_version", "settings", "users", "movies", "series"}
KINDS = {
    "mastarr_backup_": "scheduled",
    "mastarr_manual_": "manual",
    "mastarr_before_upgrade_": "before an update",
    "mastarr_before_restore_": "before a restore",
}
_NAME = regex.compile(r"^mastarr_[a-z_]+_\d{4}\.\d{2}\.\d{2}_\d{2}\.\d{2}\.\d{2}(?:_from_\w+)?\.db$")
SQLITE_HEADER = b"SQLite format 3\x00"


class BackupError(ValueError):
    pass


def _stamp() -> str:
    return datetime.now().strftime("%Y.%m.%d_%H.%M.%S")


def _kind(name: str) -> str:
    return next((kind for prefix, kind in KINDS.items() if name.startswith(prefix)), "other")


def listing() -> list[dict[str, Any]]:
    """The backups on the server, newest first."""
    folder = get_env().backups_dir
    if not folder.is_dir():
        return []
    items = []
    for path in folder.glob("mastarr_*.db"):
        if not _NAME.match(path.name):
            continue
        stat = path.stat()
        items.append({"name": path.name, "kind": _kind(path.name), "size": stat.st_size, "created": datetime.fromtimestamp(stat.st_mtime, UTC)})
    return sorted(items, key=lambda i: i["created"], reverse=True)


def path_of(name: str) -> Path:
    """A backup on the server by name (never a path outside the backups folder)."""
    if not _NAME.match(name):
        raise BackupError("There's no backup by that name")
    path = get_env().backups_dir / name
    if not path.is_file():
        raise BackupError("There's no backup by that name")
    return path


def create() -> Path:
    """Back up now (kept with the others: the last 10 made by hand)."""
    env = get_env()
    env.backups_dir.mkdir(parents=True, exist_ok=True)
    target = env.backups_dir / f"mastarr_manual_{_stamp()}.db"
    copy_database(env.db_path, target)
    for stale in sorted(env.backups_dir.glob("mastarr_manual_*.db"), reverse=True)[MANUAL_TO_KEEP:]:
        stale.unlink(missing_ok=True)
    log.info("Database backed up to %s", target.name)
    return target


def delete(name: str) -> None:
    path_of(name).unlink()


def validate(path: Path) -> str:
    """Raise BackupError unless `path` is a Mastarr database this version can open; returns its schema revision."""
    try:
        with open(path, "rb") as f:
            header = f.read(len(SQLITE_HEADER))
    except OSError as e:
        raise BackupError(f"It can't be read: {e}") from e
    if header != SQLITE_HEADER:
        raise BackupError("That isn't a Mastarr backup (not an SQLite database)")
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as conn:
            tables = {name for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            if (conn.execute("PRAGMA quick_check").fetchone() or ("",))[0] != "ok":
                raise BackupError("The backup is damaged (SQLite's check failed)")
    except sqlite3.DatabaseError as e:
        raise BackupError(f"The backup can't be opened: {e}") from e
    missing = REQUIRED_TABLES - tables
    if missing:
        raise BackupError("That isn't a Mastarr backup (it has no " + ", ".join(sorted(missing)) + " tables)")
    revision = current_revision(path)
    if revision is None:
        raise BackupError("That isn't a Mastarr backup (no schema version)")
    if revision not in revisions():
        raise BackupError("That backup is from a newer Mastarr: update Mastarr first, then restore it")
    return revision


def stage_file(path: Path) -> str:
    """Check a backup on the server and stage it to replace the database at the next start."""
    revision = validate(path)
    target = get_env().config_dir / STAGED
    shutil.copyfile(path, target)
    log.info("Staged %s (schema %s) to be restored at the next start", path.name, revision)
    return revision


def upload_path() -> Path:
    """Where an uploaded backup is written while it arrives."""
    return get_env().config_dir / (STAGED + ".part")


def stage_uploaded(partial: Path) -> str:
    """Check an uploaded backup and stage it."""
    revision = validate(partial)
    os.replace(partial, get_env().config_dir / STAGED)
    log.info("Staged an uploaded backup (schema %s) to be restored at the next start", revision)
    return revision


def cancel() -> None:
    """Don't restore the staged backup after all."""
    (get_env().config_dir / STAGED).unlink(missing_ok=True)


def staged() -> bool:
    return (get_env().config_dir / STAGED).exists()


def apply_staged() -> str | None:
    """At start, before the migrations: put a staged backup in place of the database, keeping the current one."""
    env = get_env()
    staged_path = env.config_dir / STAGED
    if not staged_path.exists():
        return None
    try:
        validate(staged_path)
    except BackupError as e:
        log.error("Not restoring the staged backup: %s", e)
        staged_path.unlink(missing_ok=True)
        return None
    kept = None
    if env.db_path.exists():
        env.backups_dir.mkdir(parents=True, exist_ok=True)
        kept = env.backups_dir / f"mastarr_before_restore_{_stamp()}.db"
        copy_database(env.db_path, kept)
    for suffix in ("-wal", "-shm"):
        Path(str(env.db_path) + suffix).unlink(missing_ok=True)
    os.replace(staged_path, env.db_path)
    message = "Restored the database from a backup" + (f" (the one it replaced is {kept.name})" if kept else "")
    log.warning(message)
    return message


# Tests replace this to stay alive.
def _stop() -> None:
    if desktop.enabled():
        desktop.send("restart")  # it closes our stdin, waits for the clean stop and starts the server again
        return
    os.kill(os.getpid(), signal.SIGTERM)


def restart(delay: float = 1.5) -> None:
    """Stop Mastarr shortly (after the response is sent); Docker (restart: unless-stopped) or the Windows app
    starts it again."""
    timer = threading.Timer(delay, lambda: _stop())
    timer.daemon = True
    timer.start()
