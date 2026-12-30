"""Encryption of secrets at rest (settings fields, Plex tokens, indexer credentials).

Values are Fernet tokens keyed from APP_SECRET_KEY via HKDF-SHA256 and stored with an
`enc:v1:` prefix so plain and encrypted values can be told apart.
"""

from __future__ import annotations

import base64
import logging
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from mastarr.core.config import get_env

log = logging.getLogger(__name__)

PREFIX = "enc:v1:"
MASK = "********"

def _secret_key() -> str:
    env = get_env()
    if env.app_secret_key:
        return env.app_secret_key
    # No APP_SECRET_KEY: Mastarr makes its own on the first start and keeps it in the config directory (the Docker
    # volume), so an install needs nothing in .env. It travels with the volume; a key in .env keeps it apart.
    env.ensure_dirs()
    key_file = env.config_dir / ".secret_key"
    if not key_file.exists():
        key_file.write_text(secrets.token_urlsafe(48), encoding="utf-8")
        try:
            key_file.chmod(0o600)
        except OSError:
            pass
        log.info("APP_SECRET_KEY is empty: made a secret key in %s", key_file)
    return key_file.read_text(encoding="utf-8").strip()


@lru_cache
def _fernet() -> Fernet:
    hkdf = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"mastarr-secrets", info=b"settings-v1")
    key = hkdf.derive(_secret_key().encode("utf-8"))
    return Fernet(base64.urlsafe_b64encode(key))


def is_encrypted(value: str | None) -> bool:
    return bool(value) and value.startswith(PREFIX)  # type: ignore[union-attr]


def encrypt(value: str | None) -> str | None:
    if value is None or value == "" or is_encrypted(value):
        return value
    return PREFIX + _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt(value: str | None) -> str | None:
    if not is_encrypted(value):
        return value
    try:
        return _fernet().decrypt(value[len(PREFIX) :].encode("ascii")).decode("utf-8")  # type: ignore[index]
    except InvalidToken:
        log.error("Could not decrypt a stored secret; was APP_SECRET_KEY changed?")
        return None


def mask(value: str | None) -> str:
    return MASK if value else ""


def reset_cache() -> None:
    """For tests that swap APP_SECRET_KEY."""
    _fernet.cache_clear()
