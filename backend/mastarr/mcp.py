"""Mastarr as an MCP server: Claude (or any Model Context Protocol client) controls Mastarr at `/mcp`.

The Streamable HTTP transport (MCP 2025-06-18), answered with plain JSON: the client POSTs JSON-RPC messages and gets
one JSON reply each; no event stream is offered (GET answers 405), and sessions are stateless (a session id is handed
out at `initialize` and accepted after, but nothing hangs on it). Signed in with Mastarr's API key (Settings > General),
as the `X-Api-Key` header, an `Authorization: Bearer` header or the `apikey` query parameter, and acting as an admin.

Every tool goes through Mastarr's own `/api/v1` routes in-process (httpx's ASGI transport), so validation, path
display (`mastarr.pathview`), events and history are exactly what the UI gets. The curated tools cover the common moves
(find, add, change, search, delete); `api_routes` and `api_request` reach everything else the UI can do.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import regex
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from mastarr import __version__, settings
from mastarr.db import session_scope
from mastarr.settings.sections import GeneralSettings

log = logging.getLogger(__name__)

router = APIRouter()

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MAX_TEXT = 60_000  # characters of a tool result; longer ones are cut with a note
API = "/api/v1"
# routes a tool may not call: the event stream never ends, and signing in or out is the UI's
BLOCKED_PATHS = (
    "/api/v1/events",
    "/api/v1/auth/login",
    "/api/v1/auth/logout",
    "/api/v1/auth/setup",
)

INSTRUCTIONS = """Mastarr runs a home media library (movies and TV): it finds releases on indexers, sends them to the
download client, imports and renames the files, and tracks what's wanted. Titles have a quality profile (None: managed
by hand, never searched automatically), a root folder and a monitored flag.
Start with library_search or lookup to find ids. Prefer the curated tools; use api_routes then api_request for anything
else. Ask the user before deleting titles or files, removing downloads, or changing settings. Paths are shown the way
the user sees them (drive letters such as M:\\)."""


class ToolError(Exception):
    """A tool failed in a way the model should read (a 4xx/5xx from Mastarr, a bad argument)."""


# -- auth --------------------------------------------------------------------------------------------------------------


def _supplied_key(request: Request) -> str | None:
    auth = request.headers.get("Authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip() or None
    return request.headers.get("X-Api-Key") or request.query_params.get("apikey")


def _valid_key(supplied: str) -> bool:
    with session_scope() as db:
        expected = settings.get(db, GeneralSettings).api_key
    return bool(expected) and hmac.compare_digest(supplied, expected)


# -- calling Mastarr's API in-process ----------------------------------------------------------------------------------


def _api_path(path: str) -> str:
    path = "/" + path.strip().lstrip("/")
    if not path.startswith(API + "/") and path != API:
        path = API + path
    if path.startswith(BLOCKED_PATHS):
        raise ToolError(f"{path} can't be called from here.")
    return path


async def call_api(
    app: Any,
    key: str,
    method: str,
    path: str,
    *,
    params: dict[str, Any] | None = None,
    body: Any = None,
) -> Any:
    """One request to Mastarr's own API, as the MCP caller (their API key). Raises ToolError on a 4xx/5xx."""
    clean = {k: v for k, v in (params or {}).items() if v is not None}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://mastarr.mcp", timeout=300
    ) as client:
        response = await client.request(
            method.upper(),
            _api_path(path),
            params=clean,
            json=body if body is not None else None,
            headers={"X-Api-Key": key},
        )
    try:
        data = response.json()
    except ValueError:
        data = response.text
    if response.status_code >= 400:
        detail = data.get("detail", data) if isinstance(data, dict) else data
        raise ToolError(
            f"Mastarr answered {response.status_code}: {json.dumps(detail, default=str)[:4000]}"
        )
    return data if response.status_code != 204 else {"ok": True}


# -- compact shapes ----------------------------------------------------------------------------------------------------


def _movie_brief(m: dict[str, Any]) -> dict[str, Any]:
    file = m.get("movie_file") or {}
    quality = ((file.get("quality") or {}).get("quality") or {}).get("name")
    return {
        "id": m.get("id"),
        "title": m.get("title"),
        "year": m.get("year"),
        "tmdb_id": m.get("tmdb_id"),
        "monitored": m.get("monitored"),
        "has_file": m.get("has_file"),
        "quality": quality,
        "cutoff_unmet": file.get("quality_cutoff_not_met") if file else None,
        "quality_profile": m.get("quality_profile_name"),
        "quality_profile_id": m.get("quality_profile_id"),
        "minimum_availability": m.get("minimum_availability"),
        "size_on_disk": m.get("size_on_disk"),
        "path": m.get("path"),
        "status": m.get("status"),
    }


def _series_brief(s: dict[str, Any]) -> dict[str, Any]:
    stats = s.get("statistics") or {}
    return {
        "id": s.get("id"),
        "title": s.get("title"),
        "year": s.get("year"),
        "tmdb_id": s.get("tmdb_id"),
        "monitored": s.get("monitored"),
        "status": s.get("status"),
        "episodes_on_disk": stats.get("episode_file_count"),
        "episodes": stats.get("episode_count"),
        "size_on_disk": stats.get("size_on_disk"),
        "quality_profile": s.get("quality_profile_name"),
        "quality_profile_id": s.get("quality_profile_id"),
        "path": s.get("path"),
    }


def _haystack(item: dict[str, Any]) -> str:
    return " ".join(
        str(item.get(k) or "") for k in ("title", "original_title", "sort_title")
    ).casefold()


def _matches(item: dict[str, Any], query: str) -> bool:
    """An id, an IMDb id, or every word of the query: a 4-digit word is the year, the rest are whole words of the title."""
    q = query.casefold().strip()
    if not q:
        return True
    if q.isdigit() and q in (str(item.get("tmdb_id")), str(item.get("id"))):
        return True
    if q.startswith("tt") and q == str(item.get("imdb_id") or "").casefold():
        return True
    words = set(regex.findall(r"\w+", _haystack(item)))
    for word in regex.findall(r"\w+", q):
        if len(word) == 4 and word.isdigit() and 1870 < int(word) < 2200:
            if str(item.get("year")) != word and word not in words:
                return False
        elif word not in words and not any(
            w.startswith(word) for w in words if len(word) > 2
        ):
            return False
    return True


def _rank(query: str) -> Callable[[dict[str, Any]], tuple[int, str]]:
    """The whole query inside the title first, then the rest by title."""
    q = query.casefold().strip()
    return lambda item: (
        0 if q and q in _haystack(item) else 1,
        str(item.get("sort_title") or item.get("title") or ""),
    )


def _media(value: Any, *, any_ok: bool = False) -> str:
    v = str(value or ("any" if any_ok else "")).lower()
    v = {
        "movies": "movie",
        "film": "movie",
        "series": "tv",
        "show": "tv",
        "shows": "tv",
    }.get(v, v)
    if v not in (("movie", "tv", "any") if any_ok else ("movie", "tv")):
        raise ToolError(
            "media_type must be 'movie' or 'tv'" + (" (or 'any')" if any_ok else "")
        )
    return v


def _ids(value: Any) -> list[int]:
    if isinstance(value, int):
        return [value]
    if (
        not isinstance(value, list)
        or not value
        or not all(isinstance(i, int) for i in value)
    ):
        raise ToolError("ids must be a non-empty list of numbers")
    return value


# -- tools -------------------------------------------------------------------------------------------------------------

Handler = Callable[[Any, str, dict[str, Any]], Awaitable[Any]]


async def _library_search(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"), any_ok=True)
    query = str(args.get("query") or "")
    show = args.get("filter") or "all"
    limit = max(1, min(200, int(args.get("limit") or 25)))
    out: dict[str, Any] = {}
    if media in ("movie", "any"):
        movies = await call_api(app, key, "GET", "/movie")
        rows = [m for m in movies if _matches(m, query)]
        if show == "missing":
            rows = [m for m in rows if m.get("monitored") and not m.get("has_file")]
        elif show == "unmonitored":
            rows = [m for m in rows if not m.get("monitored")]
        elif show == "no_profile":
            rows = [m for m in rows if m.get("quality_profile_id") is None]
        elif show == "cutoff_unmet":
            rows = [
                m
                for m in rows
                if (m.get("movie_file") or {}).get("quality_cutoff_not_met")
            ]
        rows.sort(key=_rank(query))
        out["movies"] = {
            "total_in_library": len(movies),
            "matched": len(rows),
            "items": [_movie_brief(m) for m in rows[:limit]],
        }
    if media in ("tv", "any"):
        series = await call_api(app, key, "GET", "/series")
        rows = [s for s in series if _matches(s, query)]
        stats = lambda s: s.get("statistics") or {}
        if show == "missing":
            rows = [
                s
                for s in rows
                if s.get("monitored")
                and (stats(s).get("episode_file_count") or 0)
                < (stats(s).get("episode_count") or 0)
            ]
        elif show == "unmonitored":
            rows = [s for s in rows if not s.get("monitored")]
        elif show == "no_profile":
            rows = [s for s in rows if s.get("quality_profile_id") is None]
        rows.sort(key=_rank(query))
        out["series"] = {
            "total_in_library": len(series),
            "matched": len(rows),
            "items": [_series_brief(s) for s in rows[:limit]],
        }
    return out


async def _get_title(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    title_id = int(args["id"])
    if media == "movie":
        movie = await call_api(app, key, "GET", f"/movie/{title_id}")
        return movie
    series = await call_api(app, key, "GET", f"/series/{title_id}")
    if args.get("include_episodes"):
        series["episodes"] = await call_api(
            app, key, "GET", "/episode", params={"series_id": title_id}
        )
    return series


async def _lookup(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    term = str(args.get("term") or "").strip()
    if not term:
        raise ToolError("term is required")
    found, library = await asyncio.gather(
        call_api(
            app,
            key,
            "GET",
            "/movie/lookup" if media == "movie" else "/series/lookup",
            params={"term": term},
        ),
        call_api(app, key, "GET", "/movie" if media == "movie" else "/series"),
    )
    have = {t.get("tmdb_id"): t.get("id") for t in library}
    return [
        {
            "tmdb_id": r.get("tmdb_id"),
            "imdb_id": r.get("imdb_id"),
            "title": r.get("title"),
            "year": r.get("year"),
            "status": r.get("status"),
            "overview": (r.get("overview") or "")[:280] or None,
            "library_id": have.get(r.get("tmdb_id")),
        }
        for r in found[: int(args.get("limit") or 10)]
    ]


async def _options(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    profiles, folders = await asyncio.gather(
        call_api(app, key, "GET", "/qualityprofile", params={"media_type": media}),
        call_api(app, key, "GET", "/rootfolder", params={"media_type": media}),
    )
    return {
        "quality_profiles": [
            {"id": p.get("id"), "name": p.get("name"), "cutoff": p.get("cutoff")}
            for p in profiles
        ],
        "root_folders": [
            {
                "id": f.get("id"),
                "path": f.get("path"),
                "free_space": f.get("free_space"),
                "accessible": f.get("accessible"),
            }
            for f in folders
        ],
    }


async def _add_title(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    body: dict[str, Any] = {
        "tmdb_id": int(args["tmdb_id"]),
        "quality_profile_id": args.get("quality_profile_id"),
        "root_folder_path": args.get("root_folder_path"),
        "monitored": args.get("monitored", True),
    }
    if body["quality_profile_id"] is None or not body["root_folder_path"]:
        options = await _options(app, key, {"media_type": media})
        if body["quality_profile_id"] is None and options["quality_profiles"]:
            body["quality_profile_id"] = options["quality_profiles"][0]["id"]
        if not body["root_folder_path"] and options["root_folders"]:
            body["root_folder_path"] = options["root_folders"][0]["path"]
    search = bool(args.get("search", True))
    if media == "movie":
        if args.get("minimum_availability"):
            body["minimum_availability"] = args["minimum_availability"]
        body["search_for_movie"] = search
        added = await call_api(app, key, "POST", "/movie", body=body)
        return {"added": _movie_brief(added), "searching": search}
    if args.get("monitor"):
        body["monitor"] = args["monitor"]
    body["search_for_missing_episodes"] = search
    added = await call_api(app, key, "POST", "/series", body=body)
    return {"added": _series_brief(added), "searching": search}


async def _edit_titles(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    ids = _ids(args.get("ids"))
    body: dict[str, Any] = {("movie_ids" if media == "movie" else "series_ids"): ids}
    for field in (
        "monitored",
        "quality_profile_id",
        "root_folder_path",
        "minimum_availability",
        "move_files",
    ):
        if args.get(field) is not None:
            body[field] = args[field]
    if args.get("no_quality_profile"):
        body["no_quality_profile"] = True
    if len(body) == 1:
        raise ToolError(
            "Say what to change: monitored, quality_profile_id, no_quality_profile, root_folder_path or minimum_availability"
        )
    return await call_api(
        app,
        key,
        "PUT",
        "/movie/editor" if media == "movie" else "/series/editor",
        body=body,
    )


async def _delete_titles(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    ids = _ids(args.get("ids"))
    body = {
        ("movie_ids" if media == "movie" else "series_ids"): ids,
        "delete_files": bool(args.get("delete_files", False)),
    }
    return await call_api(
        app,
        key,
        "DELETE",
        "/movie/editor" if media == "movie" else "/series/editor",
        body=body,
    )


COMMANDS = {
    ("movie", "search"): "movies_search",
    ("tv", "search"): "episode_search",
    ("movie", "refresh"): "refresh_movie",
    ("tv", "refresh"): "refresh_series",
    ("movie", "rename"): "rename_movie",
    ("tv", "rename"): "rename_series",
    ("movie", "subtitles"): "subtitles_search",
    ("tv", "subtitles"): "subtitles_search",
}


async def _title_action(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    action = str(args.get("action") or "")
    name = COMMANDS.get((media, action))
    if name is None:
        raise ToolError("action must be search, refresh, rename or subtitles")
    ids = _ids(args.get("ids"))
    body: dict[str, Any] = {"name": name}
    if media == "movie":
        body["movie_ids"] = ids
    elif name == "episode_search" and len(ids) == 1:
        body["series_id"] = ids[0]
        if args.get("season_number") is not None:
            body["season_number"] = int(args["season_number"])
    else:
        body["series_ids"] = ids
    return await call_api(app, key, "POST", "/command", body=body)


async def _run_command(app: Any, key: str, args: dict[str, Any]) -> Any:
    body = {k: v for k, v in args.items() if v is not None}
    return await call_api(app, key, "POST", "/command", body=body)


async def _queue(app: Any, key: str, _args: dict[str, Any]) -> Any:
    snapshot = await call_api(app, key, "GET", "/queue")
    keep = (
        "id",
        "title",
        "status",
        "state",
        "progress",
        "size",
        "sizeleft",
        "eta",
        "download_speed",
        "quality",
        "indexer",
        "error",
        "status_messages",
        "movie_id",
        "series_id",
        "media_type",
    )
    snapshot["items"] = [
        {k: v for k, v in item.items() if k in keep}
        for item in snapshot.get("items", [])
    ]
    return snapshot


async def _wanted(app: Any, key: str, args: dict[str, Any]) -> Any:
    media = _media(args.get("media_type"))
    kind = args.get("kind") or "missing"
    if kind not in ("missing", "cutoff"):
        raise ToolError("kind must be missing or cutoff")
    params = {
        "page": int(args.get("page") or 1),
        "page_size": min(200, int(args.get("page_size") or 50)),
    }
    return await call_api(
        app,
        key,
        "GET",
        f"/wanted/{kind}" if media == "movie" else f"/wanted/tv/{kind}",
        params=params,
    )


async def _history(app: Any, key: str, args: dict[str, Any]) -> Any:
    params = {
        "page": int(args.get("page") or 1),
        "page_size": min(100, int(args.get("page_size") or 25)),
    }
    return await call_api(app, key, "GET", "/history", params=params)


async def _status(app: Any, key: str, _args: dict[str, Any]) -> Any:
    system, health, drives, wanted = await asyncio.gather(
        call_api(app, key, "GET", "/dashboard/system"),
        call_api(app, key, "GET", "/system/health"),
        call_api(app, key, "GET", "/dashboard/drives"),
        call_api(app, key, "GET", "/dashboard/wanted"),
    )
    return {"system": system, "health": health, "drives": drives, "wanted": wanted}


async def _calendar(app: Any, key: str, args: dict[str, Any]) -> Any:
    params = {"start": args.get("start"), "end": args.get("end")}
    return await call_api(app, key, "GET", "/calendar", params=params)


async def _api_routes(app: Any, _key: str, args: dict[str, Any]) -> Any:
    """The /api/v1 routes from the OpenAPI document; with `path`, that route's parameters and request body."""
    spec = app.openapi()
    want = str(args.get("filter") or "").casefold()
    path = args.get("path")
    if path:
        full = _api_path(str(path))
        item = spec["paths"].get(full)
        if item is None:
            raise ToolError(f"No route {full}")
        schemas = spec.get("components", {}).get("schemas", {})
        return {
            "path": full,
            "methods": {m: _describe(op, schemas) for m, op in item.items()},
        }
    routes = []
    for p, item in sorted(spec["paths"].items()):
        if not p.startswith(API) or p.startswith(BLOCKED_PATHS):
            continue
        for method, op in item.items():
            line = f"{method.upper()} {p[len(API) :]}"
            summary = (op.get("summary") or "").strip()
            if want and want not in line.casefold() and want not in summary.casefold():
                continue
            routes.append(f"{line} — {summary}" if summary else line)
    return {"base": API, "count": len(routes), "routes": routes}


def _describe(op: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    def resolve(schema: Any, depth: int = 0) -> Any:
        if isinstance(schema, dict):
            ref = schema.get("$ref")
            if ref and depth < 4:
                return resolve(schemas.get(ref.rsplit("/", 1)[-1], {}), depth + 1)
            return {
                k: resolve(v, depth) for k, v in schema.items() if k not in ("title",)
            }
        if isinstance(schema, list):
            return [resolve(v, depth) for v in schema]
        return schema

    body = (
        ((op.get("requestBody") or {}).get("content") or {})
        .get("application/json", {})
        .get("schema")
    )
    return {
        "summary": op.get("summary"),
        "description": (op.get("description") or "")[:600] or None,
        "parameters": [
            {
                "name": p.get("name"),
                "in": p.get("in"),
                "required": p.get("required", False),
                "schema": resolve(p.get("schema")),
            }
            for p in op.get("parameters", [])
        ],
        "body": resolve(body) if body else None,
    }


async def _api_request(app: Any, key: str, args: dict[str, Any]) -> Any:
    method = str(args.get("method") or "GET").upper()
    if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        raise ToolError("method must be GET, POST, PUT, PATCH or DELETE")
    return await call_api(
        app,
        key,
        method,
        str(args.get("path") or ""),
        params=args.get("query") or None,
        body=args.get("body"),
    )


MEDIA = {
    "type": "string",
    "enum": ["movie", "tv"],
    "description": "movie or tv (series)",
}
IDS = {
    "type": "array",
    "items": {"type": "integer"},
    "minItems": 1,
    "description": "Mastarr library ids (from library_search)",
}

TOOLS: list[tuple[dict[str, Any], Handler]] = [
    (
        {
            "name": "library_search",
            "title": "Search the library",
            "description": "Find movies and series already in the library by title words, year, TMDB id or IMDb id, or list a slice of it (missing, unmonitored, no quality profile, below the cutoff). Returns compact rows with library ids.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Words of the title, a year, a TMDB id or an IMDb tt id; empty lists everything",
                    },
                    "media_type": {
                        "type": "string",
                        "enum": ["movie", "tv", "any"],
                        "default": "any",
                    },
                    "filter": {
                        "type": "string",
                        "enum": [
                            "all",
                            "missing",
                            "unmonitored",
                            "no_profile",
                            "cutoff_unmet",
                        ],
                        "default": "all",
                    },
                    "limit": {"type": "integer", "default": 25, "maximum": 200},
                },
            },
            "annotations": {"readOnlyHint": True},
        },
        _library_search,
    ),
    (
        {
            "name": "get_title",
            "title": "Title details",
            "description": "Everything about one library title: files, quality, media info, profile, paths, seasons (and episodes when asked).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "id": {"type": "integer"},
                    "include_episodes": {"type": "boolean", "default": False},
                },
                "required": ["media_type", "id"],
            },
            "annotations": {"readOnlyHint": True},
        },
        _get_title,
    ),
    (
        {
            "name": "lookup",
            "title": "Find a title to add",
            "description": "Search TMDB for movies or series to add (title, 'tmdb:123' or an IMDb id). library_id is set when it's already in the library.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "term": {"type": "string"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["media_type", "term"],
            },
            "annotations": {"readOnlyHint": True, "openWorldHint": True},
        },
        _lookup,
    ),
    (
        {
            "name": "library_options",
            "title": "Quality profiles and root folders",
            "description": "The quality profiles and root folders for movies or TV: the ids and paths add_title and edit_titles take.",
            "inputSchema": {
                "type": "object",
                "properties": {"media_type": MEDIA},
                "required": ["media_type"],
            },
            "annotations": {"readOnlyHint": True},
        },
        _options,
    ),
    (
        {
            "name": "add_title",
            "title": "Add a movie or series",
            "description": "Add a title by TMDB id (from lookup). Without a profile or root folder the first of each is used. search=true starts looking for it right away.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "tmdb_id": {"type": "integer"},
                    "quality_profile_id": {"type": "integer"},
                    "root_folder_path": {"type": "string"},
                    "monitored": {"type": "boolean", "default": True},
                    "search": {"type": "boolean", "default": True},
                    "minimum_availability": {
                        "type": "string",
                        "enum": ["announced", "inCinemas", "released"],
                        "description": "movies only",
                    },
                    "monitor": {
                        "type": "string",
                        "description": "series only: which episodes to monitor (all, future, missing, existing, firstSeason, lastSeason, pilot, none)",
                    },
                },
                "required": ["media_type", "tmdb_id"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "openWorldHint": True,
            },
        },
        _add_title,
    ),
    (
        {
            "name": "edit_titles",
            "title": "Change titles",
            "description": "Change several library titles at once: monitored, quality profile (or none: managed by hand), minimum availability, root folder (move_files moves their folders too).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "ids": IDS,
                    "monitored": {"type": "boolean"},
                    "quality_profile_id": {"type": "integer"},
                    "no_quality_profile": {"type": "boolean"},
                    "minimum_availability": {
                        "type": "string",
                        "enum": ["announced", "inCinemas", "released"],
                    },
                    "root_folder_path": {"type": "string"},
                    "move_files": {"type": "boolean", "default": False},
                },
                "required": ["media_type", "ids"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
            },
        },
        _edit_titles,
    ),
    (
        {
            "name": "title_action",
            "title": "Search, refresh, rename or fetch subtitles",
            "description": "Run a background job on library titles: search (indexers, grabs the best release), refresh (metadata and disk scan), rename (files to the naming format) or subtitles. For one series, season_number limits a search to that season.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "ids": IDS,
                    "action": {
                        "type": "string",
                        "enum": ["search", "refresh", "rename", "subtitles"],
                    },
                    "season_number": {"type": "integer"},
                },
                "required": ["media_type", "ids", "action"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "openWorldHint": True,
            },
        },
        _title_action,
    ),
    (
        {
            "name": "delete_titles",
            "title": "Delete titles",
            "description": "Remove titles from the library; delete_files also deletes their folders (to the Recycle Bin when it's on). Confirm with the user first.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "ids": IDS,
                    "delete_files": {"type": "boolean", "default": False},
                },
                "required": ["media_type", "ids"],
            },
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        },
        _delete_titles,
    ),
    (
        {
            "name": "queue",
            "title": "Download queue",
            "description": "What the download client is doing for Mastarr: each download's status, progress, speed, ETA and any import problem.",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        _queue,
    ),
    (
        {
            "name": "wanted",
            "title": "Wanted",
            "description": "Monitored titles missing from disk (missing) or below their profile's cutoff (cutoff), a page at a time.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "media_type": MEDIA,
                    "kind": {
                        "type": "string",
                        "enum": ["missing", "cutoff"],
                        "default": "missing",
                    },
                    "page": {"type": "integer", "default": 1},
                    "page_size": {"type": "integer", "default": 50},
                },
                "required": ["media_type"],
            },
            "annotations": {"readOnlyHint": True},
        },
        _wanted,
    ),
    (
        {
            "name": "history",
            "title": "History",
            "description": "Recent grabs, imports, failures, deletions and renames, newest first.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "page": {"type": "integer", "default": 1},
                    "page_size": {"type": "integer", "default": 25},
                },
            },
            "annotations": {"readOnlyHint": True},
        },
        _history,
    ),
    (
        {
            "name": "calendar",
            "title": "Calendar",
            "description": "Movie releases and episode air dates between two dates (YYYY-MM-DD).",
            "inputSchema": {
                "type": "object",
                "properties": {"start": {"type": "string"}, "end": {"type": "string"}},
            },
            "annotations": {"readOnlyHint": True},
        },
        _calendar,
    ),
    (
        {
            "name": "status",
            "title": "Mastarr status",
            "description": "Version, uptime, indexers, download client, what's running, health warnings, drive space and Wanted totals.",
            "inputSchema": {"type": "object", "properties": {}},
            "annotations": {"readOnlyHint": True},
        },
        _status,
    ),
    (
        {
            "name": "run_command",
            "title": "Run a command",
            "description": "Queue one of Mastarr's background commands by name (e.g. rss_sync, missing_movies_search, missing_episode_search, cutoff_unmet_episode_search, refresh_movie, refresh_series, rename_movie, rename_series, read_media_info) with its ids.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "movie_ids": {"type": "array", "items": {"type": "integer"}},
                    "series_ids": {"type": "array", "items": {"type": "integer"}},
                    "series_id": {"type": "integer"},
                    "season_number": {"type": "integer"},
                    "episode_ids": {"type": "array", "items": {"type": "integer"}},
                },
                "required": ["name"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": False,
                "openWorldHint": True,
            },
        },
        _run_command,
    ),
    (
        {
            "name": "api_routes",
            "title": "List Mastarr's API",
            "description": "List Mastarr's /api/v1 routes (filter by a word), or with path the parameters and request body of one route, before calling api_request.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "filter": {"type": "string"},
                    "path": {"type": "string", "description": "e.g. /movie/editor"},
                },
            },
            "annotations": {"readOnlyHint": True},
        },
        _api_routes,
    ),
    (
        {
            "name": "api_request",
            "title": "Call Mastarr's API",
            "description": "Call any /api/v1 route as an admin (what the UI can do: settings, indexers, profiles, collections, requests, file management...). Check the route with api_routes first. Ask the user before anything that deletes or changes settings.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "method": {
                        "type": "string",
                        "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                    },
                    "path": {
                        "type": "string",
                        "description": "Route under /api/v1, e.g. /qualityprofile",
                    },
                    "query": {"type": "object", "description": "Query parameters"},
                    "body": {"description": "JSON body"},
                },
                "required": ["method", "path"],
            },
            "annotations": {
                "readOnlyHint": False,
                "destructiveHint": True,
                "openWorldHint": True,
            },
        },
        _api_request,
    ),
]

HANDLERS: dict[str, Handler] = {tool["name"]: handler for tool, handler in TOOLS}


# -- JSON-RPC ----------------------------------------------------------------------------------------------------------


def _result(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _text(value: Any) -> str:
    text = (
        value
        if isinstance(value, str)
        else json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))
    )
    if len(text) > MAX_TEXT:
        text = (
            text[:MAX_TEXT]
            + f"\n… cut at {MAX_TEXT:,} of {len(text):,} characters: narrow the request (a filter, a page, fewer ids)."
        )
    return text


async def _handle(app: Any, key: str, message: dict[str, Any]) -> dict[str, Any] | None:
    msg_id = message.get("id")
    method = message.get("method")
    if not isinstance(method, str):
        return None if msg_id is None else _error(msg_id, -32600, "Invalid request")
    if msg_id is None:  # a notification (initialized, cancelled): nothing to answer
        return None
    params = message.get("params") or {}
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(
            msg_id,
            {
                "protocolVersion": asked
                if asked in PROTOCOL_VERSIONS
                else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {
                    "name": "mastarr",
                    "title": "Mastarr",
                    "version": __version__,
                },
                "instructions": INSTRUCTIONS,
            },
        )
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [tool for tool, _ in TOOLS]})
    if method == "tools/call":
        name = params.get("name")
        handler = HANDLERS.get(name)
        if handler is None:
            return _error(msg_id, -32602, f"Unknown tool: {name}")
        args = params.get("arguments") or {}
        try:
            value = await handler(app, key, args)
            return _result(
                msg_id,
                {"content": [{"type": "text", "text": _text(value)}], "isError": False},
            )
        except (ToolError, KeyError, ValueError, TypeError) as e:
            text = (
                str(e) if isinstance(e, ToolError) else f"Bad arguments for {name}: {e}"
            )
            return _result(
                msg_id, {"content": [{"type": "text", "text": text}], "isError": True}
            )
        except Exception:
            log.exception("MCP tool %s failed", name)
            return _result(
                msg_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": f"{name} failed inside Mastarr; its log has the details.",
                        }
                    ],
                    "isError": True,
                },
            )
    if method in ("resources/list", "resources/templates/list"):
        return _result(
            msg_id,
            {"resources" if method == "resources/list" else "resourceTemplates": []},
        )
    if method == "prompts/list":
        return _result(msg_id, {"prompts": []})
    return _error(msg_id, -32601, f"Method not found: {method}")


@router.api_route("/mcp", methods=["GET", "POST", "DELETE"], include_in_schema=False)
async def mcp_endpoint(request: Request) -> Response:
    key = _supplied_key(request)
    if not key or not await asyncio.to_thread(_valid_key, key):
        return JSONResponse(
            {
                "error": "Mastarr's API key is required (X-Api-Key or Authorization: Bearer)."
            },
            status_code=401,
            headers={"WWW-Authenticate": 'Bearer realm="mastarr"'},
        )
    if request.method == "GET":
        return Response(status_code=405, headers={"Allow": "POST, DELETE"})
    if request.method == "DELETE":
        return Response(status_code=204)
    try:
        payload = await request.json()
    except ValueError:
        return JSONResponse(_error(None, -32700, "Parse error"), status_code=400)
    batch = isinstance(payload, list)
    messages = payload if batch else [payload]
    if not messages or not all(isinstance(m, dict) for m in messages):
        return JSONResponse(_error(None, -32600, "Invalid request"), status_code=400)
    replies = [
        r
        for r in [await _handle(request.app, key, m) for m in messages]
        if r is not None
    ]
    headers: dict[str, str] = {}
    if any(m.get("method") == "initialize" for m in messages):
        headers["Mcp-Session-Id"] = secrets.token_hex(16)
    if not replies:
        return Response(status_code=202, headers=headers)
    return JSONResponse(replies if batch else replies[0], headers=headers)
