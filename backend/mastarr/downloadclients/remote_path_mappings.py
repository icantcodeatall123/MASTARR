"""Remote path mappings: translate paths reported by the download client into paths Mastarr can read.

Ported from Radarr src/NzbDrone.Core/RemotePathMappings/RemotePathMappingService.cs. Remapping works on
an in-memory list (cached for 10 seconds, as Radarr does) so download clients can use it without a session.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from mastarr.core.ospath import OsPath
from mastarr.db import session_scope
from mastarr.models import RemotePathMappingRow

log = logging.getLogger(__name__)

CACHE_SECONDS = 10.0


class RemotePathMappingError(ValueError):
    """Validation failure (ArgumentException / InvalidOperationException / DirectoryNotFoundException)."""


@dataclass(frozen=True)
class RemotePathMapping:
    id: int
    host: str
    remote_path: str
    local_path: str


class RemotePathMapper:
    """RemapRemoteToLocal / RemapLocalToRemote over a fixed list of mappings."""

    def __init__(self, mappings: list[RemotePathMapping]) -> None:
        self.mappings = mappings

    def remap_remote_to_local(self, host: str, remote_path: OsPath) -> OsPath:
        if remote_path.is_empty or not self.mappings:
            return remote_path
        for mapping in self.mappings:
            if host.casefold() == mapping.host.casefold() and OsPath(mapping.remote_path).contains(remote_path):
                local_path = OsPath(mapping.local_path) + (remote_path - OsPath(mapping.remote_path))
                log.debug("Remapped remote path [%s] to local path [%s] for host [%s]", remote_path, local_path, host)
                return local_path
        return remote_path

    def remap_local_to_remote(self, host: str, local_path: OsPath) -> OsPath:
        if local_path.is_empty or not self.mappings:
            return local_path
        for mapping in self.mappings:
            if host.casefold() == mapping.host.casefold() and OsPath(mapping.local_path).contains(local_path):
                remote_path = OsPath(mapping.remote_path) + (local_path - OsPath(mapping.local_path))
                log.debug("Remapped local path [%s] to remote path [%s] for host [%s]", local_path, remote_path, host)
                return remote_path
        return local_path


# -- cached access --------------------------------------------------------------------------------

_cache_lock = threading.Lock()
_cache: tuple[float, list[RemotePathMapping]] | None = None


def _to_mapping(row: RemotePathMappingRow) -> RemotePathMapping:
    return RemotePathMapping(row.id, row.host, row.remote_path, row.local_path)


def all_mappings(db: Session | None = None) -> list[RemotePathMapping]:
    global _cache
    with _cache_lock:
        if _cache is not None and _cache[0] > time.monotonic():
            return list(_cache[1])
    if db is None:
        with session_scope() as s:
            mappings = [_to_mapping(r) for r in s.query(RemotePathMappingRow).order_by(RemotePathMappingRow.id).all()]
    else:
        mappings = [_to_mapping(r) for r in db.query(RemotePathMappingRow).order_by(RemotePathMappingRow.id).all()]
    with _cache_lock:
        _cache = (time.monotonic() + CACHE_SECONDS, mappings)
    return list(mappings)


def mapper(db: Session | None = None) -> RemotePathMapper:
    return RemotePathMapper(all_mappings(db))


def clear_cache() -> None:
    global _cache
    with _cache_lock:
        _cache = None


# -- CRUD (Add / Update / Remove with ValidateMapping) ---------------------------------------------

FolderExists = Callable[[str], bool]


def _clean(path: str) -> str:
    return OsPath(path.strip()).as_directory().full_path


def _validate(existing: list[RemotePathMapping], host: str, remote_path: str, local_path: str, folder_exists: FolderExists) -> None:
    if not host or not host.strip():
        raise RemotePathMappingError("Invalid Host")
    if remote_path.startswith(" "):
        raise RemotePathMappingError("Remote Path must not start with a space")
    remote, local = OsPath(remote_path), OsPath(local_path)
    if remote.is_empty:
        raise RemotePathMappingError("Invalid RemotePath. RemotePath cannot be empty.")
    if local.is_empty or not local.is_rooted:
        raise RemotePathMappingError("Invalid LocalPath. LocalPath cannot be empty and must not be the root.")
    if not folder_exists(local.full_path):
        raise RemotePathMappingError("Can't add mount point directory that doesn't exist.")
    if any(r.host == host and r.remote_path == remote_path for r in existing):
        raise RemotePathMappingError("RemotePath already configured.")


def add(db: Session, host: str, remote_path: str, local_path: str, folder_exists: FolderExists = os.path.isdir) -> RemotePathMapping:
    local_path, remote_path = _clean(local_path), _clean(remote_path)
    _validate(all_mappings(db), host, remote_path, local_path, folder_exists)
    row = RemotePathMappingRow(host=host.strip(), remote_path=remote_path, local_path=local_path)
    db.add(row)
    db.flush()
    clear_cache()
    return _to_mapping(row)


def update(db: Session, mapping_id: int, host: str, remote_path: str, local_path: str, folder_exists: FolderExists = os.path.isdir) -> RemotePathMapping:
    row = db.get(RemotePathMappingRow, mapping_id)
    if row is None:
        raise KeyError(mapping_id)
    local_path, remote_path = _clean(local_path), _clean(remote_path)
    _validate([m for m in all_mappings(db) if m.id != mapping_id], host, remote_path, local_path, folder_exists)
    row.host, row.remote_path, row.local_path = host.strip(), remote_path, local_path
    db.flush()
    clear_cache()
    return _to_mapping(row)


def remove(db: Session, mapping_id: int) -> None:
    db.query(RemotePathMappingRow).filter_by(id=mapping_id).delete()
    db.flush()
    clear_cache()
