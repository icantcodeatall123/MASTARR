"""The Jellyfin server API.

Ported from Seerr server/api/jellyfin.ts (the MediaBrowser Authorization header, login, getSystemInfo, getServerName,
getUsers, getLibraries + mapLibraries, getLibraryContents, getRecentlyAdded, getItemData, getSeasons, getEpisodes,
createApiToken). Mastarr's additions: library refreshes for changed folders (`POST /Library/Media/Updated`, what
Radarr and Sonarr's Emby/Jellyfin connection sends) and paged library contents.
TODO(ref): Quick Connect and Emby's differences (Seerr's MediaServerType.EMBY) are left out.
"""

from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None

PAGE = 200  # items per page of a library's contents
EXCLUDED_TYPES = ("music", "books", "musicvideos", "homevideos", "boxsets")  # mapLibraries
DEVICE_ID = base64.b64encode(b"BOT_mastarr").decode()


class JellyfinError(Exception):
    pass


class JellyfinAuthError(JellyfinError):
    """Wrong username or password, or a key the server doesn't accept."""


class JellyfinUnreachable(JellyfinError):
    """Nothing answered at the address."""


@dataclass
class Login:
    user_id: str
    username: str
    is_admin: bool
    server_id: str
    token: str


def device_id(username: str | None = None) -> str:
    """Seerr's deviceId: one for Mastarr's own calls, one per user signing in (Jellyfin keeps a session per device)."""
    return DEVICE_ID if not username else base64.b64encode(f"BOT_mastarr_{username}".encode()).decode()


class JellyfinServer:
    def __init__(self, url: str, token: str | None = None, device: str = DEVICE_ID, timeout: float = 20.0) -> None:
        self.url = url.strip().rstrip("/")
        self.token = token
        self.device = device
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        auth = f'MediaBrowser Client="Mastarr", Device="Mastarr", DeviceId="{self.device}", Version="{__version__}"'
        if self.token:
            auth += f', Token="{self.token}"'
        return httpx.AsyncClient(
            base_url=self.url,
            transport=transport,
            verify=ssl_context(),
            timeout=self.timeout,
            headers={"Authorization": auth, "Accept": "application/json", "Content-Type": "application/json"},
        )

    async def _call(self, method: str, path: str, *, params: dict[str, Any] | None = None, json: Any = None, headers: dict[str, str] | None = None) -> Any:
        if not self.url:
            raise JellyfinError("No Jellyfin server URL")
        try:
            async with self._client() as client:
                r = await client.request(method, path, params=params, json=json, headers=headers)
        except httpx.HTTPError as e:
            raise JellyfinUnreachable(f"Unable to connect to Jellyfin: {e}") from e
        if r.status_code in (401, 403):
            raise JellyfinAuthError("Jellyfin refused the sign-in" if path.endswith("AuthenticateByName") else "Jellyfin refused the API key")
        if r.status_code >= 400:
            raise JellyfinError(f"Jellyfin answered {r.status_code} for {path}")
        if not r.content:
            return {}
        try:
            return r.json()
        except ValueError as e:
            raise JellyfinError(f"Jellyfin sent something that isn't JSON for {path}") from e

    # -- sign-in and the server --------------------------------------------------------------------------------------

    async def login(self, username: str, password: str, client_ip: str | None = None) -> Login:
        """login: /Users/AuthenticateByName, with the client's address first (Jellyfin's per-IP rules), then without."""
        body = {"Username": username, "Pw": password}
        try:
            data = await self._call("POST", "/Users/AuthenticateByName", json=body, headers={"X-Forwarded-For": client_ip} if client_ip else None)
        except (JellyfinAuthError, JellyfinUnreachable):
            raise
        except JellyfinError:  # the server answered, but not to the forwarded address: once more without it
            if not client_ip:
                raise
            data = await self._call("POST", "/Users/AuthenticateByName", json=body)
        user = data.get("User") or {}
        return Login(str(user.get("Id") or ""), str(user.get("Name") or username), bool((user.get("Policy") or {}).get("IsAdministrator")), str(user.get("ServerId") or ""), str(data.get("AccessToken") or ""))

    async def public_info(self) -> dict[str, Any]:
        """getServerName: /System/Info/Public needs no key (ServerName, Id, Version)."""
        return await self._call("GET", "/System/Info/Public")

    async def system_info(self) -> dict[str, Any]:
        """getSystemInfo: checks the API key."""
        return await self._call("GET", "/System/Info")

    async def create_api_key(self, app: str = "Mastarr") -> str:
        """createApiToken: an API key named for the app, made with an admin's session."""
        await self._call("POST", "/Auth/Keys", params={"App": app})
        keys = (await self._call("GET", "/Auth/Keys")).get("Items") or []
        for key in reversed(keys):
            if key.get("AppName") == app and key.get("AccessToken"):
                return str(key["AccessToken"])
        raise JellyfinError("Jellyfin made no API key")

    async def users(self) -> list[dict[str, Any]]:
        return await self._call("GET", "/Users") or []

    # -- libraries ---------------------------------------------------------------------------------------------------

    async def libraries(self) -> list[dict[str, str]]:
        """getLibraries + mapLibraries: movie and show libraries (music, books, home videos and box sets left out)."""
        try:
            folders = (await self._call("GET", "/Library/MediaFolders")).get("Items") or []
        except JellyfinAuthError:
            raise
        return [
            {"id": str(f["Id"]), "name": str(f.get("Name") or ""), "type": "movie" if f.get("CollectionType") == "movies" else "show"}
            for f in folders
            if f.get("Type") == "CollectionFolder" and f.get("CollectionType") not in EXCLUDED_TYPES
        ]

    async def library_contents(self, library_id: str, start: int = 0, limit: int = PAGE) -> tuple[int, list[dict[str, Any]]]:
        """getLibraryContents, a page at a time: the library's movies and series that are on disk."""
        data = await self._call(
            "GET",
            "/Items",
            params={"SortBy": "SortName", "SortOrder": "Ascending", "IncludeItemTypes": "Series,Movie", "Recursive": "true", "StartIndex": start, "Limit": limit, "ParentId": library_id, "collapseBoxSetItems": "false"},
        )
        items = [i for i in data.get("Items") or [] if i.get("LocationType") != "Virtual"]
        return int(data.get("TotalRecordCount") or 0), items

    async def recently_added(self, library_id: str, user_id: str = "") -> list[dict[str, Any]]:
        """getRecentlyAdded: Jellyfin's /Items/Latest for the library."""
        params: dict[str, Any] = {"Limit": 50, "ParentId": library_id}
        if user_id:
            params["userId"] = user_id
        data = await self._call("GET", "/Items/Latest", params=params)
        return data if isinstance(data, list) else data.get("Items") or []

    async def item(self, item_id: str) -> dict[str, Any] | None:
        """getItemData: one item with its provider ids."""
        data = await self._call("GET", "/Items", params={"ids": item_id, "fields": "ProviderIds,DateCreated,Path"})
        items = data.get("Items") or []
        return items[0] if items else None

    async def seasons(self, series_id: str) -> list[dict[str, Any]]:
        return (await self._call("GET", f"/Shows/{series_id}/Seasons")).get("Items") or []

    async def episodes(self, series_id: str, season_id: str) -> list[dict[str, Any]]:
        data = await self._call("GET", f"/Shows/{series_id}/Episodes", params={"seasonId": season_id})
        return [e for e in data.get("Items") or [] if e.get("LocationType") != "Virtual"]

    # -- library refreshes -------------------------------------------------------------------------------------------

    async def media_updated(self, paths: list[str]) -> None:
        """Tell Jellyfin folders changed (Radarr/Sonarr's Emby/Jellyfin connection: /Library/Media/Updated); it scans
        just those."""
        await self._call("POST", "/Library/Media/Updated", json={"Updates": [{"Path": p, "UpdateType": "Modified"} for p in paths]})
