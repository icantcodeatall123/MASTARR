"""qBittorrent Web API v2.

Ported from Radarr src/NzbDrone.Core/Download/Clients/QBittorrent/{QBittorrentProxyV2,QBittorrentProxySelector,
QBittorrentTorrent,QBittorrentPreferences,QBittorrentLabel}.cs. Login cookies are cached per URL and
user, and a 403 triggers one re-login and retry, as in ProcessRequest/AuthenticateClient.
Pause/resume are Mastarr additions for the queue page (`stop`/`start` from API 2.11, qBittorrent 5).
Preferences and bottomPrio are Mastarr additions for the qBittorrent tools (QBitTools QBitWebClient.cs: queueing, save
folders, bottomPrio) and seeding goals.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field, fields
from enum import IntEnum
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
from mastarr.downloadclients.settings import QBittorrentSettings

log = logging.getLogger(__name__)

TIMEOUT = 30.0
# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None

Version = tuple[int, ...]


def parse_version(value: str) -> Version:
    parts = []
    for part in value.strip().lstrip("v").split("."):
        digits = "".join(c for c in part if c.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    if not parts:
        raise ValueError(f"Invalid version: {value!r}")
    return tuple(parts)


class QBittorrentMaxRatioAction(IntEnum):
    PAUSE = 0
    REMOVE = 1
    ENABLE_SUPER_SEEDING = 2
    DELETE_FILES = 3


def _from_json(cls: type, data: dict[str, Any]) -> Any:
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class QBittorrentPreferences:
    save_path: str = ""
    max_ratio_enabled: bool = False
    max_ratio: float = 0.0
    max_seeding_time_enabled: bool = False
    max_seeding_time: int = 0  # minutes
    max_inactive_seeding_time_enabled: bool = False
    max_inactive_seeding_time: int = 0  # minutes
    max_ratio_act: int = QBittorrentMaxRatioAction.PAUSE
    queueing_enabled: bool = True
    dht: bool = False
    # Mastarr: the qBittorrent tools
    max_active_downloads: int = 0
    temp_path: str = ""
    temp_path_enabled: bool = False

    @property
    def max_ratio_action(self) -> QBittorrentMaxRatioAction:
        return QBittorrentMaxRatioAction(self.max_ratio_act)


@dataclass
class QBittorrentTorrent:
    hash: str = ""
    name: str = ""
    size: int = 0
    progress: float = 0.0
    eta: int = 0
    state: str = ""
    label: str | None = None
    category: str | None = None
    save_path: str | None = None
    content_path: str | None = None
    ratio: float = 0.0
    ratio_limit: float = -2  # -2 = use global, -1 = unlimited
    seeding_time: int | None = None  # seconds; not provided by the list API
    seeding_time_limit: int = -2
    inactive_seeding_time_limit: int = -2
    last_activity: int = 0
    # Mastarr: live queue details
    tags: str = ""
    dlspeed: int = 0
    upspeed: int = 0
    num_seeds: int | None = None
    num_leechs: int | None = None
    num_complete: int | None = None  # seeds in the swarm (num_seeds is the ones connected)
    availability: float | None = None  # distributed copies; -1 while unknown
    added_on: int | None = None
    amount_left: int | None = None
    # Mastarr: stalled/slow detection and queue order (QBitTools TorrentInfo)
    downloaded: int = 0
    time_active: int = 0
    priority: int = 0  # queue position; 0 or -1 when not in the download queue


@dataclass
class QBittorrentTorrentProperties:
    hash: str = ""
    save_path: str = ""
    seeding_time: int = 0


@dataclass
class QBittorrentTorrentFile:
    name: str = ""
    size: int = 0
    priority: int = 1  # 0 = not downloaded


@dataclass
class QBittorrentLabel:
    name: str = ""
    save_path: str = ""


@dataclass
class _Response:
    status_code: int
    text: str
    cookies: dict[str, str] = field(default_factory=dict)


class QBittorrentProxyV2:
    """API https://github.com/qbittorrent/qBittorrent/wiki/WebUI-API-(qBittorrent-4.1)"""

    def __init__(self) -> None:
        self._auth_cookie_cache: dict[str, dict[str, str]] = {}

    # -- plumbing --

    @staticmethod
    def base_url(settings: QBittorrentSettings) -> str:
        scheme = "https" if settings.use_ssl else "http"
        url_base = settings.url_base.strip().strip("/")
        return f"{scheme}://{settings.host}:{settings.port}" + (f"/{url_base}" if url_base else "")

    @staticmethod
    def _headers(settings: QBittorrentSettings) -> dict[str, str]:
        headers = {"User-Agent": f"Mastarr/{__version__}"}
        if settings.api_key.strip():
            headers["Authorization"] = f"Bearer {settings.api_key}"
        return headers

    @staticmethod
    def _basic_auth(settings: QBittorrentSettings) -> httpx.BasicAuth | None:
        if settings.api_key.strip() or not (settings.username.strip() or settings.password.strip()):
            return None
        return httpx.BasicAuth(settings.username, settings.password)

    async def _send(
        self,
        settings: QBittorrentSettings,
        method: str,
        resource: str,
        *,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        files: dict[str, Any] | None = None,
        cookies: dict[str, str] | None = None,
    ) -> _Response:
        client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, **client_args) as client:
            if cookies:
                client.cookies.update(cookies)
            response = await client.request(
                method,
                self.base_url(settings) + resource,
                params=params,
                data=_form(data),
                files=files,
                headers=self._headers(settings),
                auth=self._basic_auth(settings),
            )
            return _Response(response.status_code, response.text, dict(response.cookies))

    async def _process(self, settings: QBittorrentSettings, method: str, resource: str, **kwargs: Any) -> str:
        """ProcessRequest: API key, or cached login cookie with one re-login on 403."""
        try:
            if settings.api_key.strip():
                response = await self._send(settings, method, resource, **kwargs)
                if response.status_code in (401, 403):
                    raise DownloadClientAuthenticationException("Failed to authenticate with qBittorrent.")
                if response.status_code >= 400:
                    raise DownloadClientException(f"Failed to connect to qBittorrent, check your settings. (HTTP {response.status_code})")
                return response.text

            cookies = await self._authenticate(settings)
            response = await self._send(settings, method, resource, cookies=cookies, **kwargs)
            if response.status_code == 403:
                log.debug("Authentication required, logging in.")
                cookies = await self._authenticate(settings, reauthenticate=True)
                response = await self._send(settings, method, resource, cookies=cookies, **kwargs)
            if response.status_code >= 400:
                raise _HttpError(response.status_code, f"Failed to connect to qBittorrent, check your settings. (HTTP {response.status_code})")
            return response.text
        except DownloadClientException:
            raise
        except httpx.ConnectError as e:
            raise DownloadClientUnavailableException("Failed to connect to qBittorrent, please check your settings.") from e
        except httpx.HTTPError as e:
            raise DownloadClientException(f"Failed to connect to qBittorrent, please check your settings. ({e})") from e

    async def _authenticate(self, settings: QBittorrentSettings, reauthenticate: bool = False) -> dict[str, str] | None:
        """AuthenticateClient."""
        if not settings.username.strip() or not settings.password.strip():
            if reauthenticate:
                raise DownloadClientAuthenticationException("Failed to authenticate with qBittorrent.")
            return None
        secret = hashlib.sha256(f"{settings.username}:{settings.password}".encode()).hexdigest()
        auth_key = f"{self.base_url(settings)}:{secret}"
        cookies = self._auth_cookie_cache.get(auth_key)
        if cookies is None or reauthenticate:
            self._auth_cookie_cache.pop(auth_key, None)
            try:
                response = await self._send(settings, "POST", "/api/v2/auth/login", data={"username": settings.username, "password": settings.password})
            except httpx.HTTPError as e:
                raise DownloadClientUnavailableException("Failed to connect to qBittorrent, please check your settings.") from e
            if response.status_code in (401, 403):
                log.debug("qbitTorrent authentication failed.")
                raise DownloadClientAuthenticationException("Failed to authenticate with qBittorrent.")
            if response.status_code >= 400:
                raise DownloadClientException("Failed to connect to qBittorrent, please check your settings.")
            if response.text.strip() and response.text.strip() != "Ok.":
                # returns "Fails." on bad login
                log.debug("qbitTorrent authentication failed.")
                raise DownloadClientAuthenticationException("Failed to authenticate with qBittorrent.")
            log.debug("qBittorrent authentication succeeded.")
            cookies = response.cookies
            self._auth_cookie_cache[auth_key] = cookies
        return cookies

    async def _process_json(self, settings: QBittorrentSettings, method: str, resource: str, **kwargs: Any) -> Any:
        text = await self._process(settings, method, resource, **kwargs)
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise DownloadClientException("qBittorrent returned an unexpected response.") from e

    # -- API --

    async def is_api_supported(self, settings: QBittorrentSettings) -> bool:
        # We can do the api test without having to authenticate since v3.2.0-v4.0.4 will return 404 on the request.
        try:
            response = await self._send(settings, "GET", "/api/v2/app/webapiVersion")
        except httpx.ConnectError as e:
            if "CERTIFICATE" in str(e).upper():
                raise DownloadClientUnavailableException("Unable to connect to qBittorrent, certificate validation failed.") from e
            raise DownloadClientUnavailableException("Failed to connect to qBittorrent, check your settings.") from e
        except httpx.HTTPError as e:
            raise DownloadClientException("Failed to connect to qBittorrent, check your settings.") from e
        if response.status_code == 404:
            return False
        if response.status_code == 403:
            return True
        if response.status_code == 401:
            raise DownloadClientException("Failed to connect to qBittorrent. Check your settings and qBittorrent configuration.")
        if response.status_code >= 400:
            raise DownloadClientException("Failed to connect to qBittorrent, check your settings.")
        return True

    async def get_api_version(self, settings: QBittorrentSettings) -> Version:
        return parse_version(await self._process(settings, "GET", "/api/v2/app/webapiVersion"))

    async def get_version(self, settings: QBittorrentSettings) -> str:
        return (await self._process(settings, "GET", "/api/v2/app/version")).lstrip("v")

    async def get_config(self, settings: QBittorrentSettings) -> QBittorrentPreferences:
        return _from_json(QBittorrentPreferences, await self.get_preferences(settings))

    async def get_preferences(self, settings: QBittorrentSettings) -> dict[str, Any]:
        """The raw preferences, for settings older qBittorrent versions don't have (max_inactive_seeding_time)."""
        return await self._process_json(settings, "GET", "/api/v2/app/preferences")

    async def get_torrents(self, settings: QBittorrentSettings, category: str | None = None) -> list[QBittorrentTorrent]:
        params = {"category": category} if category and category.strip() else None
        data = await self._process_json(settings, "GET", "/api/v2/torrents/info", params=params)
        return [_from_json(QBittorrentTorrent, t) for t in data]

    async def is_torrent_loaded(self, hash_: str, settings: QBittorrentSettings) -> bool:
        try:
            await self._process(settings, "GET", "/api/v2/torrents/properties", params={"hash": hash_})
            return True
        except Exception:  # noqa: BLE001
            return False

    async def get_torrent_properties(self, hash_: str, settings: QBittorrentSettings) -> QBittorrentTorrentProperties:
        return _from_json(QBittorrentTorrentProperties, await self._process_json(settings, "GET", "/api/v2/torrents/properties", params={"hash": hash_}))

    async def get_torrent_files(self, hash_: str, settings: QBittorrentSettings) -> list[QBittorrentTorrentFile]:
        return [_from_json(QBittorrentTorrentFile, f) for f in await self._process_json(settings, "GET", "/api/v2/torrents/files", params={"hash": hash_})]

    async def add_torrent_from_url(self, url: str, seed: TorrentSeedConfiguration | None, settings: QBittorrentSettings, category: str, tags: list[str]) -> None:
        data = {"urls": url, **await self._download_form(settings, category, tags)}
        if seed is not None:
            data.update(_seeding_form(seed))
        result = await self._process(settings, "POST", "/api/v2/torrents/add", data=data)
        # Note: Older qbit versions returned nothing, so we can't do != "Ok." here.
        if result.strip() == "Fails.":
            raise DownloadClientException("Download client failed to add torrent by url")

    async def add_torrent_from_file(
        self, filename: str, content: bytes, seed: TorrentSeedConfiguration | None, settings: QBittorrentSettings, category: str, tags: list[str]
    ) -> None:
        data = await self._download_form(settings, category, tags)
        if seed is not None:
            data.update(_seeding_form(seed))
        files = {"torrents": (filename, content, "application/x-bittorrent")}
        result = await self._process(settings, "POST", "/api/v2/torrents/add", data=data, files=files)
        if result.strip() == "Fails.":
            raise DownloadClientException("Download client failed to add torrent")

    async def remove_torrent(self, hash_: str, remove_data: bool, settings: QBittorrentSettings) -> None:
        data = {"hashes": hash_}
        if remove_data:
            data["deleteFiles"] = "true"
        await self._process(settings, "POST", "/api/v2/torrents/delete", data=data)

    async def set_torrent_label(self, hash_: str, label: str, settings: QBittorrentSettings) -> None:
        await self._process(settings, "POST", "/api/v2/torrents/setCategory", data={"hashes": hash_, "category": label})

    async def add_label(self, label: str, settings: QBittorrentSettings) -> None:
        await self._process(settings, "POST", "/api/v2/torrents/createCategory", data={"category": label})

    async def get_tags(self, settings: QBittorrentSettings) -> list[str]:
        return [str(t) for t in await self._process_json(settings, "GET", "/api/v2/torrents/tags")]

    async def delete_tags(self, tags: list[str], settings: QBittorrentSettings) -> None:
        """Deletes the tags themselves, which takes them off every torrent (the torrents stay)."""
        await self._process(settings, "POST", "/api/v2/torrents/deleteTags", data={"tags": ",".join(tags)})

    async def get_labels(self, settings: QBittorrentSettings) -> dict[str, QBittorrentLabel]:
        data = await self._process_json(settings, "GET", "/api/v2/torrents/categories")
        return {name: QBittorrentLabel(name=v.get("name", name), save_path=v.get("savePath", "") or "") for name, v in data.items()}

    async def set_torrent_seeding_configuration(self, hash_: str, seed: TorrentSeedConfiguration, settings: QBittorrentSettings) -> None:
        try:
            await self._process(settings, "POST", "/api/v2/torrents/setShareLimits", data={"hashes": hash_, **_seeding_form(seed, always=True)})
        except _HttpError as e:
            # setShareLimits was added in api v2.0.1 so catch it case of the unlikely event that someone has api v2.0
            if e.status_code == 404:
                return
            raise

    async def move_torrent_to_top_in_queue(self, hash_: str, settings: QBittorrentSettings) -> None:
        try:
            await self._process(settings, "POST", "/api/v2/torrents/topPrio", data={"hashes": hash_})
        except _HttpError as e:
            # qBittorrent rejects all Prio commands with 409: Conflict if Options -> BitTorrent -> Torrent Queueing is not enabled
            if e.status_code == 409:
                return
            raise

    async def set_force_start(self, hash_: str, enabled: bool, settings: QBittorrentSettings) -> None:
        await self._process(settings, "POST", "/api/v2/torrents/setForceStart", data={"hashes": hash_, "value": "true" if enabled else "false"})

    async def pause(self, hash_: str, settings: QBittorrentSettings) -> None:
        resource = "/api/v2/torrents/stop" if await self.get_api_version(settings) >= (2, 11, 0) else "/api/v2/torrents/pause"
        await self._process(settings, "POST", resource, data={"hashes": hash_})

    async def resume(self, hash_: str, settings: QBittorrentSettings) -> None:
        resource = "/api/v2/torrents/start" if await self.get_api_version(settings) >= (2, 11, 0) else "/api/v2/torrents/resume"
        await self._process(settings, "POST", resource, data={"hashes": hash_})

    async def transfer_info(self, settings: QBittorrentSettings) -> dict[str, Any]:
        """Mastarr: /transfer/info (speeds and the limits in force) and whether alternative limits are on."""
        info = dict(await self._process_json(settings, "GET", "/api/v2/transfer/info"))
        info["alt_mode"] = (await self._process(settings, "GET", "/api/v2/transfer/speedLimitsMode")).strip() == "1"
        return info

    async def toggle_speed_limits_mode(self, settings: QBittorrentSettings) -> None:
        await self._process(settings, "POST", "/api/v2/transfer/toggleSpeedLimitsMode")

    async def set_preferences(self, preferences: dict[str, Any], settings: QBittorrentSettings) -> None:
        await self._process(settings, "POST", "/api/v2/app/setPreferences", data={"json": json.dumps(preferences)})

    async def move_torrent_to_bottom_in_queue(self, hash_: str, settings: QBittorrentSettings) -> None:
        """QBitTools MoveToQueueBottomAsync. 409 means Torrent Queueing is off."""
        try:
            await self._process(settings, "POST", "/api/v2/torrents/bottomPrio", data={"hashes": hash_})
        except _HttpError as e:
            if e.status_code == 409:
                raise QueueingDisabledException("Torrent queueing is off in qBittorrent (Options > BitTorrent > Torrent Queueing)") from e
            raise

    async def _download_form(self, settings: QBittorrentSettings, category: str, tags: list[str]) -> dict[str, Any]:
        """AddTorrentDownloadFormParameters (+ the grab tag)."""
        data: dict[str, Any] = {}
        if category.strip():
            data["category"] = category
        if tags:
            data["tags"] = ",".join(tags)
        # Avoid extraneous API version check if initial state is ForceStart
        if settings.initial_state in ("start", "stop"):
            stopped = "stopped" if await self.get_api_version(settings) >= (2, 11, 0) else "paused"
            # Note: ForceStart is handled by separate api call
            data[stopped] = settings.initial_state == "stop"
        if settings.sequential_order:
            data["sequentialDownload"] = True
        if settings.first_and_last:
            data["firstLastPiecePrio"] = True
        if settings.content_layout == "original":
            data["contentLayout"] = "Original"
        elif settings.content_layout == "subfolder":
            data["contentLayout"] = "Subfolder"
        return data


class QueueingDisabledException(DownloadClientException):
    pass


class _HttpError(DownloadClientException):
    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(message)


def _seeding_form(seed: TorrentSeedConfiguration, always: bool = False) -> dict[str, Any]:
    """AddTorrentSeedingFormParameters."""
    ratio_limit = seed.ratio if seed.ratio is not None else -2
    seeding_time_limit = int(seed.seed_time.total_seconds() // 60) if seed.seed_time is not None else -2
    data: dict[str, Any] = {}
    if ratio_limit != -2 or always:
        data["ratioLimit"] = ratio_limit
    if seeding_time_limit != -2 or always:
        data["seedingTimeLimit"] = seeding_time_limit
    return data


def _form(data: dict[str, Any] | None) -> dict[str, str] | None:
    """Form values the way .NET's AddFormParameter writes them (bools as true/false)."""
    if data is None:
        return None
    return {k: ("true" if v is True else "false" if v is False else str(v)) for k, v in data.items()}


class QBittorrentProxySelector:
    """Picks the API (v2 only; see TODO) and caches the API version per host:port for 10 minutes."""

    CACHE_SECONDS = 600

    def __init__(self, proxy: QBittorrentProxyV2 | None = None) -> None:
        self.proxy_v2 = proxy or QBittorrentProxyV2()
        self._cache: dict[str, tuple[float, Version]] = {}

    async def get_proxy(self, settings: QBittorrentSettings, force: bool = False) -> QBittorrentProxyV2:
        await self.get_api_version(settings, force)
        return self.proxy_v2

    async def get_api_version(self, settings: QBittorrentSettings, force: bool = False) -> Version:
        key = f"{settings.host}_{settings.port}"
        if force:
            self._cache.pop(key, None)
        cached = self._cache.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        if await self.proxy_v2.is_api_supported(settings):
            log.debug("Using qbitTorrent API v2")
            version = await self.proxy_v2.get_api_version(settings)
            self._cache[key] = (time.monotonic() + self.CACHE_SECONDS, version)
            return version
        # TODO(ref): QBittorrentProxyV1 (qBittorrent < 4.1) is not ported; the spec asks for Web API v2.
        raise DownloadClientException("Unable to determine qBittorrent API version")

    def clear(self) -> None:
        self._cache.clear()


proxy_selector = QBittorrentProxySelector()
