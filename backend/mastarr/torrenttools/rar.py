"""Releases packed in RAR archives.

Ported from QBitTools RarRelease.cs. Spots releases that ship as RAR archives (name.rar plus name.r00, .r01 ... or
name.part01.rar ...). Radarr and Sonarr can't import those without an unpacker, so they are deleted as soon as
qBittorrent knows the file list. A torrent only counts when it has a .rar file and the archives are at least
half of what it downloads, so a normal movie with a small subtitles.rar beside it is left alone.
QBitTools's "any torrent named like a video release" scope is dropped: Mastarr only checks its own categories.
"""

from __future__ import annotations

from dataclasses import dataclass

import regex

MIN_ARCHIVE_SHARE = 0.5

# .rar, the old volume names .r00-.r999 and .s00-.s99.
_ARCHIVE_PART = regex.compile(r"\.(rar|r\d{2,3}|s\d{2})$", regex.IGNORECASE)


@dataclass(frozen=True)
class FileEntry:
    name: str
    size: int
    priority: int = 1  # 0 = not downloaded


@dataclass(frozen=True)
class RarFinding:
    parts: int
    archive_bytes: int
    total_bytes: int

    @property
    def reason(self) -> str:
        return f"packed in {self.parts} RAR {'archive' if self.parts == 1 else 'parts'} ({format_bytes(self.archive_bytes)})"


def is_archive_part(file_name: str) -> bool:
    return _ARCHIVE_PART.search(file_name) is not None


def inspect(files: list[FileEntry]) -> RarFinding | None:
    """The finding when the torrent is a RAR release; None when it isn't (or its file list is unknown)."""
    total = archive = parts = 0
    has_rar = False
    for file in files:
        if file.priority == 0:
            continue  # not downloaded
        total += file.size
        if is_archive_part(file.name):
            parts += 1
            archive += file.size
            has_rar |= file.name.lower().endswith(".rar")
    return RarFinding(parts, archive, total) if has_rar and total > 0 and archive >= total * MIN_ARCHIVE_SHARE else None


def format_bytes(value: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    size = float(value)
    unit = 0
    while size >= 1024 and unit < len(units) - 1:
        size /= 1024
        unit += 1
    if unit == 0:
        return f"{value} B"
    return f"{size:.1f}".removesuffix(".0") + f" {units[unit]}"
