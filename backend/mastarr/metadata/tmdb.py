"""TMDB v3 client.

Ported from Seerr server/api/themoviedb/index.ts and server/api/externalapi.ts: the same endpoints,
append_to_response lists, cache lifetimes (5 minutes by default, 12 hours for movie/TV details, 7 days for
certification lists) and rate limit (at most 20 requests in flight, 50 per second). Unlike Seerr, which ships its
own key, the key is the user's: a v3 API key goes in the `api_key` query parameter, a v4 read access token in an
`Authorization: Bearer` header (spec: detect which).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import OrderedDict
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.httpclient import SharedClient
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

BASE_URL = "https://api.themoviedb.org/3"
TIMEOUT = 20.0
DEFAULT_TTL = 300
LIST_TTL = 3600  # Discover's listings (popular, upcoming, trending): they change slowly, and Discover is built ahead
DETAILS_TTL = 43200
CERTIFICATIONS_TTL = 604800
MAX_IN_FLIGHT = 20
MAX_RPS = 50
CACHE_ENTRIES = 2000
# Mastarr's addition: a series' full details are ~400 KB of JSON (1.4 MB once parsed), so a library refresh could keep
# hundreds of MB around for 12 hours. The cache holds raw JSON up to this many bytes, least recently used out first.
CACHE_BYTES = 16 * 1024 * 1024

MOVIE_APPEND = "credits,external_ids,videos,keywords,release_dates,alternative_titles"
TV_APPEND = "aggregate_credits,credits,external_ids,keywords,videos,content_ratings,alternative_titles"
# Similar (`metadata.similar`, when its button is pressed): the title with its recommendations and similar titles
SIMILAR_APPEND = "keywords,recommendations,similar"
# Lookups only need what ratings, certification and release dates come from, and keywords for Similar
# (`metadata.similar`).
MOVIE_LOOKUP_APPEND = "external_ids,release_dates,videos,keywords"
TV_LOOKUP_APPEND = "external_ids,content_ratings,videos,keywords"

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class TmdbError(Exception):
    pass


class TmdbAuthError(TmdbError):
    pass


class TmdbNotFoundError(TmdbError):
    pass


def key_type(key: str) -> str:
    """"v4" for a read access token (a JWT, eyJ... with two dots), "v3" for the 32-character API key."""
    key = key.strip()
    return "v4" if key.count(".") == 2 and key.startswith("eyJ") else "v3"


class _RateLimiter:
    """axios-rate-limit's behaviour: at most `max_rps` request starts per rolling second, `max_in_flight` at once."""

    def __init__(self, max_rps: int, max_in_flight: int) -> None:
        self.max_rps = max_rps
        self._starts: list[float] = []
        self._lock = asyncio.Lock()
        self._in_flight = asyncio.Semaphore(max_in_flight)

    async def __aenter__(self) -> None:
        await self._in_flight.acquire()
        async with self._lock:
            while True:
                now = time.monotonic()
                self._starts = [t for t in self._starts if now - t < 1.0]
                if len(self._starts) < self.max_rps:
                    self._starts.append(now)
                    return
                await asyncio.sleep(1.0 - (now - self._starts[0]))

    async def __aexit__(self, *exc: object) -> None:
        self._in_flight.release()


class _TtlCache:
    """Responses kept as their raw JSON: a third of the parsed size, and every hit is parsed into its own copy, so a
    caller changing what it got (adding air times to a season's episodes) can't change what the next one gets."""

    SWEEP_EVERY = 256

    def __init__(self, max_entries: int, max_bytes: int) -> None:
        self._data: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.size = 0
        self._sets = 0

    def _pop(self, key: str) -> None:
        item = self._data.pop(key, None)
        if item is not None:
            self.size -= len(item[1])

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        expires, raw = item
        if time.monotonic() >= expires:
            self._pop(key)
            return None
        self._data.move_to_end(key)
        return json.loads(raw)

    def set(self, key: str, raw: bytes, ttl: int) -> None:
        if len(raw) > self.max_bytes:
            return
        self._pop(key)
        self._data[key] = (time.monotonic() + ttl, raw)
        self.size += len(raw)
        while len(self._data) > self.max_entries or self.size > self.max_bytes:
            self._pop(next(iter(self._data)))
        self._sets += 1
        if self._sets % self.SWEEP_EVERY == 0:
            now = time.monotonic()
            for expired in [k for k, (expires, _) in self._data.items() if now >= expires]:
                self._pop(expired)

    def clear(self) -> None:
        self._data.clear()
        self.size = 0


_cache = _TtlCache(CACHE_ENTRIES, CACHE_BYTES)
_limiter: _RateLimiter | None = None
_clients = SharedClient(lambda: httpx.AsyncClient(timeout=TIMEOUT, **({"transport": transport} if transport is not None else {"verify": ssl_context()})))


def clear_cache() -> None:
    _cache.clear()


def _rate_limiter() -> _RateLimiter:
    # Created lazily so it binds to the running event loop.
    global _limiter
    if _limiter is None:
        _limiter = _RateLimiter(MAX_RPS, MAX_IN_FLIGHT)
    return _limiter


def reset_rate_limiter() -> None:
    global _limiter
    _limiter = None


class Tmdb:
    def __init__(self, api_key: str, language: str = "en", region: str = "US") -> None:
        if not api_key.strip():
            raise TmdbAuthError("No TMDB API key is configured. Set TMDB_API_KEY or add one in Settings > Metadata.")
        self.api_key = api_key.strip()
        self.key_type = key_type(self.api_key)
        self.language = language or "en"
        self.region = region or "US"

    # -- plumbing (ExternalAPI.get) --

    async def get(self, endpoint: str, params: dict[str, Any] | None = None, ttl: int = DEFAULT_TTL) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        cache_key = f"{self.key_type}:{endpoint}{json.dumps(params, sort_keys=True)}"
        if (cached := _cache.get(cache_key)) is not None:
            return cached
        headers = {"Accept": "application/json", "User-Agent": f"Mastarr/{__version__}"}
        query = dict(params)
        if self.key_type == "v4":
            headers["Authorization"] = f"Bearer {self.api_key}"
        else:
            query["api_key"] = self.api_key
        for attempt in range(3):
            try:
                async with _rate_limiter():
                    response = await _clients.get(transport).get(BASE_URL + endpoint, params=query, headers=headers)
            except httpx.HTTPError as e:
                # Never include the URL: it carries the v3 key.
                raise TmdbError(f"Can't reach TMDB ({type(e).__name__})") from e
            if response.status_code == 429 and attempt < 2:
                await asyncio.sleep(min(float(response.headers.get("retry-after") or 1), 10.0))
                continue
            break
        if response.status_code == 401:
            raise TmdbAuthError("TMDB rejected the API key")
        if response.status_code == 404:
            raise TmdbNotFoundError(f"TMDB has nothing at {endpoint}")
        if response.status_code >= 400:
            raise TmdbError(f"TMDB returned HTTP {response.status_code} for {endpoint}")
        try:
            data = response.json()
        except ValueError as e:
            raise TmdbError("TMDB returned something that isn't JSON") from e
        if ttl:
            _cache.set(cache_key, response.content, ttl)
        return data

    # -- search --

    async def search_movies(self, query: str, page: int = 1, year: int | None = None) -> dict[str, Any]:
        params = {"query": query, "page": page, "include_adult": "false", "language": self.language, "primary_release_year": year}
        return await self.get("/search/movie", params)

    async def search_tv(self, query: str, page: int = 1, year: int | None = None) -> dict[str, Any]:
        params = {"query": query, "page": page, "include_adult": "false", "language": self.language, "first_air_date_year": year}
        return await self.get("/search/tv", params)

    async def find(self, external_id: str, source: str) -> dict[str, Any]:
        """/find: source is imdb_id or tvdb_id."""
        return await self.get(f"/find/{external_id}", {"external_source": source, "language": self.language})

    # -- details --

    async def movie(self, tmdb_id: int, append: str = MOVIE_APPEND) -> dict[str, Any]:
        params = {"language": self.language, "append_to_response": append, "include_video_language": f"{self.language},en,null"}
        return await self.get(f"/movie/{tmdb_id}", params, DETAILS_TTL)

    async def tv(self, tmdb_id: int, append: str = TV_APPEND) -> dict[str, Any]:
        params = {"language": self.language, "append_to_response": append, "include_video_language": f"{self.language},en,null"}
        return await self.get(f"/tv/{tmdb_id}", params, DETAILS_TTL)

    async def related(self, media_type: str, tmdb_id: int) -> dict[str, Any]:
        """A title with its keywords, TMDB's recommendations and similar titles, for Similar: never cached."""
        return await self.get(f"/{media_type}/{tmdb_id}", {"language": self.language, "append_to_response": SIMILAR_APPEND}, ttl=0)

    async def tv_season(self, tmdb_id: int, season_number: int) -> dict[str, Any]:
        return await self.get(f"/tv/{tmdb_id}/season/{season_number}", {"language": self.language, "append_to_response": "external_ids"})

    # -- discover, trending, upcoming (Discover rows in phase 12) --

    async def discover(self, media_type: str, page: int = 1, **filters: Any) -> dict[str, Any]:
        params = {"page": page, "language": self.language, "include_adult": "false", **filters}
        if media_type == "movie":
            params.setdefault("region", self.region)
        return await self.get(f"/discover/{media_type}", params, LIST_TTL)

    async def trending(self, media_type: str = "all", window: str = "day", page: int = 1) -> dict[str, Any]:
        return await self.get(f"/trending/{media_type}/{window}", {"page": page, "language": self.language}, LIST_TTL)

    async def collection(self, collection_id: int) -> dict[str, Any]:
        """/collection/{id}: the collection and its movies (parts). Mastarr's Collections page."""
        return await self.get(f"/collection/{collection_id}", {"language": self.language}, DETAILS_TTL)

    # -- people and studios (Mastarr's people pages; Radarr's TMDb Person and Company lists) --

    async def search_people(self, query: str, page: int = 1) -> dict[str, Any]:
        return await self.get("/search/person", {"query": query, "page": page, "include_adult": "false", "language": self.language})

    async def search_companies(self, query: str, page: int = 1) -> dict[str, Any]:
        return await self.get("/search/company", {"query": query, "page": page})

    async def person(self, person_id: int) -> dict[str, Any]:
        """/person/{id} with every movie and series credit and the IMDb id."""
        params = {"language": self.language, "append_to_response": "combined_credits,external_ids"}
        return await self.get(f"/person/{person_id}", params, DETAILS_TTL)

    async def company(self, company_id: int) -> dict[str, Any]:
        return await self.get(f"/company/{company_id}", {}, DETAILS_TTL)

    async def genres(self, media_type: str) -> list[dict[str, Any]]:
        return (await self.get(f"/genre/{media_type}/list", {"language": self.language}, DETAILS_TTL)).get("genres", [])

    async def certifications(self, media_type: str) -> dict[str, list[dict[str, Any]]]:
        """/certification/{movie,tv}/list: country -> [{certification, meaning, order}]."""
        return (await self.get(f"/certification/{media_type}/list", {}, CERTIFICATIONS_TTL)).get("certifications", {})

    async def configuration(self) -> dict[str, Any]:
        """Cheap authenticated call, used to test the key."""
        return await self.get("/configuration", {}, 0)
