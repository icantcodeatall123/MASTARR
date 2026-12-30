"""The Plex Media Server API.

Ported from Seerr server/api/plexapi.ts (getStatus, getLibraries, getLibraryContents, getMetadata, getChildrenMetadata,
getRecentlyAdded) and Radarr/Sonarr Notifications/Plex/Server/PlexServerProxy.cs (sections with their locations, the
partial `library/sections/{id}/refresh?path=` update). JSON throughout (Accept: application/json).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class PlexServerError(Exception):
    pass


class PlexAuthError(PlexServerError):
    pass


@dataclass
class PlexSection:
    id: str
    title: str
    type: str  # movie | show | artist | photo
    agent: str
    locations: list[str] = field(default_factory=list)


class PlexServer:
    def __init__(self, url: str, token: str | None, client_id: str, timeout: float = 20.0) -> None:
        self.url = url.rstrip("/")
        self.token = token
        self.client_id = client_id
        self.timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            base_url=self.url,
            transport=transport,
            verify=ssl_context(),
            timeout=self.timeout,
            headers={
                "Accept": "application/json",
                "X-Plex-Token": self.token or "",
                "X-Plex-Client-Identifier": self.client_id,
                "X-Plex-Product": "Mastarr",
                "X-Plex-Version": __version__,
                "X-Plex-Device-Name": "Mastarr",
                "X-Plex-Platform": "Mastarr",
            },
        )

    async def _get(self, path: str, params: dict[str, Any] | None = None, headers: dict[str, str] | None = None) -> Any:
        try:
            async with self._client() as client:
                r = await client.get(path, params=params, headers=headers)
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code == 401:
            raise PlexAuthError("Unauthorized - AuthToken is invalid")
        if r.status_code >= 400:
            raise PlexServerError(f"Unable to connect to Plex Media Server. Status Code: {r.status_code}")
        if not r.content:
            return {}
        try:
            data = r.json()
        except ValueError as e:
            raise PlexServerError("Plex Media Server didn't answer with JSON") from e
        error = (data.get("MediaContainer") or {}).get("error") if isinstance(data, dict) else None
        if error:
            raise PlexServerError(str(error))
        return data

    async def status(self) -> dict[str, Any]:
        """getStatus: the machine identifier and friendly name."""
        container = (await self._get("/")).get("MediaContainer") or {}
        if not container.get("machineIdentifier"):
            raise PlexServerError("Server not found")
        return {"machine_id": container["machineIdentifier"], "name": container.get("friendlyName") or "", "version": container.get("version") or ""}

    async def sections(self) -> list[PlexSection]:
        """getLibraries / GetTvSections: every section with its folders."""
        directories = ((await self._get("/library/sections")).get("MediaContainer") or {}).get("Directory") or []
        return [
            PlexSection(str(d.get("key")), d.get("title") or "", d.get("type") or "", d.get("agent") or "", [loc.get("path") for loc in d.get("Location") or [] if loc.get("path")])
            for d in directories
        ]

    async def library_contents(self, section_id: str, offset: int = 0, size: int = 50) -> tuple[int, list[dict[str, Any]]]:
        """getLibraryContents: a page of a section, with GUIDs."""
        container = (
            await self._get(
                f"/library/sections/{section_id}/all",
                params={"includeGuids": "1"},
                headers={"X-Plex-Container-Start": str(offset), "X-Plex-Container-Size": str(size)},
            )
        ).get("MediaContainer") or {}
        return int(container.get("totalSize") or container.get("size") or 0), container.get("Metadata") or []

    async def metadata(self, rating_key: str, include_children: bool = False) -> dict[str, Any] | None:
        params = {"includeChildren": "1"} if include_children else None
        items = ((await self._get(f"/library/metadata/{rating_key}", params=params)).get("MediaContainer") or {}).get("Metadata") or []
        return items[0] if items else None

    async def children(self, rating_key: str) -> list[dict[str, Any]]:
        return ((await self._get(f"/library/metadata/{rating_key}/children")).get("MediaContainer") or {}).get("Metadata") or []

    async def recently_added(self, section_id: str, added_at: float, media_type: str) -> list[dict[str, Any]]:
        """getRecentlyAdded: items added since `added_at` (seconds); shows are listed as episodes."""
        params = {"type": "4" if media_type == "show" else "1", "sort": "addedAt:desc", "addedAt>>": str(int(added_at))}
        if media_type == "movie":
            params["includeGuids"] = "1"
        container = (await self._get(f"/library/sections/{section_id}/all", params=params, headers={"X-Plex-Container-Start": "0", "X-Plex-Container-Size": "500"})).get("MediaContainer") or {}
        return container.get("Metadata") or []

    async def refresh(self, section_id: str, path: str) -> None:
        """PlexServerProxy.Update: scan one folder of a section."""
        await self._get(f"/library/sections/{section_id}/refresh", params={"path": path})

    # -- Server Stats (Mastarr, after Tautulli's pmsconnect) ----------------------------------------------------------

    async def sessions(self) -> list[dict[str, Any]]:
        """get_current_activity: what's playing now, each with its User, Player, Session and TranscodeSession."""
        return ((await self._get("/status/sessions")).get("MediaContainer") or {}).get("Metadata") or []

    async def terminate(self, session_id: str, reason: str) -> None:
        """get_sessions_terminate: stop a stream, showing the viewer `reason` (Plex allows it with Plex Pass)."""
        try:
            async with self._client() as client:
                r = await client.get("/status/sessions/terminate", params={"sessionId": session_id, "reason": reason})
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code in (401, 403):
            raise PlexServerError("Plex won't stop streams for this server (it needs Plex Pass)")
        if r.status_code >= 400:
            raise PlexServerError(f"Plex couldn't stop the stream ({r.status_code})")

    async def history(self, offset: int = 0, size: int = 500) -> tuple[int, list[dict[str, Any]]]:
        """Plex's play history for every account on the server, newest first."""
        container = (
            await self._get(
                "/status/sessions/history/all",
                params={"sort": "viewedAt:desc"},
                headers={"X-Plex-Container-Start": str(offset), "X-Plex-Container-Size": str(size)},
            )
        ).get("MediaContainer") or {}
        return int(container.get("totalSize") or container.get("size") or 0), container.get("Metadata") or []

    async def accounts(self) -> list[dict[str, Any]]:
        """The server's accounts (the owner is 1; shared users have their plex.tv id)."""
        return ((await self._get("/accounts")).get("MediaContainer") or {}).get("Account") or []

    async def devices(self) -> list[dict[str, Any]]:
        """Devices that have played from the server, by the id history items carry."""
        return ((await self._get("/devices")).get("MediaContainer") or {}).get("Device") or []

    async def metadata_many(self, rating_keys: list[str]) -> list[dict[str, Any]]:
        """Several items at once (/library/metadata/1,2,3)."""
        if not rating_keys:
            return []
        return ((await self._get(f"/library/metadata/{','.join(rating_keys)}")).get("MediaContainer") or {}).get("Metadata") or []

    async def image(self, path: str, width: int, height: int) -> tuple[bytes, str]:
        """A library image resized by the server's photo transcoder: (bytes, content type)."""
        params = {"width": str(width), "height": str(height), "minSize": "1", "upscale": "1", "url": path}
        try:
            async with self._client() as client:
                r = await client.get("/photo/:/transcode", params=params, headers={"Accept": "image/*"})
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code >= 400:
            raise PlexServerError(f"Plex couldn't make the image ({r.status_code})")
        return r.content, r.headers.get("content-type", "image/jpeg")

    # -- artwork (Mastarr's Library > Posters, after Posterizarr's Plex upload and poster reset) ----------------------

    async def raw(self, path: str) -> bytes:
        """A file from the server (an item's thumb or art at full size)."""
        try:
            async with self._client() as client:
                r = await client.get(path, headers={"Accept": "image/*"})
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code >= 400:
            raise PlexServerError(f"Plex couldn't send {path} ({r.status_code})")
        return r.content

    async def upload_art(self, rating_key: str, data: bytes, kind: str = "posters") -> None:
        """Upload an image as the item's poster (`posters`) or background (`arts`); Plex selects it."""
        try:
            async with self._client() as client:
                r = await client.post(f"/library/metadata/{rating_key}/{kind}", content=data, headers={"Content-Type": "image/jpeg"})
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code >= 400:
            raise PlexServerError(f"Plex refused the upload ({r.status_code})")

    async def art_choices(self, rating_key: str, kind: str = "posters") -> list[dict[str, Any]]:
        """The posters (or arts) Plex has for an item: the agents' and the uploaded ones, the selected one marked. Plex's
        XML calls them Photo; its JSON lists them as Metadata (older servers as Photo)."""
        container = (await self._get(f"/library/metadata/{rating_key}/{kind}")).get("MediaContainer") or {}
        return container.get("Metadata") or container.get("Photo") or []

    async def select_art(self, rating_key: str, url: str, kind: str = "poster") -> None:
        """Make one of an item's `art_choices` its poster (`poster`) or background (`art`)."""
        try:
            async with self._client() as client:
                r = await client.put(f"/library/metadata/{rating_key}/{kind}", params={"url": url})
        except httpx.HTTPError as e:
            raise PlexServerError(f"Unable to connect to Plex Media Server: {e}") from e
        if r.status_code >= 400:
            raise PlexServerError(f"Plex couldn't change the artwork ({r.status_code})")

    async def collections(self, section_id: str) -> list[dict[str, Any]]:
        return ((await self._get(f"/library/sections/{section_id}/collections")).get("MediaContainer") or {}).get("Metadata") or []
