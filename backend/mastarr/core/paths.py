"""Path helpers ported from Radarr src/NzbDrone.Common/Extensions/PathExtensions.cs.

Comparisons follow DiskProviderBase.PathStringComparison: case-insensitive for Windows paths, exact otherwise
(the Docker image runs on Linux).
"""

from __future__ import annotations

import os
import unicodedata

from mastarr.core.ospath import OsPath, OsPathKind


class NotParentError(ValueError):
    """NotParentException."""


def clean_file_path(path: str) -> str:
    """CleanFilePath: trailing spaces and separators removed."""
    path = path.rstrip(" ").strip()
    if not path:
        raise ValueError("path")
    if "/" not in path and path.startswith("\\\\"):
        return path.rstrip("/\\")
    return path.rstrip("/").strip("\\") if OsPath(path).is_windows_path else path.rstrip("/") or "/"


def path_equals(first: str, second: str | None) -> bool:
    if second is None:
        return False
    first, second = unicodedata.normalize("NFC", first), unicodedata.normalize("NFC", second)
    ignore_case = OsPathKind.WINDOWS in (OsPath(first).kind, OsPath(second).kind)
    if (first.casefold() == second.casefold()) if ignore_case else (first == second):
        return True
    a, b = clean_file_path(first), clean_file_path(second)
    return a.casefold() == b.casefold() if ignore_case else a == b


def path_key(path: str) -> str:
    """What path_equals compares, for set and dict lookups (Mastarr's addition: matching hundreds of files against
    hundreds of rows pair by pair is quadratic): the cleaned path, case-folded for Windows paths."""
    path = unicodedata.normalize("NFC", path)
    try:
        cleaned = clean_file_path(path)
    except ValueError:
        cleaned = path
    return cleaned.casefold() if OsPath(path).kind == OsPathKind.WINDOWS else cleaned


def is_parent_path(parent_path: str, child_path: str) -> bool:
    parent, child = OsPath(parent_path), OsPath(child_path)
    while not child.directory.is_empty:
        if child.directory.equals(parent, True):
            return True
        child = child.directory
    return False


def get_relative_path(parent_path: str, child_path: str) -> str:
    if not is_parent_path(parent_path, child_path):
        raise NotParentError(f"{child_path} is not a child of {parent_path}")
    return child_path[len(parent_path) :].strip("\\/")


def get_parent_path(child_path: str) -> str | None:
    directory = OsPath(child_path).directory
    return None if directory.is_empty else directory.path_without_trailing_slash


def get_clean_path(path: str) -> str | None:
    os_path = OsPath(path)
    return None if os_path.is_empty else os_path.path_without_trailing_slash


def join(*parts: str) -> str:
    """Path.Combine with the separator of the first part (Linux paths in Docker, Windows paths in development)."""
    if parts and OsPath(parts[0]).is_windows_path:
        return "\\".join([parts[0].rstrip("\\/")] + [p.strip("\\/") for p in parts[1:] if p])
    return os.path.join(*parts).replace("\\", "/") if parts and parts[0].startswith("/") else os.path.join(*parts)
