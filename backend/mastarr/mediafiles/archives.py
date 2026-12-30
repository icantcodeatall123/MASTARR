"""What's inside a downloaded archive, without unpacking it (Mastarr's bad release detection).

Fake releases hide a "codec installer" (an .exe or a shortcut) in a RAR, or lock the video behind a password and point
at a website for it. This reads the archive's own headers: ZIP through the standard library, RAR 4 and RAR 5 block by
block (the file names and their "encrypted" flags, or the archive's encrypted headers), and 7-Zip far enough to see an
AES coder (its names are in a compressed header, so only "password-protected" is known there). Nothing is extracted
and nothing outside the headers is read.
"""

from __future__ import annotations

import logging
import os
import struct
import zipfile
from dataclasses import dataclass, field

log = logging.getLogger(__name__)

RAR4_SIGNATURE = b"Rar!\x1a\x07\x00"
RAR5_SIGNATURE = b"Rar!\x1a\x07\x01\x00"
SEVEN_ZIP_SIGNATURE = b"7z\xbc\xaf\x27\x1c"
SEVEN_ZIP_AES = b"\x06\xf1\x07\x01"
MAX_ENTRIES = 5000  # a header walk stops here (a broken or hostile archive can't keep it busy)
MAX_HEADER = 4 * 1024 * 1024


@dataclass
class ArchiveReport:
    path: str
    kind: str  # rar | zip | 7z
    encrypted: bool = False  # a password is needed for its contents (or even its file names)
    names: list[str] = field(default_factory=list)  # what's inside, when the archive says


def is_first_volume(path: str) -> bool:
    """A multi-volume RAR is read from its first part (name.part1.rar / name.rar with .r00, ...)."""
    lower = os.path.basename(path).lower()
    if lower.endswith(".rar"):
        stem = lower[:-4]
        if ".part" in stem:
            number = stem.rsplit(".part", 1)[1]
            return number.isdigit() and int(number) == 1
        return True
    return lower.endswith((".zip", ".7z"))


def inspect(path: str) -> ArchiveReport | None:
    """The archive's report; None when it isn't one Mastarr reads, or can't be read."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            f.seek(0)
            if head.startswith(RAR5_SIGNATURE):
                return _rar5(f, path)
            if head.startswith(RAR4_SIGNATURE):
                return _rar4(f, path)
            if head.startswith(SEVEN_ZIP_SIGNATURE):
                return _seven_zip(f, path)
        if zipfile.is_zipfile(path):
            return _zip(path)
    except (OSError, struct.error, zipfile.BadZipFile, ValueError, EOFError) as e:
        log.debug("Couldn't read archive %s: %s", path, e)
    return None


def _zip(path: str) -> ArchiveReport:
    with zipfile.ZipFile(path) as archive:
        infos = archive.infolist()[:MAX_ENTRIES]
    return ArchiveReport(path, "zip", any(i.flag_bits & 0x1 for i in infos), [i.filename for i in infos if not i.is_dir()])


def _vint(data: bytes, pos: int) -> tuple[int, int]:
    """RAR 5's variable-length integer: 7 bits a byte, low bits first."""
    value = shift = 0
    while True:
        if pos >= len(data):
            raise ValueError("truncated vint")
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("vint too long")


def _rar5(f, path: str) -> ArchiveReport:  # type: ignore[no-untyped-def]
    """RAR 5.0 (https://www.rarlab.com/technote.htm): blocks of [CRC32][header size][type][flags]..."""
    report = ArchiveReport(path, "rar")
    pos = len(RAR5_SIGNATURE)
    size = os.fstat(f.fileno()).st_size
    for _ in range(MAX_ENTRIES):
        if pos + 7 > size:
            break
        f.seek(pos + 4)  # past the header CRC
        prefix = f.read(3)
        header_size, after = _vint(prefix + f.read(8), 0)
        if header_size <= 0 or header_size > MAX_HEADER:
            break
        f.seek(pos + 4 + after)
        header = f.read(header_size)
        kind, p = _vint(header, 0)
        flags, p = _vint(header, p)
        extra_size = data_size = 0
        if flags & 0x0001:
            extra_size, p = _vint(header, p)
        if flags & 0x0002:
            data_size, p = _vint(header, p)
        if kind == 4:  # archive encryption header: even the names need the password
            report.encrypted = True
            break
        if kind == 2:  # file header
            file_flags, p = _vint(header, p)
            _unpacked, p = _vint(header, p)
            _attributes, p = _vint(header, p)
            if file_flags & 0x0002:
                p += 4  # mtime
            if file_flags & 0x0004:
                p += 4  # data CRC32
            _compression, p = _vint(header, p)
            _host, p = _vint(header, p)
            name_length, p = _vint(header, p)
            name = header[p : p + name_length].decode("utf-8", "replace")
            p += name_length
            if not file_flags & 0x0001:  # not a directory
                report.names.append(name)
            # extra area records: [size][type]...; type 1 is the file's encryption record
            extra_end = len(header)
            q = extra_end - extra_size if extra_size else extra_end
            while q < extra_end:
                record_size, r = _vint(header, q)
                record_type, _ = _vint(header, r)
                if record_type == 0x01:
                    report.encrypted = True
                q = r + record_size
        if kind == 5:  # end of archive
            break
        pos = pos + 4 + after + header_size + data_size
    return report


def _rar4(f, path: str) -> ArchiveReport:  # type: ignore[no-untyped-def]
    """RAR 1.5-4.x: blocks of [CRC16][type][flags][header size], file blocks followed by their packed data."""
    report = ArchiveReport(path, "rar")
    pos = len(RAR4_SIGNATURE)
    size = os.fstat(f.fileno()).st_size
    for _ in range(MAX_ENTRIES):
        if pos + 7 > size:
            break
        f.seek(pos)
        block = f.read(7)
        _crc, kind, flags, header_size = struct.unpack("<HBHH", block)
        if header_size < 7:
            break
        add_size = 0
        if kind == 0x73 and flags & 0x0080:  # main header: block headers are encrypted
            report.encrypted = True
            break
        if kind == 0x74:  # file header
            f.seek(pos + 7)
            rest = f.read(header_size - 7)
            pack_size, _unp, _host, _crc32, _time, _ver, _method, name_size, _attr = struct.unpack("<IIBIIBBHI", rest[:25])
            offset = 25
            if flags & 0x0100:  # 64-bit sizes
                high_pack, _high_unp = struct.unpack("<II", rest[25:33])
                pack_size |= high_pack << 32
                offset = 33
            raw = rest[offset : offset + name_size]
            name = (raw.split(b"\x00", 1)[0] if flags & 0x0200 else raw).decode("utf-8", "replace")
            if flags & 0x0004:
                report.encrypted = True
            if (flags & 0x00E0) != 0x00E0:  # not a directory
                report.names.append(name)
            add_size = pack_size
        elif flags & 0x8000:
            f.seek(pos + 7)
            (add_size,) = struct.unpack("<I", f.read(4))
        if kind == 0x7B:  # end of archive
            break
        pos += header_size + add_size
    return report


def _seven_zip(f, path: str) -> ArchiveReport:  # type: ignore[no-untyped-def]
    """7-Zip: the start header points at the (usually compressed) header; an AES coder there means a password."""
    report = ArchiveReport(path, "7z")
    start = f.read(32)
    next_offset, next_size = struct.unpack("<QQ", start[12:28])
    if 0 < next_size <= MAX_HEADER:
        f.seek(32 + next_offset)
        header = f.read(next_size)
        report.encrypted = SEVEN_ZIP_AES in header
    return report
