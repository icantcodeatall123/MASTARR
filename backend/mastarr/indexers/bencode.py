"""Minimal bencode decoder: validates downloaded .torrent files and computes the v1 info hash.

Stands in for MonoTorrent's Torrent.Load, which Prowlarr TorrentIndexerBase.ValidateDownloadData and
Radarr's TorrentClientBase use to check a download and read its hash.
"""

from __future__ import annotations

import hashlib
from typing import Any


def _decode(data: bytes, i: int) -> tuple[Any, int]:
    if i >= len(data):
        raise ValueError("Unexpected end of data")
    c = data[i : i + 1]
    if c == b"i":
        end = data.index(b"e", i)
        return int(data[i + 1 : end]), end + 1
    if c == b"l":
        i += 1
        items = []
        while data[i : i + 1] != b"e":
            item, i = _decode(data, i)
            items.append(item)
        return items, i + 1
    if c == b"d":
        i += 1
        result: dict[bytes, Any] = {}
        while data[i : i + 1] != b"e":
            key, i = _decode(data, i)
            if not isinstance(key, bytes):
                raise ValueError("Dictionary keys must be strings")
            result[key], i = _decode(data, i)
        return result, i + 1
    if c.isdigit():
        colon = data.index(b":", i)
        length = int(data[i:colon])
        start = colon + 1
        if start + length > len(data):
            raise ValueError("String length exceeds data")
        return data[start : start + length], start + length
    raise ValueError(f"Invalid bencode at offset {i}")


def decode(data: bytes) -> Any:
    try:
        value, end = _decode(data, 0)
    except (IndexError, ValueError) as e:
        raise ValueError(f"Invalid bencoded data: {e}") from e
    return value


def _info_span(data: bytes) -> tuple[int, int]:
    """Byte range of the raw `info` value, so the hash covers the exact original encoding."""
    if data[:1] != b"d":
        raise ValueError("Torrent is not a dictionary")
    i = 1
    while data[i : i + 1] != b"e":
        key, i = _decode(data, i)
        start = i
        _, i = _decode(data, i)
        if key == b"info":
            return start, i
    raise ValueError("Torrent has no info dictionary")


def validate_torrent(data: bytes) -> dict[bytes, Any]:
    torrent = decode(data)
    if not isinstance(torrent, dict) or not isinstance(torrent.get(b"info"), dict):
        raise ValueError("Torrent has no info dictionary")
    info = torrent[b"info"]
    if b"name" not in info or (b"pieces" not in info and b"meta version" not in info):
        raise ValueError("Torrent info dictionary is incomplete")
    return torrent


def info_hash(data: bytes) -> str:
    start, end = _info_span(data)
    return hashlib.sha1(data[start:end]).hexdigest()  # noqa: S324 - BitTorrent v1 info hash
