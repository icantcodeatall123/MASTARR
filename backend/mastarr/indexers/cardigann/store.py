"""Cardigann definitions on disk.

Ported from Prowlarr src/NzbDrone.Core/IndexerVersions/IndexerDefinitionUpdateService.cs: the definition package for
version 12 from indexers.prowlarr.com is unpacked into <config>/definitions on start and daily, custom YAML files live in
<config>/definitions/custom (an official definition wins a file or name clash), and the definitions Prowlarr implements
in C# are left out, along with TorrentLeech, which Mastarr implements itself.
TODO(ref): Prowlarr lists definitions from the server's index and fetches a missing one on demand; Mastarr reads the
unpacked package only.
"""

from __future__ import annotations

import asyncio
import io
import logging
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import httpx

from mastarr.core.config import get_env
from mastarr.core.tls import ssl_context
from mastarr.indexers.cardigann.definition import Definition, DefinitionError, load_yaml, parse
from mastarr.scheduler import scheduler

log = logging.getLogger(__name__)

DEFINITION_BRANCH = "master"
DEFINITION_VERSION = 12
PACKAGE_URL = f"https://indexers.prowlarr.com/{DEFINITION_BRANCH}/{DEFINITION_VERSION}/package.zip"
UPDATE_TASK = "update_indexer_definitions"

# IndexerDefinitionUpdateService._definitionBlocklist (moved to C# in Prowlarr), plus Mastarr's own TorrentLeech
BLOCKLIST = frozenset(
    {
        "aither", "animeworld", "audiobookbay", "beyond-hd-oneurl", "beyond-hd", "blutopia", "brsociety", "danishbytes",
        "datascene", "desitorrents", "hdbits", "lat-team", "mteamtp", "mteamtp2fa", "reelflix", "shareisland",
        "skipthecommercials", "tellytorrent", "torrentleech",
    }
)  # fmt: skip

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class DefinitionNotFound(DefinitionError):
    pass


@dataclass(frozen=True)
class DefinitionInfo:
    """CardigannMetaDefinition: what the add-indexer list shows."""

    file: str
    id: str
    name: str
    description: str
    language: str
    privacy: str
    links: tuple[str, ...]
    custom: bool = False


def definitions_dir() -> Path:
    return get_env().config_dir / "definitions"


def custom_dir() -> Path:
    return definitions_dir() / "custom"


_parsed: dict[Path, tuple[float, Definition]] = {}
_listing: tuple[tuple[tuple[str, float], ...], list[DefinitionInfo]] | None = None


def clear_cache() -> None:
    global _listing
    _parsed.clear()
    _listing = None


def _yaml_files(folder: Path) -> list[Path]:
    return sorted(folder.glob("*.yml")) if folder.is_dir() else []


def _info(data: object, file: str, custom: bool) -> DefinitionInfo:
    d = data if isinstance(data, dict) else {}
    kind = d.get("type")
    return DefinitionInfo(
        file=file,
        id=str(d.get("id") or file),
        name=str(d.get("name") or file),
        description=str(d.get("description") or ""),
        language=str(d.get("language") or ""),
        privacy={"private": "private", "public": "public"}.get(kind, "semi-private") if isinstance(kind, str) else "semi-private",
        links=tuple(str(link) for link in d.get("links") or [] if link),
        custom=custom,
    )


def all_definitions() -> list[DefinitionInfo]:
    """IndexerDefinitionUpdateService.All(): official definitions, then custom ones with a new file name and name."""
    global _listing
    files = [(p, False) for p in _yaml_files(definitions_dir())] + [(p, True) for p in _yaml_files(custom_dir())]
    signature = tuple((str(p), p.stat().st_mtime) for p, _ in files)
    if _listing is not None and _listing[0] == signature:
        return _listing[1]
    result: list[DefinitionInfo] = []
    seen_files: set[str] = set()
    seen_names: set[str] = set()
    for path, custom in files:
        if path.stem in BLOCKLIST and not custom:
            continue
        try:
            info = _info(load_yaml(path.read_text(encoding="utf-8")), path.stem, custom)
        except Exception as e:  # noqa: BLE001 - one broken file must not hide the others
            log.error("Error while parsing Cardigann definition %s: %s", path, e)
            continue
        if info.file in seen_files or info.name in seen_names:
            log.warning("Definition %s does not have unique file name or Indexer name", path)
            continue
        seen_files.add(info.file)
        seen_names.add(info.name)
        result.append(info)
    result.sort(key=lambda i: i.name.lower())
    _listing = (signature, result)
    return result


def _path_for(file: str) -> Path | None:
    for folder in (definitions_dir(), custom_dir()):
        path = folder / f"{file}.yml"
        if path.is_file():
            return path
    return None


def get_definition(file: str) -> Definition:
    """GetCachedDefinition: the parsed, cleaned definition (re-read when the file changes)."""
    if not file or not file.strip() or "/" in file or "\\" in file or file.startswith("."):
        raise DefinitionNotFound(f"Indexer definition for '{file}' does not exist.")
    path = _path_for(file)
    if path is None:
        raise DefinitionNotFound(f"Indexer definition for '{file}' does not exist.")
    mtime = path.stat().st_mtime
    cached = _parsed.get(path)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    definition = parse(path.read_text(encoding="utf-8"), file)
    _parsed[path] = (mtime, definition)
    return definition


def _extract(data: bytes, target: Path) -> tuple[int, int]:
    """Unpack the package's definitions over the folder: (how many it has, how many were new or changed). A file
    that's the same isn't written again, so its parsed definition (and the settings form built from it) is kept
    instead of being made afresh every day while the old copies stayed referenced."""
    target.mkdir(parents=True, exist_ok=True)
    count = changed = 0
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in archive.infolist():
            # file names only, so nothing lands outside the folder (or in custom/)
            name = PurePosixPath(member.filename.replace("\\", "/")).name
            if member.is_dir() or not name.endswith(".yml"):
                continue
            content = archive.read(member)
            count += 1
            path = target / name
            try:
                if path.read_bytes() == content:
                    continue
            except OSError:
                pass  # new
            path.write_bytes(content)
            changed += 1
    return count, changed


async def update_definitions() -> int:
    """UpdateLocalDefinitions: download the package and unpack it over the folder."""
    async with httpx.AsyncClient(transport=transport, verify=ssl_context(), timeout=60.0, follow_redirects=True) as client:
        response = await client.get(PACKAGE_URL)
        response.raise_for_status()
    count, changed = await asyncio.to_thread(_extract, response.content, definitions_dir())
    if changed:
        clear_cache()
    log.info("Updated %d indexer definitions (%d changed)", count, changed)
    return count


def register() -> None:
    if get_env().indexer_definitions:
        from mastarr import schedules

        # Runs when due (at once on a new install); not at every start.
        scheduler.register(UPDATE_TASK, "Update indexer definitions", schedules.interval("indexer_definitions"), update_definitions, live="Updating indexer definitions")
