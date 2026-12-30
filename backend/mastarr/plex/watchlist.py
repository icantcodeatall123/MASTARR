"""Plex watchlists: a user's watchlist through their own token, friends' watchlists through the owner's, and watchlist
RSS feeds.

Ported from Seerr server/api/plextv.ts (getWatchlist: discover.provider.plex.tv/library/sections/watchlist/all with
X-Plex-Container-Start/Size paging, then each item's metadata for its tmdb/tvdb Guids, five at a time) and
Radarr/Sonarr ImportLists/Rss/Plex/PlexRssImportParser.cs (an RSS item per title: category movie|show and a guid of
imdb://, tmdb:// or tvdb://). Friends' watchlists follow Pulsarr (src/services/plex-watchlist/fetching/friends-api.ts
and api/graphql.ts): community.plex.tv's GraphQL API with the owner's token, allFriendsV2 for the friends and
userV2(user: {id}).watchlist 100 at a time, 5-15 seconds between pages as Plex asked, then the same metadata lookup.
A friend whose watchlist is private reads as empty.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from typing import Any
from xml.etree import ElementTree

import httpx
import regex

from mastarr.core.tls import ssl_context
from mastarr.plex import plextv

log = logging.getLogger(__name__)

DISCOVER = "https://discover.provider.plex.tv"
WATCHLIST_METADATA_CONCURRENCY = 5
PAGE_SIZE = 20
MAX_ITEMS = 1000
IMDB_ID_REGEX = regex.compile(r"(tt\d{7,8})", regex.IGNORECASE)
COMMUNITY = "https://community.plex.tv/api"
FRIEND_PAGE_SIZE = 100

FRIENDS_QUERY = """query GetAllFriends {
  allFriendsV2 {
    user {
      id
      username
      avatar
      displayName
    }
    createdAt
  }
}"""

FRIEND_WATCHLIST_QUERY = """query GetWatchlistHub ($user: UserInput!, $first: PaginationInt!, $after: String) {
  userV2(user: $user) {
    ... on User {
      watchlist(first: $first, after: $after) {
        nodes {
          id
          title
          type
        }
        pageInfo {
          hasNextPage
          endCursor
        }
      }
    }
  }
}"""

# Tests swap in an httpx.MockTransport here, and a no-op for the pause between pages.
transport: httpx.AsyncBaseTransport | None = None
sleep = asyncio.sleep

# A watchlist entry's ids by its Plex key: metadata doesn't change, so each friend's sync only looks up new entries.
_resolved: dict[str, WatchlistItem | None] = {}


class WatchlistError(Exception):
    pass


@dataclass
class WatchlistItem:
    key: str  # Plex ratingKey or the RSS guid
    media_type: str  # movie | tv
    title: str
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None


def _client(client_id: str, token: str | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, verify=ssl_context(), timeout=20.0, headers=plextv.headers(client_id, token))


async def _item_metadata(client: httpx.AsyncClient, rating_key: str) -> WatchlistItem | None:
    """fetchWatchlistItemMetadata: the item's tmdb and tvdb Guids from discover.provider.plex.tv."""
    try:
        r = await client.get(f"{DISCOVER}/library/metadata/{rating_key}")
    except httpx.HTTPError as e:
        log.warning("Failed to fetch metadata for ratingKey %s: %s", rating_key, e)
        return None
    if r.status_code == 404:
        log.warning("Item with ratingKey %s not found, it may have been removed from the server.", rating_key)
        return None
    if r.status_code >= 400:
        raise WatchlistError(f"Plex returned {r.status_code} for watchlist item {rating_key}")
    container = r.json().get("MediaContainer") or {}
    metadata = (container.get("Metadata") or container.get("Video") or [None])[0]
    if not metadata:
        log.warning("Item with ratingKey %s returned no metadata, skipping.", rating_key)
        return None
    guids = [g.get("id", "") for g in metadata.get("Guid") or []]
    tmdb = next((g for g in guids if g.startswith("tmdb")), None)
    tvdb = next((g for g in guids if g.startswith("tvdb")), None)
    imdb = next((g for g in guids if g.startswith("imdb")), None)
    return WatchlistItem(
        key=str(metadata.get("ratingKey") or rating_key),
        media_type="tv" if metadata.get("type") == "show" else "movie",
        title=metadata.get("title") or "",
        tmdb_id=int(tmdb.split("//")[1]) if tmdb else None,
        tvdb_id=int(tvdb.split("//")[1]) if tvdb else None,
        imdb_id=imdb.split("//")[1] if imdb else None,
    )


async def user_watchlist(client_id: str, token: str) -> list[WatchlistItem]:
    """getWatchlist, every page (Seerr reads the first 20; all of them are needed to notice removals). Items without a
    TMDB id are dropped, as in Seerr."""
    rating_keys: list[str] = []
    async with _client(client_id, token) as client:
        offset = 0
        while offset < MAX_ITEMS:
            r = await client.get(
                f"{DISCOVER}/library/sections/watchlist/all",
                params={"X-Plex-Container-Start": str(offset), "X-Plex-Container-Size": str(PAGE_SIZE)},
            )
            if r.status_code in (401, 403):
                raise WatchlistError("The user's Plex token was refused")
            if r.status_code >= 400:
                raise WatchlistError(f"Plex returned {r.status_code} for the watchlist")
            container = r.json().get("MediaContainer")
            if not isinstance(container, dict):
                # Seerr reads this as an empty watchlist; here that would cancel the user's pending requests.
                raise WatchlistError("Plex returned a watchlist without a MediaContainer")
            page = container.get("Metadata") or container.get("Video") or []
            rating_keys += [str(i["ratingKey"]) for i in page if i.get("ratingKey")]
            total = int(container.get("totalSize") or 0)
            offset += PAGE_SIZE
            if not page or offset >= total:
                break
        semaphore = asyncio.Semaphore(WATCHLIST_METADATA_CONCURRENCY)

        async def one(key: str) -> WatchlistItem | None:
            async with semaphore:
                return await _item_metadata(client, key)

        items = await asyncio.gather(*(one(k) for k in rating_keys))
    return [i for i in items if i is not None and i.tmdb_id]


@dataclass
class Friend:
    uuid: str  # allFriendsV2's user.id, what userV2 takes
    username: str
    display_name: str
    avatar: str | None = None


async def _graphql(client: httpx.AsyncClient, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"query": query}
    if variables is not None:
        body["variables"] = variables
    try:
        r = await client.post(COMMUNITY, json=body, headers={"Content-Type": "application/json", "Accept": "application/json"})
    except httpx.HTTPError as e:
        raise WatchlistError(f"Couldn't reach Plex: {type(e).__name__}") from e
    if r.status_code in (401, 403):
        raise WatchlistError("Plex refused the owner's token")
    if r.status_code >= 400:
        raise WatchlistError(f"Plex returned {r.status_code}")
    try:
        data = r.json()
    except ValueError as e:
        raise WatchlistError("Plex returned something that isn't JSON") from e
    if data.get("errors"):
        raise WatchlistError(f"Plex: {(data['errors'][0] or {}).get('message') or 'GraphQL error'}")
    return data.get("data") or {}


async def friends(client_id: str, token: str) -> list[Friend]:
    """Pulsarr's getFriends: the owner's Plex friends (the people a server is shared with are friends)."""
    async with _client(client_id, token) as client:
        data = await _graphql(client, FRIENDS_QUERY)
    out = []
    for entry in data.get("allFriendsV2") or []:
        user = (entry or {}).get("user") or {}
        if user.get("id"):
            out.append(Friend(str(user["id"]), user.get("username") or "", user.get("displayName") or user.get("username") or "", user.get("avatar")))
    return out


async def friend_watchlist(client_id: str, token: str, uuid: str) -> list[WatchlistItem]:
    """Pulsarr's getWatchlistForUser: a friend's watchlist through the owner's token, then each entry's ids from
    discover.provider.plex.tv (new entries only). Items without a TMDB id are dropped, as for a user's own."""
    keys: list[str] = []
    async with _client(client_id, token) as client:
        cursor: str | None = None
        while len(keys) < MAX_ITEMS:
            data = await _graphql(client, FRIEND_WATCHLIST_QUERY, {"user": {"id": uuid}, "first": FRIEND_PAGE_SIZE, "after": cursor})
            user = data.get("userV2")
            page = user.get("watchlist") if isinstance(user, dict) else None
            if not isinstance(page, dict):
                # Pulsarr treats this as a failure, not an empty watchlist (which would cancel pending requests).
                raise WatchlistError("Plex returned no watchlist for this friend")
            keys += [str(n["id"]) for n in page.get("nodes") or [] if n and n.get("id")]
            info = page.get("pageInfo") or {}
            if not (info.get("hasNextPage") and info.get("endCursor")):
                break
            cursor = str(info["endCursor"])
            await sleep(5 + random.random() * 10)  # noqa: S311 (Plex asks for a pause between pages)
        semaphore = asyncio.Semaphore(WATCHLIST_METADATA_CONCURRENCY)

        async def one(key: str) -> WatchlistItem | None:
            if key in _resolved:
                return _resolved[key]
            async with semaphore:
                found = await _item_metadata(client, key)
            _resolved[key] = found
            return found

        items = await asyncio.gather(*(one(k) for k in keys))
    return [i for i in items if i is not None and i.tmdb_id]


def parse_rss(text: str) -> list[WatchlistItem]:
    """PlexRssImportParser (Radarr's movies and Sonarr's shows): the guid carries one id."""
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as e:
        raise WatchlistError(f"The feed isn't valid RSS: {e}") from e
    out = []
    for item in root.iter("item"):
        category = (item.findtext("category") or "").strip()
        if category not in ("movie", "show"):
            continue
        title = (item.findtext("title") or "Unknown").strip()
        guid = (item.findtext("guid") or "").strip()
        found = WatchlistItem(key=guid or title, media_type="movie" if category == "movie" else "tv", title=title)
        if guid.startswith("imdb://"):
            m = IMDB_ID_REGEX.search(guid.replace("imdb://", ""))
            found.imdb_id = m.group(1) if m else None
        elif guid.startswith("tmdb://") and guid[7:].isdigit():
            found.tmdb_id = int(guid[7:])
        elif guid.startswith("tvdb://") and guid[7:].isdigit() and category == "show":
            found.tvdb_id = int(guid[7:])
        if not (found.imdb_id or found.tmdb_id or found.tvdb_id):
            log.warning("Each item in the RSS feed must have a guid element with a IMDB ID, TVDB ID or TMDB ID: '%s'", title)
            continue
        out.append(found)
    return out


async def rss_watchlist(url: str) -> list[WatchlistItem]:
    try:
        async with httpx.AsyncClient(transport=transport, verify=ssl_context(), timeout=20.0, follow_redirects=True) as client:
            r = await client.get(url)
    except httpx.HTTPError as e:
        raise WatchlistError(f"Couldn't read the feed: {type(e).__name__}") from e
    if r.status_code >= 400:
        raise WatchlistError(f"The feed returned {r.status_code}")
    return parse_rss(r.text)


def describe(item: WatchlistItem) -> dict[str, Any]:
    return {"key": item.key, "media_type": item.media_type, "title": item.title, "tmdb_id": item.tmdb_id}
