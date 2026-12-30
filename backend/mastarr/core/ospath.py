"""Platform-aware path arithmetic for paths reported by other machines (download clients).

Ported from Radarr src/NzbDrone.Common/Disk/OsPath.cs. A path's kind (Windows/Unix) comes from its
own shape, not from the OS Mastarr runs on, so `C:\\Downloads` from a Windows qBittorrent and
`/data/downloads` from a container can both be remapped correctly.
"""

from __future__ import annotations

from enum import Enum

import regex

_UNC_PATH_REGEX = regex.compile(r"(?<unc>^\\\\(?:\?\\UNC\\)?[^\\]+\\[^\\]+)(?:\\|$)", regex.IGNORECASE)


class OsPathKind(Enum):
    UNKNOWN = "unknown"
    WINDOWS = "windows"
    UNIX = "unix"


def _has_windows_drive_letter(path: str) -> bool:
    if len(path) < 2:
        return False
    if not path[0].isalpha() or path[1] != ":":
        return False
    if len(path) > 2 and path[2] not in ("\\", "/"):
        return False
    return True


def _detect_path_kind(path: str) -> OsPathKind:
    if path.startswith("/"):
        return OsPathKind.UNIX
    if _has_windows_drive_letter(path) or "\\" in path:
        return OsPathKind.WINDOWS
    if "/" in path:
        return OsPathKind.UNIX
    return OsPathKind.UNKNOWN


def _fix_slashes(path: str, kind: OsPathKind) -> str:
    if kind == OsPathKind.WINDOWS:
        return path.replace("/", "\\")
    if kind == OsPathKind.UNIX:
        path = path.replace("\\", "/")
        while "//" in path:
            path = path.replace("//", "/")
        return path
    return path


def _trim_trailing_slash(path: str, kind: OsPathKind) -> str:
    if kind == OsPathKind.WINDOWS and not path.endswith(":\\"):
        while not path.endswith(":\\") and path.endswith("\\"):
            path = path[:-1]
        return path
    if kind == OsPathKind.UNIX and path != "/":
        while path != "/" and path.endswith("/"):
            path = path[:-1]
        return path
    return path


class OsPath:
    __slots__ = ("_kind", "_path")

    def __init__(self, path: str | None, kind: OsPathKind | None = None) -> None:
        if kind is None:
            if path is None:
                self._kind = OsPathKind.UNKNOWN
                self._path = ""
            else:
                self._kind = _detect_path_kind(path)
                self._path = _fix_slashes(path, self._kind)
        else:
            self._kind = kind
            self._path = "" if path is None else _fix_slashes(path, kind)

    # -- properties --

    @property
    def kind(self) -> OsPathKind:
        return self._kind

    @property
    def is_windows_path(self) -> bool:
        return self._kind == OsPathKind.WINDOWS

    @property
    def is_unix_path(self) -> bool:
        return self._kind == OsPathKind.UNIX

    @property
    def is_empty(self) -> bool:
        return not self._path.strip()

    @property
    def is_rooted(self) -> bool:
        if self.is_windows_path:
            return self._path.startswith("\\\\") or _has_windows_drive_letter(self._path)
        if self.is_unix_path:
            return self._path.startswith("/")
        return False

    @property
    def directory(self) -> OsPath:
        index = self._get_file_name_index()
        if index == -1:
            return OsPath.null()
        root_length = self._get_root_length()
        if root_length == len(self._path):
            return OsPath.null()
        if root_length > index + 1:
            return OsPath(self._path[:root_length])
        return OsPath(self._path[:index], self._kind).as_directory()

    @property
    def full_path(self) -> str:
        return self._path

    @property
    def path_without_trailing_slash(self) -> str:
        return _trim_trailing_slash(self._path, self._kind)

    @property
    def file_name(self) -> str | None:
        index = self._get_file_name_index()
        if index == -1:
            path = self._path.strip("\\/")
            return path or None
        return self._path[index:].strip("\\/")

    @property
    def name(self) -> str:
        """Behaves like DirectoryInfo.Name."""
        index = self._get_file_name_index()
        if index == -1:
            return self.path_without_trailing_slash
        root_length = self._get_root_length()
        if root_length > index + 1:
            return self._path[:root_length]
        return _trim_trailing_slash(self._path[index:].lstrip("/\\"), self._kind)

    def _get_file_name_index(self) -> int:
        if len(self._path) < 2:
            return -1
        # LastIndexOfAny(['/', '\\'], Length - 2)
        search = self._path[: len(self._path) - 1]
        index = max(search.rfind("/"), search.rfind("\\"))
        if index == -1:
            return -1
        if self._path.startswith("\\\\") and index < 2:
            return -1
        if self._path.startswith("/") and index == 0:
            index += 1
        return index

    def _get_root_length(self) -> int:
        if not self.is_rooted:
            return 0
        if self._kind == OsPathKind.UNIX:
            return 1
        if self._kind == OsPathKind.WINDOWS:
            if _has_windows_drive_letter(self._path):
                return 3
            unc = _UNC_PATH_REGEX.match(self._path)
            # \\?\UNC\server\share\ or \\server\share
            if unc:
                return len(unc.group("unc"))
            # \\?\C:\
            if self._path.startswith("\\\\?\\"):
                return 7
        return 0

    def _get_fragments(self) -> list[str]:
        return [f for f in regex.split(r"[\\/]", self._path) if f]

    @staticmethod
    def null() -> OsPath:
        return OsPath(None)

    def as_directory(self) -> OsPath:
        if self.is_empty:
            return self
        if self._kind == OsPathKind.WINDOWS:
            return OsPath(self._path.rstrip("\\") + "\\", self._kind)
        if self._kind == OsPathKind.UNIX:
            return OsPath(self._path.rstrip("/") + "/", self._kind)
        return self

    def contains(self, other: OsPath) -> bool:
        if not self.is_rooted or not other.is_rooted:
            return False
        left, right = self._get_fragments(), other._get_fragments()
        if len(right) < len(left):
            return False
        ignore_case = OsPathKind.WINDOWS in (self._kind, other._kind)
        return all(_equal(a, b, ignore_case) for a, b in zip(left, right, strict=False))

    def equals(self, other: object, ignore_trailing_slash: bool = False) -> bool:
        if isinstance(other, str):
            other = OsPath(other)
        if not isinstance(other, OsPath):
            return False
        if self._path == other._path:
            return True
        left = self.path_without_trailing_slash if ignore_trailing_slash else self._path
        right = other.path_without_trailing_slash if ignore_trailing_slash else other._path
        return _equal(left, right, OsPathKind.WINDOWS in (self._kind, other._kind))

    def __eq__(self, other: object) -> bool:
        if other is None:
            return False
        return self.equals(other)

    def __hash__(self) -> int:
        return hash(self._path.lower())

    def __str__(self) -> str:
        return self._path

    def __repr__(self) -> str:
        return f"OsPath({self._path!r}, {self._kind.name})"

    def __add__(self, right: OsPath | str) -> OsPath:
        if isinstance(right, str):
            right = OsPath(right)
        if self._kind != right._kind and right._kind != OsPathKind.UNKNOWN:
            raise ValueError(f"Cannot combine OsPaths of different platforms ('{self}' + '{right}')")
        if right.is_empty:
            return self
        if right.is_rooted:
            return right
        if OsPathKind.WINDOWS in (self._kind, right._kind):
            return OsPath("\\".join([self._path.rstrip("\\"), right._path.lstrip("\\")]), OsPathKind.WINDOWS)
        if OsPathKind.UNIX in (self._kind, right._kind):
            return OsPath("/".join([self._path.rstrip("/"), right._path]), OsPathKind.UNIX)
        return OsPath("/".join([self._path, right._path]), OsPathKind.UNKNOWN)

    def __sub__(self, right: OsPath) -> OsPath:
        """Relative path from `right` to `self`."""
        if not self.is_rooted or not right.is_rooted:
            raise ValueError("Cannot determine relative path for unrooted paths.")
        left_fragments, right_fragments = self._get_fragments(), right._get_fragments()
        ignore_case = OsPathKind.WINDOWS in (self._kind, right._kind)
        i = 0
        while i < len(left_fragments) and i < len(right_fragments):
            if not _equal(left_fragments[i], right_fragments[i], ignore_case):
                break
            i += 1
        if i == 0:
            return right
        new_fragments = [".."] * (len(right_fragments) - i) + left_fragments[i:]
        if self._path.endswith(("\\", "/")):
            new_fragments.append("")
        sep = "\\" if ignore_case else "/"
        return OsPath(sep.join(new_fragments), OsPathKind.UNKNOWN)


def _equal(a: str, b: str, ignore_case: bool) -> bool:
    return a.casefold() == b.casefold() if ignore_case else a == b
