"""Magnet link parsing.

Stands in for MonoTorrent `MagnetLink.Parse(...).InfoHashes.V1OrV2.ToHex()` as used by Radarr's
TorrentClientBase: the btih may be 40 hex characters or 32 base32 characters; the result is upper-case hex.
"""

from __future__ import annotations

import base64
from urllib.parse import parse_qsl, urlsplit


def info_hash(magnet_url: str) -> str:
    """Upper-case hex v1 info hash, or ValueError for links without a usable btih (FormatException)."""
    if not magnet_url.startswith("magnet:"):
        raise ValueError("Invalid magnet link: missing magnet: scheme")
    query = urlsplit(magnet_url).query
    for key, value in parse_qsl(query, keep_blank_values=True):
        if key != "xt" or not value.lower().startswith("urn:btih:"):
            continue
        digest = value[len("urn:btih:") :]
        if len(digest) == 40:
            bytes.fromhex(digest)  # validates
            return digest.upper()
        if len(digest) == 32:
            return base64.b32decode(digest.upper()).hex().upper()
        raise ValueError(f"Infohash in magnet link has an invalid length: {digest}")
    raise ValueError("Magnet link has no btih info hash")


def has_trackers(magnet_url: str) -> bool:
    """QBittorrent.AddFromMagnetLink checks `magnetLink.Contains("&tr=")`."""
    return "&tr=" in magnet_url
