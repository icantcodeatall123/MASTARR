"""Shared parts of the Radarr and Sonarr import (spec addendum): the v3 API client, path mapping, and bringing over
tags, custom formats, quality profiles, quality definitions (titles and sizes) and root folders.

Reads the apps' own API resources (Radarr.Api.V3 / Sonarr.Api.V3), whose shapes Mastarr's resources already follow:
custom formats are the JSON the TRaSH import takes, profile items are QualityProfileQualityItemResource, and quality
and language ids are the same per media type.
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import regex
from sqlalchemy.orm import Session

from mastarr.core import disk
from mastarr.core.tls import ssl_context
from mastarr.customformats import service as formats
from mastarr.models import CustomFormatRow, QualityDefinitionRow, QualityProfileRow, RootFolderRow, Tag
from mastarr.movies import rootfolders

log = logging.getLogger(__name__)

transport: httpx.AsyncBaseTransport | None = None  # tests swap in httpx.MockTransport

APP_NAMES = {"radarr": "Radarr", "sonarr": "Sonarr"}


class ArrError(Exception):
    pass


class ArrClient:
    """GET-only client for /api/v3 with the X-Api-Key header."""

    def __init__(self, url: str, api_key: str) -> None:
        self.base = url.rstrip("/")
        self.api_key = api_key

    async def get(self, path: str, **params: Any) -> Any:
        async with httpx.AsyncClient(timeout=120, verify=ssl_context(), transport=transport) as client:
            try:
                r = await client.get(f"{self.base}/api/v3{path}", params=params, headers={"X-Api-Key": self.api_key})
            except httpx.HTTPError as e:
                raise ArrError(f"Couldn't reach {self.base}: {e}") from e
        if r.status_code == 401:
            raise ArrError("The API key was rejected (401)")
        if r.status_code >= 400:
            raise ArrError(f"{path} returned HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise ArrError(f"{path} didn't return JSON; is the URL the app's address?") from e

    async def paged(self, path: str, page_size: int = 1000, **params: Any) -> list[dict[str, Any]]:
        """PagingResource endpoints (history, blocklist), newest first."""
        records: list[dict[str, Any]] = []
        page = 1
        while True:
            data = await self.get(path, page=page, pageSize=page_size, sortKey="date", sortDirection="descending", **params)
            batch = data.get("records") or []
            records += batch
            if len(batch) < page_size or len(records) >= int(data.get("totalRecords") or 0):
                return records
            page += 1

    async def status(self, app: str) -> dict[str, Any]:
        status = await self.get("/system/status")
        if not isinstance(status, dict) or str(status.get("appName", "")).lower() != app:
            raise ArrError(f"That address isn't {APP_NAMES[app]} (it says {status.get('appName') if isinstance(status, dict) else 'nothing'})")
        return status


# -- sessions: the API key stays in memory, never in a command body or a response -------------------------------


@dataclass
class ImportSession:
    app: str
    client: ArrClient
    mappings: list[PathMapping] = field(default_factory=list)
    options: dict[str, bool] = field(default_factory=dict)
    created: float = field(default_factory=time.monotonic)


_sessions: dict[str, ImportSession] = {}
SESSION_TTL = 3600


def open_session(session: ImportSession) -> str:
    now = time.monotonic()
    for token in [t for t, s in _sessions.items() if now - s.created > SESSION_TTL]:
        del _sessions[token]
    token = secrets.token_urlsafe(16)
    _sessions[token] = session
    return token


def get_session(token: str) -> ImportSession | None:
    return _sessions.get(token)


def close_session(token: str) -> None:
    _sessions.pop(token, None)


# -- paths ---------------------------------------------------------------------------------------------------------


@dataclass
class PathMapping:
    """A path prefix as the app sees it and the same folder as Mastarr sees it."""

    source: str
    target: str


def _trim(path: str) -> str:
    return path.rstrip("/\\") or path


def map_path(path: str | None, mappings: list[PathMapping]) -> str | None:
    """The longest matching prefix wins; paths without a mapping are used as they are (same mounts in both apps)."""
    if not path:
        return None
    best: PathMapping | None = None
    for m in mappings:
        source = _trim(m.source)
        if source and (path == source or path.startswith(source + "/") or path.startswith(source + "\\")):
            if best is None or len(source) > len(_trim(best.source)):
                best = m
    if best is None:
        return path
    rest = path[len(_trim(best.source)) :].lstrip("/\\")
    target = _trim(best.target)
    windows = "\\" in target or regex.match(r"^[A-Za-z]:", target) is not None
    sep = "\\" if windows else "/"
    rest = rest.replace("/", sep).replace("\\", sep)
    return f"{target}{sep}{rest}" if rest else target


def suggest_mappings(app_roots: list[str], db: Session, media_type: str) -> list[dict[str, str]]:
    """App root folders Mastarr can't see, paired with a Mastarr root folder of the same name when there is one."""
    ours = [r.path for r in rootfolders.all_rows(db, media_type)]
    out = []
    for root in app_roots:
        if disk.folder_exists(root):
            continue
        name = _trim(root).replace("\\", "/").rsplit("/", 1)[-1].lower()
        match = next((p for p in ours if _trim(p).replace("\\", "/").rsplit("/", 1)[-1].lower() == name), "")
        out.append({"source": root, "target": match})
    return out


# -- tags, custom formats, profiles, root folders --------------------------------------------------------------------


def import_tags(db: Session, tags: list[dict[str, Any]], dry_run: bool = False) -> tuple[dict[int, int], list[dict[str, Any]]]:
    """App tag id -> Mastarr tag id (matched by label, created when missing)."""
    existing = {t.label.lower(): t for t in db.query(Tag)}
    mapping: dict[int, int] = {}
    report = []
    for tag in tags:
        label = str(tag.get("label") or "").strip()
        if not label:
            continue
        row = existing.get(label.lower())
        report.append({"label": label, "action": "existing" if row else "create"})
        if dry_run:
            continue
        if row is None:
            row = Tag(label=label.lower())
            db.add(row)
            db.flush()
            existing[label.lower()] = row
        mapping[int(tag["id"])] = row.id
    return mapping, report


def import_formats(db: Session, media_type: str, items: list[dict[str, Any]], dry_run: bool = False) -> tuple[dict[int, int], list[dict[str, Any]]]:
    """App custom format id -> Mastarr id. A format with the same name is replaced by the app's version."""
    existing = {r.name: r for r in db.query(CustomFormatRow).filter_by(media_type=media_type)}
    mapping: dict[int, int] = {}
    report = []
    for item in items:
        name = str(item.get("name") or "").strip()
        try:
            formats.parse_payload(media_type, item)
        except formats.CustomFormatValidationError as e:
            report.append({"name": name, "action": "error", "message": "; ".join(err["message"] for err in e.errors)})
            continue
        report.append({"name": name, "action": "replace" if name in existing else "create"})
        if dry_run:
            continue
        [result] = formats.import_formats(db, media_type, item, replace=True)
        if result["action"] == "error":
            report[-1] = {"name": name, "action": "error", "message": str(result.get("errors"))}
            continue
        mapping[int(item["id"])] = result["id"]
    return mapping, report


def _profile_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """QualityProfileQualityItemResource -> ProfileItemIn (same tree)."""
    out = []
    for item in items:
        if item.get("quality"):
            out.append({"quality": {"id": item["quality"]["id"]}, "allowed": bool(item.get("allowed")), "items": []})
        else:
            children = [{"quality": {"id": c["quality"]["id"]}, "allowed": bool(c.get("allowed")), "items": []} for c in item.get("items") or [] if c.get("quality")]
            out.append({"id": item.get("id"), "name": item.get("name"), "allowed": bool(item.get("allowed")), "items": children})
    return out


def import_profiles(
    db: Session, media_type: str, profiles: list[dict[str, Any]], format_ids: dict[int, int], dry_run: bool = False
) -> tuple[dict[int, int], list[dict[str, Any]]]:
    """App profile id -> Mastarr id. A profile with the same name (Radarr and Mastarr seed the same defaults) takes the
    app's settings, so the user's tuning comes over."""
    from fastapi import HTTPException

    from mastarr.api.v1.qualities import QualityProfileIn, save_profile

    existing = {r.name: r for r in db.query(QualityProfileRow).filter_by(media_type=media_type)}
    all_formats = [r.id for r in db.query(CustomFormatRow.id).filter_by(media_type=media_type)]
    mapping: dict[int, int] = {}
    report = []
    for profile in profiles:
        name = str(profile.get("name") or "").strip()
        row = existing.get(name)
        report.append({"name": name, "action": "replace" if row else "create"})
        if dry_run:
            continue
        scores = {format_ids[i["format"]]: int(i.get("score") or 0) for i in profile.get("formatItems") or [] if i.get("format") in format_ids}
        body = QualityProfileIn.model_validate(
            {
                "name": name,
                "upgrade_allowed": bool(profile.get("upgradeAllowed")),
                "cutoff": int(profile.get("cutoff") or 0),
                "items": _profile_items(profile.get("items") or []),
                "min_format_score": int(profile.get("minFormatScore") or 0),
                "cutoff_format_score": int(profile.get("cutoffFormatScore") or 0),
                "min_upgrade_format_score": int(profile.get("minUpgradeFormatScore") or 1),
                # Every format of the media type, as the profile validator requires; the app's scores where it has them.
                "format_items": [{"format_id": f, "score": scores.get(f, 0)} for f in all_formats],
                "language": (profile.get("language") or {}).get("id") if media_type == "movie" else None,
            }
        )
        try:
            saved = save_profile(db, media_type, body, row)
        except HTTPException as e:
            report[-1] = {"name": name, "action": "error", "message": "; ".join(f.get("message", "") for f in e.detail) if isinstance(e.detail, list) else str(e.detail)}
            continue
        mapping[int(profile["id"])] = saved.id
    return mapping, report


def import_quality_definitions(db: Session, media_type: str, definitions: list[dict[str, Any]]) -> int:
    """QualityDefinitionResource: titles and MB-per-minute sizes for the qualities Mastarr has (ids match per media type).
    Sizes outside Mastarr's slider range are clamped to it."""
    from mastarr import profiles

    lo, hi = profiles.size_limits(media_type)
    rows = {r.quality_id: r for r in db.query(QualityDefinitionRow).filter_by(media_type=media_type)}

    def clamp(value: Any) -> float | None:
        return None if value is None else min(max(float(value), lo), hi)

    changed = 0
    for item in definitions:
        row = rows.get(int((item.get("quality") or {}).get("id", -1)))
        if row is None:
            continue
        row.title = item.get("title") or row.title
        row.min_size, row.max_size, row.preferred_size = clamp(item.get("minSize")), clamp(item.get("maxSize")), clamp(item.get("preferredSize"))
        changed += 1
    db.flush()
    return changed


def import_root_folders(db: Session, media_type: str, roots: list[str], mappings: list[PathMapping], dry_run: bool = False) -> list[dict[str, Any]]:
    ours = {_trim(r.path).lower() for r in db.query(RootFolderRow).filter_by(media_type=media_type)}
    report = []
    for source in roots:
        target = map_path(source, mappings) or source
        reachable = disk.folder_exists(target)
        action = "existing" if _trim(target).lower() in ours else "create" if reachable else "unreachable"
        report.append({"source": source, "target": target, "action": action})
        if dry_run or action != "create":
            continue
        try:
            rootfolders.add(db, target, media_type)
            ours.add(_trim(target).lower())
        except rootfolders.RootFolderError as e:
            report[-1] = {"source": source, "target": target, "action": "error", "message": str(e)}
    return report


def quality_dict(quality: dict[str, Any] | None) -> dict[str, Any] | None:
    """The apps' QualityModel JSON (revision.isRepack) as Mastarr stores it (revision.is_repack)."""
    if not quality or not quality.get("quality"):
        return None
    revision = quality.get("revision") or {}
    q = quality["quality"]
    return {
        "quality": {k: q.get(k) for k in ("id", "name", "source", "resolution", "modifier")},
        "revision": {"version": int(revision.get("version") or 1), "real": int(revision.get("real") or 0), "is_repack": bool(revision.get("isRepack"))},
    }


def snake(key: str) -> str:
    """History data keys: Radarr's "ReleaseGroup"/"releaseGroup" -> Mastarr's "release_group"."""
    return regex.sub(r"(?<!^)(?=[A-Z])", "_", key).lower()
