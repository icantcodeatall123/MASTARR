"""Run Alembic migrations programmatically (on startup and in tests)."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import regex

if TYPE_CHECKING:
    from alembic.config import Config

log = logging.getLogger(__name__)

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
_REVISION = regex.compile(r"""^(down_revision|revision)\b[^=\n]*=\s*(?:["']([^"']+)["']|None)""", regex.MULTILINE)

# Copies made before an upgrade changes the database; separate from the daily backups so their rotation keeps these.
PRE_UPGRADE_BACKUPS_TO_KEEP = 5


# Downloaded again every day (two thirds of a typical database), so copies leave them out.
RE_DOWNLOADED_TABLES = ("imdb_ratings",)


def copy_database(db_path: Path | str, target: Path) -> None:
    """A consistent copy of the live database (SQLite's online backup), without the tables that are downloaded again."""
    with closing(sqlite3.connect(db_path)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        tables = {name for (name,) in dst.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        emptied = [t for t in RE_DOWNLOADED_TABLES if t in tables]
        for table in emptied:
            dst.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
        dst.commit()
        if emptied:
            dst.execute("VACUUM")
    from mastarr.core.disk import drop_cache

    drop_cache(str(target))  # a backup is written once and read only to restore: keep it out of the page cache


@lru_cache(maxsize=1)
def revisions() -> tuple[str, ...]:
    """This version's schema revisions, oldest first, read from the migration files: Alembic itself (10 MB of memory
    for as long as Mastarr runs) is loaded only when there is something to migrate."""
    after: dict[str | None, str] = {}
    for path in _VERSIONS.glob("*.py"):
        found = {name: value or None for name, value in _REVISION.findall(path.read_text(encoding="utf-8"))}
        if found.get("revision"):
            after[found.get("down_revision")] = str(found["revision"])
    chain: list[str] = []
    current = after.get(None)
    while current is not None and current not in chain:
        chain.append(current)
        current = after.get(current)
    return tuple(chain)


def alembic_config(db_path: Path | str) -> Config:
    from alembic.config import Config

    cfg = Config(str(_BACKEND_DIR / "alembic.ini")) if (_BACKEND_DIR / "alembic.ini").exists() else Config()
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))
    cfg.attributes["db_path"] = str(db_path)
    cfg.attributes["configure_logger"] = False
    return cfg


def upgrade_to_head(db_path: Path | str, backups_dir: Path | None = None) -> None:
    """Bring the database to this version's schema. With backups_dir, an existing database that is about to change (a
    newer Mastarr) is copied there first, so an update can always be rolled back with the data as it was."""
    path = Path(db_path)
    current = current_revision(path)
    known = revisions()
    if known and current == known[-1]:
        return
    if backups_dir is not None and current is not None:
        backup_before_upgrade(path, backups_dir, current)
    from alembic import command

    command.upgrade(alembic_config(db_path), "head")


def current_revision(db_path: Path) -> str | None:
    """The schema revision of an existing database, or None for a new one."""
    if not db_path.exists() or db_path.stat().st_size == 0:
        return None
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)) as conn:
        try:
            row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.OperationalError:
            return None
    return row[0] if row else None


def backup_before_upgrade(db_path: Path, backups_dir: Path, revision: str) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    target = backups_dir / f"mastarr_before_upgrade_{datetime.now():%Y.%m.%d_%H.%M.%S}_from_{revision}.db"
    copy_database(db_path, target)
    for stale in sorted(backups_dir.glob("mastarr_before_upgrade_*.db"), reverse=True)[PRE_UPGRADE_BACKUPS_TO_KEEP:]:
        stale.unlink(missing_ok=True)
    log.info("Saved a copy of the database before upgrading it from revision %s: %s", revision, target.name)
    return target
