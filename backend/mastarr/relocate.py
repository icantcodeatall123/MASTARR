"""Relocate the library: rewrite stored paths after the files moved, or after Mastarr moved, without touching a file
(Mastarr's addition; Radarr and Sonarr only change one root folder at a time, and move the files).

    docker compose run --rm mastarr python -m mastarr.relocate "M:\\" /nas/M --client-host host.docker.internal

Every stored path under the old prefix gets the new one: root folders, movies, series, collections, monitored people,
the recycle bin, settings (Drive Space) and history. Paths inside a title's folder take the new prefix's separators
(Windows' "Season 01\\file.mkv" is "Season 01/file.mkv" in Docker). With --client-host, a download client Mastarr
reached at localhost is reached at that host instead, and a remote path mapping translates the old paths it still
reports. Stop Mastarr first; --dry-run only counts.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import regex
from sqlalchemy import text
from sqlalchemy.orm import Session

from mastarr.core.config import get_env
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import upgrade_to_head

log = logging.getLogger(__name__)

# Absolute paths: they move from the old prefix to the new one
PATH_COLUMNS = (
    ("root_folders", "path"),
    ("movies", "path"),
    ("movies", "root_folder_path"),
    ("series", "path"),
    ("series", "root_folder_path"),
    ("movie_collections", "root_folder_path"),
    ("monitored_people", "movie_root_folder_path"),
    ("monitored_people", "tv_root_folder_path"),
    ("recycle_bin", "original_path"),
    ("recycle_bin", "folder"),
    ("scheduled_moves", "source"),
    ("scheduled_moves", "destination"),
)
# Paths relative to a title's folder (or to the download): only their separators change
RELATIVE_COLUMNS = (
    ("movie_files", "relative_path"),
    ("episode_files", "relative_path"),
    ("subtitle_files", "relative_path"),
    ("movie_files", "original_file_path"),
    ("episode_files", "original_file_path"),
)
# JSON: any string in it under the old prefix
JSON_COLUMNS = (("history", "data"), ("settings", "value"), ("recycle_bin", "items"))

_WINDOWS = regex.compile(r"^(?:[A-Za-z]:(?:[\\/]|$)|\\\\)")
LOCALHOST = ("localhost", "127.0.0.1", "::1")


def is_windows(path: str) -> bool:
    return bool(_WINDOWS.match(path))


@dataclass
class Mover:
    """Rewrites one prefix to another."""

    old: str
    new: str
    _old: str = field(init=False)
    _new: str = field(init=False)
    _sep: str = field(init=False)

    def __post_init__(self) -> None:
        self._old = self.old.replace("\\", "/").rstrip("/")
        self._new = self.new.replace("\\", "/").rstrip("/")
        self._sep = "\\" if is_windows(self.new) else "/"
        if not self._old or not self._new:
            raise ValueError("Both prefixes need a folder")

    def path(self, value: str) -> str | None:
        """`value` under the new prefix, in its separators; None when it isn't under the old one."""
        flat = value.replace("\\", "/")
        same = (lambda a, b: a.lower() == b.lower()) if is_windows(self.old) else (lambda a, b: a == b)
        if same(flat, self._old) or same(flat, self._old + "/"):
            rest = ""
        elif same(flat[: len(self._old) + 1], self._old + "/"):
            rest = flat[len(self._old) + 1 :]
        else:
            return None
        root = self._new if self._sep == "/" else self._new.replace("/", "\\")
        if rest:
            return root + self._sep + rest.replace("/", self._sep)
        return root if root and not root.endswith(":") else root + self._sep

    def relative(self, value: str) -> str:
        """A path inside a folder, in the new separators."""
        return value.replace("\\", "/") if self._sep == "/" else value.replace("/", "\\")

    def json(self, value: Any) -> tuple[Any, int]:
        """`value` with every string under the old prefix moved, and how many were."""
        if isinstance(value, str):
            moved = self.path(value)
            return (moved, 1) if moved is not None else (value, 0)
        if isinstance(value, list):
            out, count = [], 0
            for item in value:
                new, n = self.json(item)
                out.append(new)
                count += n
            return out, count
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            count = 0
            for key, item in value.items():
                result[key], n = self.json(item)
                count += n
            return result, count
        return value, 0


def _tables(db: Session) -> set[str]:
    return {r[0] for r in db.execute(text("select name from sqlite_master where type = 'table'"))}


def _rows(db: Session, table: str, column: str) -> Iterator[tuple[Any, Any]]:
    yield from db.execute(text(f'select rowid, "{column}" from "{table}" where "{column}" is not null'))


def relocate(db: Session, mover: Mover) -> dict[str, int]:
    """Rewrite every stored path. Returns how many values changed per table.column."""

    tables = _tables(db)
    changed: dict[str, int] = {}

    def update(table: str, column: str, rowid: Any, value: Any) -> None:
        db.execute(text(f'update "{table}" set "{column}" = :value where rowid = :rowid'), {"value": value, "rowid": rowid})
        changed[f"{table}.{column}"] = changed.get(f"{table}.{column}", 0) + 1

    for table, column in PATH_COLUMNS:
        if table in tables:
            for rowid, value in list(_rows(db, table, column)):
                moved = mover.path(str(value))
                if moved is not None and moved != value:
                    update(table, column, rowid, moved)
    for table, column in RELATIVE_COLUMNS:
        if table in tables:
            for rowid, value in list(_rows(db, table, column)):
                moved = mover.path(str(value)) or mover.relative(str(value))
                if moved != value:
                    update(table, column, rowid, moved)
    for table, column in JSON_COLUMNS:
        if table in tables:
            for rowid, value in list(_rows(db, table, column)):
                data = json.loads(value) if isinstance(value, str) else value
                moved, count = mover.json(data)
                if count:
                    update(table, column, rowid, json.dumps(moved))
    return changed


def point_clients_at(db: Session, host: str, mover: Mover | None) -> list[str]:
    """Download clients reached at localhost are reached at `host`; with a mover, a remote path mapping translates the
    old paths they report. Returns what changed, for the summary."""
    from mastarr.downloadclients import remote_path_mappings as rpm
    from mastarr.downloadclients import service
    from mastarr.models import DownloadClientRow

    done: list[str] = []
    for row in db.query(DownloadClientRow).all():
        settings = service.decrypt_settings(row.implementation, row.settings)
        if settings.host in LOCALHOST:
            settings.host = host
            row.settings = service.encrypt_settings(settings)
            done.append(f"{row.name} is reached at {host}")
    db.flush()
    if mover is not None and done:
        try:
            # the new folder may be a NAS share that isn't connected yet (Settings > NAS)
            mapping = rpm.add(db, host, mover.old, mover.new, folder_exists=lambda _path: True)
            done.append(f"remote path mapping {mapping.remote_path} -> {mapping.local_path} on {host}")
        except rpm.RemotePathMappingError as e:
            done.append(f"no remote path mapping added: {e}")
    return done


def add_nas_share(db: Session, mount_point: str, unc: str) -> str:
    """The NAS share the new prefix is (Settings > NAS): `//nas/media` for /nas/M, so it shows as M:\\ straight away.
    It has no login yet: add one (or switch it to NFS) in Settings > NAS."""
    from mastarr import nas
    from mastarr.models import NasShareRow

    match = regex.fullmatch(rf"{nas.MOUNT_ROOT}/([A-Z])", mount_point.rstrip("/"))
    if match is None:
        raise ValueError(f"--nas needs the new prefix to be {nas.MOUNT_ROOT}/<drive letter>")
    letter = match.group(1)
    host, _, share = unc.replace("\\", "/").strip("/").partition("/")
    if not host or not share:
        raise ValueError("--nas takes the share as //nas/share")
    if db.query(NasShareRow).filter_by(letter=letter).first() is None:
        db.add(NasShareRow(letter=letter, protocol="smb", host=host, share=share, username="", options="", enabled=True))
    return f"NAS share //{host}/{share} as {letter}:\\ (add its login in Settings > NAS)"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m mastarr.relocate", description=__doc__.split("\n\n")[0])
    parser.add_argument("old", help='the old prefix, e.g. "M:\\" or /mnt/media')
    parser.add_argument("new", help="the new prefix, e.g. /data")
    parser.add_argument("--client-host", help="reach download clients set to localhost at this host (e.g. host.docker.internal)")
    parser.add_argument("--no-mapping", action="store_true", help="with --client-host, don't add a remote path mapping")
    parser.add_argument("--nas", help="with a new prefix of /nas/<letter>: the NAS share it is, as //nas/share (Settings > NAS)")
    parser.add_argument("--dry-run", action="store_true", help="count what would change, write nothing")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    env = get_env()
    if not env.db_path.exists():
        print(f"No database at {env.db_path}", file=sys.stderr)
        return 1
    upgrade_to_head(env.db_path, env.backups_dir)
    init_engine(env.db_path)
    mover = Mover(args.old, args.new)
    with session_scope() as db:
        changed = relocate(db, mover)
        clients = point_clients_at(db, args.client_host, None if args.no_mapping else mover) if args.client_host else []
        if args.nas:
            clients.append(add_nas_share(db, args.new, args.nas))
        if args.dry_run:
            db.rollback()
    for key, count in sorted(changed.items()):
        print(f"{count:>7}  {key}")
    for line in clients:
        print(f"         {line}")
    print("Nothing was written (--dry-run)." if args.dry_run else f"Done: {sum(changed.values())} paths now under {args.new}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
