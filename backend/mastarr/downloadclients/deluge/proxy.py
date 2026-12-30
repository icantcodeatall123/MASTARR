"""Deluge's web UI JSON-RPC.

Ported from Radarr src/NzbDrone.Core/Download/Clients/Deluge/{DelugeProxy,DelugeTorrent,DelugeTorrentStatus,
DelugeLabel,DelugeError,DelugeException}.cs and NzbDrone.Common/Http/JsonRpcRequestBuilder.cs. The login cookie is
cached per URL and password; errors 1 and 2 (not logged in, no daemon) log in again and retry once.
Pause/resume and the live queue fields are Mastarr additions for the queue page. When no
daemon is on 127.0.0.1, Mastarr connects to the only one there is (Radarr gives up).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, fields
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context
from mastarr.downloadclients.exceptions import (
    DownloadClientAuthenticationException,
    DownloadClientException,
    DownloadClientUnavailableException,
)
from mastarr.downloadclients.models import TorrentSeedConfiguration
from mastarr.downloadclients.settings import DelugeSettings

log = logging.getLogger(__name__)

TIMEOUT = 15.0
# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class DelugeException(DownloadClientException):
    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


class DelugeTorrentStatus:
    PAUSED = "Paused"
    QUEUED = "Queued"
    DOWNLOADING = "Downloading"
    SEEDING = "Seeding"
    CHECKING = "Checking"
    ERROR = "Error"


@dataclass
class DelugeTorrent:
    hash: str = ""
    name: str = ""
    state: str = ""
    progress: float = 0.0  # percent
    eta: float = 0.0
    message: str = ""
    is_finished: bool = False
    save_path: str = ""
    total_size: int = 0
    total_done: int = 0
    time_added: float = 0.0
    active_time: int = 0
    ratio: float = 0.0
    is_auto_managed: bool = False
    stop_at_ratio: bool = False
    remove_at_ratio: bool = False
    stop_ratio: float = 0.0
    # Mastarr: the live queue
    download_payload_rate: int = 0
    upload_payload_rate: int = 0
    num_seeds: int | None = None
    num_peers: int | None = None
    total_seeds: int | None = None  # seeds in the swarm
    distributed_copies: float | None = None
    queue: int = -1


REQUIRED_PROPERTIES = [f.name for f in fields(DelugeTorrent)]


@dataclass
class DelugeLabel:
    apply_move_completed: bool = False
    move_completed: bool = False
    move_completed_path: str = ""


def _from_json(cls: type, data: dict[str, Any]) -> Any:
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names and v is not None})


def _param(value: Any) -> Any:
    """JsonRpcRequestBuilder.ConvertParameter: byte arrays go as base64."""
    return base64.b64encode(value).decode("ascii") if isinstance(value, bytes) else value


class DelugeProxy:
    def __init__(self) -> None:
        self._auth_cookies: dict[str, dict[str, str]] = {}

    # -- plumbing --

    @staticmethod
    def base_url(settings: DelugeSettings) -> str:
        scheme = "https" if settings.use_ssl else "http"
        url_base = settings.url_base.strip().strip("/")
        return f"{scheme}://{settings.host}:{settings.port}" + (f"/{url_base}" if url_base else "") + "/json"

    def _auth_key(self, settings: DelugeSettings) -> str:
        return f"{self.base_url(settings)}:{hashlib.sha256(settings.password.encode()).hexdigest()}"

    async def _execute(self, settings: DelugeSettings, cookies: dict[str, str], method: str, *arguments: Any) -> tuple[Any, dict[str, Any] | None, dict[str, str]]:
        """ExecuteRequest: (result, error, cookies set by the response)."""
        body = {"jsonrpc": "2.0", "method": method, "params": [_param(a) for a in arguments], "id": uuid.uuid4().hex[:8]}
        client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, **client_args) as client:
                client.cookies.update(cookies)
                response = await client.post(
                    self.base_url(settings),
                    content=json.dumps(body),
                    headers={"User-Agent": f"Mastarr/{__version__}", "Content-Type": "application/json", "Accept": "application/json-rpc, application/json"},
                )
        except httpx.TimeoutException:
            log.debug("Deluge timeout during request, daemon connection may have been broken. Attempting to reconnect.")
            return None, {"code": 2, "message": "Timed out"}, {}
        except httpx.ConnectError as e:
            if "CERTIFICATE" in str(e).upper():
                raise DownloadClientUnavailableException("Unable to connect to Deluge, certificate validation failed.") from e
            raise DownloadClientUnavailableException("Unable to connect to Deluge, please check your settings") from e
        except httpx.HTTPError as e:
            raise DownloadClientException("Unable to connect to Deluge, please check your settings") from e
        if response.status_code == 408:
            return None, {"code": 2, "message": "Timed out"}, {}
        if response.status_code >= 400:
            raise DownloadClientException(f"Unable to connect to Deluge, please check your settings (HTTP {response.status_code})")
        try:
            data = json.loads(response.text)
        except json.JSONDecodeError as e:
            raise DownloadClientException("Deluge returned an unexpected response") from e
        return data.get("result"), data.get("error"), dict(response.cookies)

    async def _authenticate(self, settings: DelugeSettings, reauthenticate: bool = False) -> dict[str, str]:
        """AuthenticateClient: log in, then make sure the web UI is connected to a daemon."""
        key = self._auth_key(settings)
        cookies = self._auth_cookies.get(key)
        if cookies is None or reauthenticate:
            self._auth_cookies.pop(key, None)
            result, _, cookies = await self._execute(settings, {}, "auth.login", settings.password)
            if result is not True:
                log.debug("Deluge authentication failed.")
                raise DownloadClientAuthenticationException("Failed to authenticate with Deluge.")
            log.debug("Deluge authentication succeeded.")
            self._auth_cookies[key] = cookies
            await self._connect_daemon(settings, cookies)
        return cookies

    async def _connect_daemon(self, settings: DelugeSettings, cookies: dict[str, str]) -> None:
        connected, error, _ = await self._execute(settings, cookies, "web.connected")
        _verify(error)
        if connected:
            return
        hosts, error, _ = await self._execute(settings, cookies, "web.get_hosts")
        _verify(error)
        hosts = hosts or []
        # The returned list contains the id, ip, port and status of each available connection. We want the 127.0.0.1
        connection = next((h for h in hosts if len(h) > 1 and h[1] == "127.0.0.1"), None)
        if connection is None and len(hosts) == 1:
            connection = hosts[0]
        if connection is not None:
            _, error, _ = await self._execute(settings, cookies, "web.connect", connection[0])
            _verify(error)
            return
        raise DownloadClientException("Failed to connect to Deluge daemon.")

    async def process_request(self, settings: DelugeSettings, method: str, *arguments: Any) -> Any:
        cookies = await self._authenticate(settings)
        result, error, _ = await self._execute(settings, cookies, method, *arguments)
        if error is not None:
            code = int(error.get("code") or 0)
            if code in (1, 2):
                cookies = await self._authenticate(settings, reauthenticate=True)
                result, error, _ = await self._execute(settings, cookies, method, *arguments)
                if error is None:
                    return result
                raise DownloadClientAuthenticationException(str(error.get("message") or "Failed to authenticate with Deluge."))
            raise DelugeException(str(error.get("message") or "Deluge reported an error"), code)
        return result

    # -- API --

    async def get_methods(self, settings: DelugeSettings) -> list[str]:
        return list(await self.process_request(settings, "system.listMethods") or [])

    async def get_version(self, settings: DelugeSettings) -> str:
        methods = await self.get_methods(settings)
        if "daemon.get_version" in methods:
            return str(await self.process_request(settings, "daemon.get_version"))
        return str(await self.process_request(settings, "daemon.info"))

    async def get_config(self, settings: DelugeSettings) -> dict[str, Any]:
        return dict(await self.process_request(settings, "core.get_config") or {})

    async def get_torrents(self, settings: DelugeSettings, label: str | None = None) -> list[DelugeTorrent]:
        # web.update_ui rather than core.get_torrents_status, which returns the files too and times out on season packs
        result = await self.process_request(settings, "web.update_ui", REQUIRED_PROPERTIES, {"label": label} if label else {})
        torrents = (result or {}).get("torrents") or {}
        return [_from_json(DelugeTorrent, t) for t in torrents.values()]

    def _add_options(self, settings: DelugeSettings) -> dict[str, Any]:
        options: dict[str, Any] = {"add_paused": settings.add_paused, "remove_at_ratio": False}
        if settings.download_directory.strip():
            options["download_location"] = settings.download_directory
        if settings.completed_directory.strip():
            options["move_completed_path"] = settings.completed_directory
            options["move_completed"] = True
        return options

    async def add_torrent_from_magnet(self, magnet_link: str, settings: DelugeSettings) -> str | None:
        return await self.process_request(settings, "core.add_torrent_magnet", magnet_link, self._add_options(settings))

    async def add_torrent_from_file(self, filename: str, content: bytes, settings: DelugeSettings) -> str | None:
        return await self.process_request(settings, "core.add_torrent_file", filename, content, self._add_options(settings))

    async def remove_torrent(self, hash_: str, remove_data: bool, settings: DelugeSettings) -> bool:
        return bool(await self.process_request(settings, "core.remove_torrent", hash_, remove_data))

    async def get_available_labels(self, settings: DelugeSettings) -> list[str]:
        return list(await self.process_request(settings, "label.get_labels") or [])

    async def get_label_options(self, label: str, settings: DelugeSettings) -> DelugeLabel | None:
        result = await self.process_request(settings, "label.get_options", label)
        return _from_json(DelugeLabel, result) if isinstance(result, dict) else None

    async def set_torrent_label(self, hash_: str, label: str, settings: DelugeSettings) -> None:
        await self.process_request(settings, "label.set_torrent", hash_, label)

    async def set_torrent_seeding_configuration(self, hash_: str, seed: TorrentSeedConfiguration | None, settings: DelugeSettings) -> None:
        if seed is None:
            return
        ratio: dict[str, Any] = {}
        if seed.ratio is not None:
            ratio["stop_ratio"] = seed.ratio
            ratio["stop_at_ratio"] = 1
        await self.process_request(settings, "core.set_torrent_options", [hash_], ratio)

    async def add_label(self, label: str, settings: DelugeSettings) -> None:
        await self.process_request(settings, "label.add", label)

    async def reconnect_to_daemon(self, settings: DelugeSettings) -> None:
        await self.process_request(settings, "web.disconnect")
        await self._connect_daemon(settings, await self._authenticate(settings))

    async def _many(self, action: str, hashes: list[str], settings: DelugeSettings) -> None:
        # Deluge 2 takes a list in pause_torrents/resume_torrents; Deluge 1.3's pause_torrent/resume_torrent take one
        methods = await self.get_methods(settings)
        many = f"core.{action}_torrents"
        await self.process_request(settings, many if many in methods else f"core.{action}_torrent", hashes)

    async def pause(self, hashes: list[str], settings: DelugeSettings) -> None:
        await self._many("pause", hashes, settings)

    async def resume(self, hashes: list[str], settings: DelugeSettings) -> None:
        await self._many("resume", hashes, settings)

    # Mastarr: the queue page's queue order and the transfer panel
    async def queue_top(self, hashes: list[str], settings: DelugeSettings) -> None:
        await self.process_request(settings, "core.queue_top", hashes)

    async def session_status(self, settings: DelugeSettings) -> dict[str, Any]:
        return dict(await self.process_request(settings, "core.get_session_status", ["payload_download_rate", "payload_upload_rate"]) or {})



def _verify(error: dict[str, Any] | None) -> None:
    """VerifyResponse."""
    if error is not None:
        raise DelugeException(str(error.get("message") or "Deluge reported an error"), int(error.get("code") or 0))


proxy = DelugeProxy()
