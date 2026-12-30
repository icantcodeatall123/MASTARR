"""Import lists (Mastarr's addition, after Radarr's Trakt import lists and Seerr's watchlist sync): Trakt, Letterboxd,
TMDB, MDBList and Simkl lists and watchlists become requests, and an IMDb list's export file once.

Each list in Settings > Requests is read on the "import_lists" schedule and goes through the watchlist pipeline
(requests/watchlist.process): every title once per list until it's reset, made as the chosen user, judged by the chosen
user's content rules and quotas, skipped when it's already in the library, requested or available.

- Trakt: its API (https://trakt.docs.apiary.io) with an app's client ID (Settings > Requests); public lists and
  watchlists need no sign-in. Items carry TMDB ids (else IMDb or TVDB ids, looked up on TMDB).
- Letterboxd has no public API: its list and watchlist pages are read like a browser would, a page at a time, and each
  film's TMDB id comes from its film page (`data-tmdb-id`), remembered in the cache folder so a film is looked up once.
- TMDB lists (themoviedb.org/list/<id>) through the TMDB key in Settings > Metadata, a page of 20 at a time.
- MDBList lists (mdblist.com/lists/<user>/<list>): their public JSON, TMDB ids included; no key.
- Simkl (after Mediarium): the connected account's lists (plan to watch, watching, completed, on hold, dropped) through
  its API, connected with a PIN like a TV app (Settings: the app's Client ID, then simkl.com/pin).
- IMDb answers apps with a bot check, so its lists can't be read on a schedule: an export (the list's Export, a CSV)
  is read once instead (`imdb_csv`), and MDBList or Trakt can follow an IMDb list for a sync.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
from dataclasses import dataclass
from html import unescape
from typing import Any

import httpx
import regex

from mastarr import __version__, settings
from mastarr.core.config import get_env
from mastarr.core.tls import ssl_context
from mastarr.indexers.base import db_call
from mastarr.plex.watchlist import WatchlistItem
from mastarr.scheduler import scheduler
from mastarr.settings.sections import ImportList, RequestSettings

log = logging.getLogger(__name__)

TASK = "import_lists_sync"
TRAKT_API = "https://api.trakt.tv"
LETTERBOXD = "https://letterboxd.com"
MDBLIST = "https://mdblist.com"
SIMKL_API = "https://api.simkl.com"
SIMKL_STATUSES = ("plantowatch", "watching", "completed", "hold", "dropped")
MAX_PAGES = 60  # a Letterboxd page holds 28 to 100 films; Trakt pages are asked for 100 at a time
PREVIEW = 8  # films looked up when checking an address
LETTERBOXD_DELAY = 0.4  # seconds between Letterboxd pages (it's read like a person would)
USER_AGENT = f"Mozilla/5.0 (compatible; Mastarr/{__version__}; self-hosted)"

# Tests replace these.
transport: httpx.AsyncBaseTransport | None = None
sleep = asyncio.sleep


class ListError(Exception):
    pass


@dataclass(frozen=True)
class ListSource:
    site: str  # trakt | letterboxd | tmdb | mdblist | simkl
    user: str = ""  # Simkl: movies | shows | anime, "" for all three
    slug: str = ""  # a list's slug (Trakt: or its id; TMDB: its id; Simkl: the status), "" for a watchlist
    official: bool = False  # Trakt's /lists/<id> (a list with no user in its address)

    @property
    def watchlist(self) -> bool:
        return not self.slug

    def describe(self) -> str:
        if self.site == "tmdb":
            return f"TMDB list {self.slug}"
        if self.site == "mdblist":
            return f"{self.user}'s MDBList list {self.slug}"
        if self.site == "simkl":
            status = {"plantowatch": "plan to watch", "hold": "on hold"}.get(self.slug, self.slug)
            return f"Simkl {status}" + (f" ({self.user})" if self.user else "")
        site = "Trakt" if self.site == "trakt" else "Letterboxd"
        if self.official:
            return f"Trakt list {self.slug}"
        return f"{self.user}'s {site} watchlist" if self.watchlist else f"{self.user}'s {site} list {self.slug}"


_TRAKT_USER = regex.compile(r"^(?:https?://)?(?:www\.|app\.)?trakt\.tv/users/([^/?#]+)/(watchlist|lists/([^/?#]+))", regex.IGNORECASE)
_TRAKT_OFFICIAL = regex.compile(r"^(?:https?://)?(?:www\.|app\.)?trakt\.tv/lists/([^/?#]+)", regex.IGNORECASE)
_LETTERBOXD = regex.compile(r"^(?:https?://)?(?:www\.)?letterboxd\.com/([^/?#]+)/(watchlist|list/([^/?#]+))", regex.IGNORECASE)
_TMDB_LIST = regex.compile(r"^(?:https?://)?(?:www\.)?themoviedb\.org/list/(\d+)", regex.IGNORECASE)
_MDBLIST = regex.compile(r"^(?:https?://)?(?:www\.)?mdblist\.com/lists/([^/?#]+)/([^/?#]+)", regex.IGNORECASE)
_SIMKL = regex.compile(r"^(?:https?://)?(?:www\.)?simkl\.com/(?:[^?#]*/)?(movies|tv|shows|anime)/(plantowatch|watching|completed|hold|dropped)\b", regex.IGNORECASE)
_SIMKL_SHORT = regex.compile(r"^simkl:(?:(movies|shows|anime):)?(plantowatch|watching|completed|hold|dropped)$", regex.IGNORECASE)
_IMDB = regex.compile(r"^(?:https?://)?(?:www\.|m\.)?imdb\.com/", regex.IGNORECASE)


def parse_url(url: str) -> ListSource:
    """What a list's address points at: a Trakt, Letterboxd, TMDB, MDBList or Simkl list or watchlist."""
    text = url.strip()
    if match := _TMDB_LIST.match(text):
        return ListSource("tmdb", slug=match.group(1))
    if match := _MDBLIST.match(text):
        return ListSource("mdblist", match.group(1), match.group(2))
    if match := _SIMKL.match(text) or _SIMKL_SHORT.match(text):
        kind = (match.group(1) or "").lower()
        return ListSource("simkl", "shows" if kind == "tv" else kind, match.group(2).lower())
    if _IMDB.match(text):
        raise ListError("IMDb doesn't let apps read its lists. Export the list from IMDb and upload the file here, or follow it on MDBList or Trakt and use that address")
    if match := _TRAKT_USER.match(text):
        return ListSource("trakt", match.group(1), match.group(3) or "")
    if match := _TRAKT_OFFICIAL.match(text):
        return ListSource("trakt", "", match.group(1), official=True)
    if match := _LETTERBOXD.match(text):
        return ListSource("letterboxd", match.group(1).lower(), (match.group(3) or "").lower())
    raise ListError("Give the address of a Trakt, Letterboxd, TMDB, MDBList or Simkl list, e.g. https://letterboxd.com/you/watchlist/")


def _client(headers: dict[str, str]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, verify=ssl_context(), timeout=25.0, follow_redirects=True, headers=headers)


# -- Trakt -------------------------------------------------------------------------------------------------------------


def _trakt_item(entry: dict[str, Any]) -> WatchlistItem | None:
    kind = entry.get("type")
    if kind not in ("movie", "show"):
        return None  # seasons, episodes and people on a list aren't titles to request
    title = entry.get(kind) or {}
    ids = title.get("ids") or {}
    media_type = "movie" if kind == "movie" else "tv"
    name = str(title.get("title") or "")
    if title.get("year"):
        name = f"{name} ({title['year']})"
    return WatchlistItem(
        key=f"trakt:{kind}:{ids.get('trakt') or ids.get('slug') or name}",
        media_type=media_type,
        title=name,
        tmdb_id=int(ids["tmdb"]) if ids.get("tmdb") else None,
        tvdb_id=int(ids["tvdb"]) if ids.get("tvdb") else None,
        imdb_id=ids.get("imdb") or None,
    )


async def trakt_items(source: ListSource, client_id: str) -> list[WatchlistItem]:
    if not client_id:
        raise ListError("Trakt needs an API key: add your Trakt app's Client ID in Settings › Requests")
    if source.official:
        path = f"/lists/{source.slug}/items/movie,show"
    elif source.watchlist:
        path = f"/users/{source.user}/watchlist/movie,show"
    else:
        path = f"/users/{source.user}/lists/{source.slug}/items/movie,show"
    headers = {"trakt-api-version": "2", "trakt-api-key": client_id, "Content-Type": "application/json", "User-Agent": f"Mastarr/{__version__}"}
    items: list[WatchlistItem] = []
    async with _client(headers) as client:
        for page in range(1, MAX_PAGES + 1):
            try:
                response = await client.get(TRAKT_API + path, params={"page": page, "limit": 100})
            except httpx.HTTPError as e:
                raise ListError(f"Trakt couldn't be reached: {type(e).__name__}") from e
            if response.status_code in (401, 403):
                raise ListError("Trakt refused the API key (Settings › Requests › Trakt Client ID), or the list is private")
            if response.status_code == 404:
                raise ListError(f"Trakt has no {source.describe()} (or it's private)")
            if response.status_code == 429:
                raise ListError("Trakt is limiting requests; Mastarr will try again later")
            if response.status_code != 200:
                raise ListError(f"Trakt answered {response.status_code}")
            items += [i for i in (_trakt_item(e) for e in response.json()) if i is not None]
            pages = int(response.headers.get("X-Pagination-Page-Count") or 1)
            if page >= pages:
                break
    return items


# -- Letterboxd -------------------------------------------------------------------------------------------------------

_GRID = regex.compile(r'<ul[^>]*class="[^"]*\b(?:poster-list|grid)\b[^"]*"[^>]*>(.*?)</ul>', regex.DOTALL)
_SLUG = regex.compile(r'data-(?:item|film)-slug="([^"]+)"')
_NAME = regex.compile(r'data-item-slug="([^"]+)"[^>]*?data-item-name="([^"]*)"|data-item-name="([^"]*)"[^>]*?data-item-slug="([^"]+)"')
_NEXT = regex.compile(r'<a class="next" href="([^"]+)"')
_TMDB = regex.compile(r'data-tmdb-type="(movie|tv)"\s+data-tmdb-id="(\d+)"|data-tmdb-id="(\d+)"\s+data-tmdb-type="(movie|tv)"')
_TMDB_LINK = regex.compile(r"themoviedb\.org/(movie|tv)/(\d+)")


def letterboxd_page(html: str) -> tuple[list[tuple[str, str]], str | None]:
    """The films on a list or watchlist page as (slug, name), and the next page's path."""
    grid = _GRID.search(html)
    part = grid.group(1) if grid else html
    names: dict[str, str] = {}
    for m in _NAME.finditer(part):
        slug, name = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        names[slug] = unescape(name)
    films = []
    for slug in dict.fromkeys(_SLUG.findall(part)):
        films.append((slug, names.get(slug, slug.replace("-", " ").title())))
    following = _NEXT.search(html)
    return films, following.group(1) if following else None


def letterboxd_film(html: str) -> tuple[str, int] | None:
    """A film page's (media type, TMDB id)."""
    if m := _TMDB.search(html):
        kind, tmdb = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        return ("tv" if kind == "tv" else "movie"), int(tmdb)
    if m := _TMDB_LINK.search(html):
        return ("tv" if m.group(1) == "tv" else "movie"), int(m.group(2))
    return None


def _film_cache_path() -> Any:
    return get_env().cache_dir / "letterboxd-films.json"


def _load_film_cache() -> dict[str, list[Any]]:
    try:
        return json.loads(_film_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_film_cache(cache: dict[str, list[Any]]) -> None:
    path = _film_cache_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache), encoding="utf-8")
    except OSError as e:
        log.debug("Couldn't save the Letterboxd film cache: %s", e)


async def letterboxd_items(source: ListSource, resolve: int | None = None) -> list[WatchlistItem]:
    """The films on a list or watchlist. `resolve` limits how many film pages are read for TMDB ids (a check of a
    list's address shows the first few; the sync reads them all)."""
    path = f"/{source.user}/watchlist/" if source.watchlist else f"/{source.user}/list/{source.slug}/"
    films: list[tuple[str, str]] = []
    async with _client({"User-Agent": USER_AGENT, "Accept": "text/html"}) as client:
        for page in range(1, MAX_PAGES + 1):
            try:
                response = await client.get(LETTERBOXD + path)
            except httpx.HTTPError as e:
                raise ListError(f"Letterboxd couldn't be reached: {type(e).__name__}") from e
            if response.status_code == 404:
                raise ListError(f"Letterboxd has no {source.describe()} (or it's private)")
            if response.status_code != 200:
                raise ListError(f"Letterboxd answered {response.status_code}")
            found, following = letterboxd_page(response.text)
            films += found
            if not following or page == MAX_PAGES:
                break
            path = following
            await sleep(LETTERBOXD_DELAY)
        cache = await asyncio.to_thread(_load_film_cache)
        missing = [slug for slug, _ in films if slug not in cache]
        if resolve is not None:
            missing = [slug for slug, _ in films[:resolve] if slug not in cache]
        for slug in missing:
            try:
                response = await client.get(f"{LETTERBOXD}/film/{slug}/")
            except httpx.HTTPError as e:
                log.debug("Letterboxd film %s: %s", slug, e)
                continue
            found_film = letterboxd_film(response.text) if response.status_code == 200 else None
            if found_film is not None:
                cache[slug] = list(found_film)
            await sleep(LETTERBOXD_DELAY)
        if missing:
            await asyncio.to_thread(_save_film_cache, cache)
    items = []
    for slug, name in films:
        if slug in cache:
            media_type, tmdb_id = cache[slug]
            items.append(WatchlistItem(key=f"letterboxd:{slug}", media_type=media_type, title=name, tmdb_id=int(tmdb_id)))
        elif resolve is not None:
            items.append(WatchlistItem(key=f"letterboxd:{slug}", media_type="movie", title=name))
    return items


# -- TMDB --------------------------------------------------------------------------------------------------------------


async def tmdb_items(source: ListSource) -> list[WatchlistItem]:
    from mastarr.metadata import service as metadata_service
    from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError

    tmdb = await metadata_service.client()
    items: list[WatchlistItem] = []
    for page in range(1, MAX_PAGES + 1):
        try:
            data = await tmdb.get(f"/list/{source.slug}", {"page": page}, ttl=600)
        except TmdbNotFoundError as e:
            raise ListError(f"TMDB has no {source.describe()} (or it's private)") from e
        except TmdbError as e:
            raise ListError(f"TMDB: {e}") from e
        for entry in data.get("items") or []:
            kind = entry.get("media_type") or "movie"
            if kind not in ("movie", "tv") or not entry.get("id"):
                continue
            name = entry.get("title") or entry.get("name") or ""
            year = (entry.get("release_date") or entry.get("first_air_date") or "")[:4]
            items.append(WatchlistItem(key=f"tmdb:{kind}:{entry['id']}", media_type=kind, title=f"{name} ({year})" if year else name, tmdb_id=int(entry["id"])))
        if page >= int(data.get("total_pages") or 1):
            break
    return items


# -- MDBList -----------------------------------------------------------------------------------------------------------


async def mdblist_items(source: ListSource) -> list[WatchlistItem]:
    async with _client({"User-Agent": f"Mastarr/{__version__}", "Accept": "application/json"}) as client:
        try:
            response = await client.get(f"{MDBLIST}/lists/{source.user}/{source.slug}/json")
        except httpx.HTTPError as e:
            raise ListError(f"MDBList couldn't be reached: {type(e).__name__}") from e
    if response.status_code == 404:
        raise ListError(f"MDBList has no {source.describe()} (or it's private)")
    if response.status_code != 200:
        raise ListError(f"MDBList answered {response.status_code}")
    try:
        entries = response.json()
    except ValueError as e:
        raise ListError("MDBList didn't send a list") from e
    if isinstance(entries, dict):  # an error, e.g. {"error": "List not found"}
        raise ListError(f"MDBList: {entries.get('error') or 'no list'}")
    items = []
    for entry in entries:
        media_type = "tv" if entry.get("mediatype") == "show" else "movie"
        name = str(entry.get("title") or "")
        year = entry.get("release_year")
        items.append(
            WatchlistItem(
                key=f"mdblist:{media_type}:{entry.get('id') or entry.get('imdb_id') or name}",
                media_type=media_type,
                title=f"{name} ({year})" if year else name,
                tmdb_id=int(entry["id"]) if entry.get("id") else None,
                tvdb_id=int(entry["tvdbid"]) if entry.get("tvdbid") else None,
                imdb_id=entry.get("imdb_id") or None,
            )
        )
    return items


# -- Simkl -------------------------------------------------------------------------------------------------------------


def _simkl_headers(client_id: str, token: str | None = None) -> dict[str, str]:
    headers = {"simkl-api-key": client_id, "Content-Type": "application/json", "User-Agent": f"Mastarr/{__version__}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


async def simkl_pin(client_id: str) -> dict[str, Any]:
    """Start connecting Simkl: a code to type in at simkl.com/pin (Simkl's PIN sign-in for devices)."""
    if not client_id:
        raise ListError("Add your Simkl app's Client ID first (simkl.com/settings/developer)")
    async with _client(_simkl_headers(client_id)) as client:
        try:
            response = await client.get(f"{SIMKL_API}/oauth/pin", params={"client_id": client_id})
        except httpx.HTTPError as e:
            raise ListError(f"Simkl couldn't be reached: {type(e).__name__}") from e
    data = response.json() if response.status_code == 200 else {}
    if not data.get("user_code"):
        raise ListError("Simkl refused the Client ID")
    return {"user_code": data["user_code"], "verification_url": data.get("verification_url") or "https://simkl.com/pin/", "expires_in": int(data.get("expires_in") or 900), "interval": int(data.get("interval") or 5)}


async def simkl_token(client_id: str, user_code: str) -> str | None:
    """The account's token once the code was entered at simkl.com/pin, else None (still waiting)."""
    async with _client(_simkl_headers(client_id)) as client:
        try:
            response = await client.get(f"{SIMKL_API}/oauth/pin/{user_code}", params={"client_id": client_id})
        except httpx.HTTPError as e:
            raise ListError(f"Simkl couldn't be reached: {type(e).__name__}") from e
    data = response.json() if response.status_code == 200 else {}
    return str(data["access_token"]) if data.get("result") == "OK" and data.get("access_token") else None


async def simkl_items(source: ListSource, client_id: str, token: str) -> list[WatchlistItem]:
    if not client_id or not token:
        raise ListError("Connect Simkl first (Following › Lists)")
    kinds = [source.user] if source.user else ["movies", "shows", "anime"]
    items: list[WatchlistItem] = []
    async with _client(_simkl_headers(client_id, token)) as client:
        for kind in kinds:
            try:
                response = await client.get(f"{SIMKL_API}/sync/all-items/{kind}/{source.slug}")
            except httpx.HTTPError as e:
                raise ListError(f"Simkl couldn't be reached: {type(e).__name__}") from e
            if response.status_code in (401, 403):
                raise ListError("Simkl refused the connection; connect it again")
            if response.status_code != 200:
                raise ListError(f"Simkl answered {response.status_code}")
            data = response.json() if response.content else None
            for entry in (data or {}).get(kind) or []:
                title = entry.get("movie") or entry.get("show") or {}
                ids = title.get("ids") or {}
                media_type = "movie" if kind == "movies" or (kind == "anime" and entry.get("anime_type") == "movie") else "tv"
                name = str(title.get("title") or "")
                if title.get("year"):
                    name = f"{name} ({title['year']})"
                tmdb = ids.get("tmdb")
                items.append(
                    WatchlistItem(
                        key=f"simkl:{ids.get('simkl') or name}",
                        media_type=media_type,
                        title=name,
                        tmdb_id=int(tmdb) if tmdb and str(tmdb).isdigit() else None,
                        tvdb_id=int(ids["tvdb"]) if str(ids.get("tvdb") or "").isdigit() else None,
                        imdb_id=ids.get("imdb") or None,
                    )
                )
    return items


# -- IMDb exports ------------------------------------------------------------------------------------------------------

_IMDB_SERIES = {"tv series", "tv mini series", "tvseries", "tvminiseries", "tv miniseries"}


def imdb_csv(text: str) -> list[WatchlistItem]:
    """An IMDb list or watchlist export (Const, Title, Title Type, Year, ...): its titles, by IMDb id. Episodes and
    games are left out."""
    rows = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not rows.fieldnames or "Const" not in rows.fieldnames:
        raise ListError("That isn't an IMDb export: it needs IMDb's Const column")
    items = []
    for row in rows:
        imdb_id = (row.get("Const") or "").strip()
        kind = (row.get("Title Type") or row.get("Title type") or "movie").strip().lower()
        if not imdb_id.startswith("tt") or kind in ("tv episode", "tvepisode", "video game", "videogame", "podcast episode"):
            continue
        name = (row.get("Title") or imdb_id).strip()
        year = (row.get("Year") or "").strip()
        media_type = "tv" if kind in _IMDB_SERIES else "movie"
        items.append(WatchlistItem(key=f"imdb:{imdb_id}", media_type=media_type, title=f"{name} ({year})" if year else name, imdb_id=imdb_id))
    return items


# -- the sync ----------------------------------------------------------------------------------------------------------


async def read(url: str, client_id: str, preview: bool = False, simkl: tuple[str, str] = ("", "")) -> tuple[ListSource, list[WatchlistItem]]:
    """A list's titles. `preview` (checking an address): Letterboxd's film pages are read for the first few only.
    `client_id` is Trakt's; `simkl` the Simkl app's Client ID and the connected account's token."""
    source = parse_url(url)
    if source.site == "trakt":
        items = await trakt_items(source, client_id)
    elif source.site == "tmdb":
        items = await tmdb_items(source)
    elif source.site == "mdblist":
        items = await mdblist_items(source)
    elif source.site == "simkl":
        items = await simkl_items(source, *simkl)
    else:
        items = await letterboxd_items(source, PREVIEW if preview else None)
    return source, items


async def sync_list(entry: ImportList, client_id: str, simkl: tuple[str, str] = ("", "")) -> dict[str, Any]:
    from mastarr.requests import watchlist

    owner = f"list:{entry.id}"
    try:
        _source, items = await read(entry.url, client_id, simkl=simkl)
    except ListError as e:
        log.warning("Import list %s failed: %s", entry.name or entry.url, e)
        await db_call(lambda db, msg=str(e): watchlist.note(db, owner, msg))
        return {}
    counts = await watchlist.process(owner, entry.user_id or 0, entry.rules_user_id, items, "list")
    await db_call(lambda db: watchlist.note(db, owner, None, {"items": len(items), **counts}))
    return counts


async def sync() -> None:
    """The "import_lists_sync" task: every enabled list that has a user to request as."""
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    for entry in config.import_lists:
        if entry.enabled and entry.user_id:
            await sync_list(entry, config.trakt_client_id, (config.simkl_client_id, config.simkl_token))


def register() -> None:
    from mastarr import schedules

    scheduler.register(TASK, "Import lists", schedules.interval("import_lists"), sync, live="Syncing import lists")
