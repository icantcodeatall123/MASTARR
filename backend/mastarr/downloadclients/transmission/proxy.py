"""Transmission's RPC.

Ported from Radarr src/NzbDrone.Core/Download/Clients/Transmission/{TransmissionProxy,TransmissionTorrent,
TransmissionConfig,TransmissionTorrentStatus,TransmissionException}.cs. The session id is cached per URL and password;
a 409 fetches a new one and retries once, as in ProcessRequest/AuthenticateClient.
Start/stop and the live queue fields are Mastarr additions for the queue page.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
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
from mastarr.downloadclients.settings import TransmissionSettings

log = logging.getLogger(__name__)

TIMEOUT = 30.0
VERSION_CACHE_SECONDS = 6 * 3600
# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class TransmissionException(DownloadClientException):
    pass


class TransmissionTorrentStatus(IntEnum):
    STOPPED = 0
    CHECK_WAIT = 1
    CHECK = 2
    QUEUED = 3
    DOWNLOADING = 4
    SEEDING_WAIT = 5
    SEEDING = 6


@dataclass
class TransmissionTorrent:
    id: int = 0
    hash_string: str = ""
    name: str = ""
    download_dir: str = ""
    total_size: int = 0
    left_until_done: int = 0
    is_finished: bool = False
    labels: list[str] = field(default_factory=list)
    eta: int = -1
    status: int = TransmissionTorrentStatus.STOPPED
    seconds_downloading: int = 0
    seconds_seeding: int = 0
    error_string: str = ""
    downloaded_ever: int = 0
    uploaded_ever: int = 0
    seed_ratio_limit: float = 0.0
    seed_ratio_mode: int = 0
    seed_idle_limit: int = 0
    seed_idle_mode: int = 0
    file_count: int = 0
    # Mastarr: the live queue
    percent_done: float = 0.0
    metadata_percent_complete: float = 1.0
    rate_download: int = 0
    rate_upload: int = 0
    peers_sending_to_us: int | None = None
    peers_getting_from_us: int | None = None
    added_date: int | None = None
    queue_position: int | None = None


# torrent-get fields and where they go
_TORRENT_FIELDS = {
    "id": "id",
    "hashString": "hash_string",  # Unique torrent ID. Use this instead of the client id?
    "name": "name",
    "downloadDir": "download_dir",
    "totalSize": "total_size",
    "leftUntilDone": "left_until_done",
    "isFinished": "is_finished",
    "eta": "eta",
    "status": "status",
    "secondsDownloading": "seconds_downloading",
    "secondsSeeding": "seconds_seeding",
    "errorString": "error_string",
    "uploadedEver": "uploaded_ever",
    "downloadedEver": "downloaded_ever",
    "seedRatioLimit": "seed_ratio_limit",
    "seedRatioMode": "seed_ratio_mode",
    "seedIdleLimit": "seed_idle_limit",
    "seedIdleMode": "seed_idle_mode",
    "fileCount": "file_count",  # Vuze
    "file-count": "file_count",
    "labels": "labels",
    "percentDone": "percent_done",
    "metadataPercentComplete": "metadata_percent_complete",
    "rateDownload": "rate_download",
    "rateUpload": "rate_upload",
    "peersSendingToUs": "peers_sending_to_us",
    "peersGettingFromUs": "peers_getting_from_us",
    "addedDate": "added_date",
    "queuePosition": "queue_position",
}


@dataclass
class TransmissionConfig:
    rpc_version: str = ""
    version: str = ""
    download_dir: str = ""
    seed_ratio_limit: float = 0.0
    seed_ratio_limited: bool = False
    idle_seeding_limit: int = 0
    idle_seeding_limit_enabled: bool = False


_CONFIG_FIELDS = {
    "rpc-version": "rpc_version",
    "version": "version",
    "download-dir": "download_dir",
    "seedRatioLimit": "seed_ratio_limit",
    "seedRatioLimited": "seed_ratio_limited",
    "idle-seeding-limit": "idle_seeding_limit",
    "idle-seeding-limit-enabled": "idle_seeding_limit_enabled",
}


def _torrent(data: dict[str, Any]) -> TransmissionTorrent:
    values = {_TORRENT_FIELDS[k]: v for k, v in data.items() if k in _TORRENT_FIELDS and v is not None}
    values["labels"] = list(values.get("labels") or [])
    return TransmissionTorrent(**values)


class TransmissionProxy:
    def __init__(self) -> None:
        self._session_ids: dict[str, str] = {}
        self._versions: dict[str, tuple[float, str]] = {}

    # -- plumbing --

    @staticmethod
    def base_url(settings: TransmissionSettings) -> str:
        """HttpRequestBuilder.BuildBaseUrl + Resource("rpc")."""
        scheme = "https" if settings.use_ssl else "http"
        url_base = settings.url_base.strip().strip("/")
        return f"{scheme}://{settings.host}:{settings.port}" + (f"/{url_base}" if url_base else "") + "/rpc"

    @staticmethod
    def _auth(settings: TransmissionSettings) -> httpx.BasicAuth | None:
        if not (settings.username.strip() or settings.password.strip()):
            return None
        return httpx.BasicAuth(settings.username, settings.password)

    async def _post(self, settings: TransmissionSettings, body: dict[str, Any] | None, session_id: str | None) -> httpx.Response:
        client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
        headers = {"User-Agent": f"Mastarr/{__version__}", "Accept": "application/json"}
        if session_id:
            headers["X-Transmission-Session-Id"] = session_id
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False, **client_args) as client:
            if body is None:
                return await client.get(self.base_url(settings), headers=headers, auth=self._auth(settings))
            return await client.post(self.base_url(settings), content=json.dumps(body), headers={**headers, "Content-Type": "application/json"}, auth=self._auth(settings))

    def _auth_key(self, settings: TransmissionSettings) -> str:
        return f"{self.base_url(settings)}:{hashlib.sha256(settings.password.encode()).hexdigest()}"

    async def _session_id(self, settings: TransmissionSettings, reauthenticate: bool = False) -> str:
        """AuthenticateClient: Transmission answers 409 with the session id to send."""
        key = self._auth_key(settings)
        session_id = self._session_ids.get(key)
        if session_id is None or reauthenticate:
            self._session_ids.pop(key, None)
            response = await self._post(settings, None, None)
            if response.status_code == 301:
                raise DownloadClientException(f"Remote site redirected to {response.headers.get('Location')}")
            if response.status_code == 403:
                raise DownloadClientException("Failed to authenticate with Transmission. It may be necessary to add Mastarr's IP address to RPC whitelist.")
            if response.status_code != 409:
                raise DownloadClientAuthenticationException("Failed to authenticate with Transmission.")
            session_id = response.headers.get("X-Transmission-Session-Id")
            if session_id is None:
                raise DownloadClientException("Remote host did not return a Session Id.")
            log.debug("Transmission authentication succeeded.")
            self._session_ids[key] = session_id
        return session_id

    async def process_request(self, action: str, arguments: dict[str, Any] | None, settings: TransmissionSettings) -> dict[str, Any]:
        """ProcessRequest: the response's arguments."""
        body: dict[str, Any] = {"method": action}
        if arguments is not None:
            body["arguments"] = arguments
        try:
            response = await self._post(settings, body, await self._session_id(settings))
            if response.status_code == 409:
                response = await self._post(settings, body, await self._session_id(settings, reauthenticate=True))
            elif response.status_code == 401:
                raise DownloadClientAuthenticationException("User authentication failed.")
        except httpx.ConnectError as e:
            if "CERTIFICATE" in str(e).upper():
                raise DownloadClientUnavailableException("Unable to connect to Transmission, certificate validation failed.") from e
            raise DownloadClientUnavailableException("Unable to connect to Transmission, please check your settings") from e
        except httpx.HTTPError as e:
            raise DownloadClientException("Unable to connect to Transmission, please check your settings") from e
        try:
            result = json.loads(response.text)
        except json.JSONDecodeError:
            result = None
        if not isinstance(result, dict):
            raise TransmissionException("Unexpected response")
        if result.get("result") != "success":
            raise TransmissionException(str(result.get("result")))
        return result.get("arguments") or {}

    # -- API --

    async def get_torrents(self, hash_strings: list[str] | None, settings: TransmissionSettings) -> list[TransmissionTorrent]:
        arguments: dict[str, Any] = {"fields": list(_TORRENT_FIELDS)}
        if hash_strings is not None:
            arguments["ids"] = hash_strings
        result = await self.process_request("torrent-get", arguments, settings)
        return [_torrent(t) for t in result.get("torrents") or []]

    async def add_torrent_from_url(self, torrent_url: str, download_directory: str | None, label: str, settings: TransmissionSettings) -> None:
        await self._add({"filename": torrent_url}, download_directory, label, settings)

    async def add_torrent_from_data(self, torrent_data: bytes, download_directory: str | None, label: str, settings: TransmissionSettings) -> None:
        await self._add({"metainfo": base64.b64encode(torrent_data).decode("ascii")}, download_directory, label, settings)

    async def _add(self, arguments: dict[str, Any], download_directory: str | None, label: str, settings: TransmissionSettings) -> None:
        arguments["paused"] = settings.add_paused
        if download_directory and download_directory.strip():
            arguments["download-dir"] = download_directory
        if label.strip():
            arguments["labels"] = [label]
        await self.process_request("torrent-add", arguments, settings)

    async def set_torrent_seeding_configuration(self, hash_: str, seed: TorrentSeedConfiguration | None, settings: TransmissionSettings) -> None:
        if seed is None:
            return
        arguments: dict[str, Any] = {"ids": [hash_]}
        if seed.ratio is not None:
            arguments["seedRatioLimit"] = seed.ratio
            arguments["seedRatioMode"] = 1
        if seed.seed_time is not None:
            arguments["seedIdleLimit"] = int(seed.seed_time.total_seconds() // 60)
            arguments["seedIdleMode"] = 1
        # Avoid extraneous request if no limits are to be set
        if list(arguments) == ["ids"]:
            return
        await self.process_request("torrent-set", arguments, settings)

    async def get_config(self, settings: TransmissionSettings) -> TransmissionConfig:
        result = await self.process_request("session-get", None, settings)
        return TransmissionConfig(**{_CONFIG_FIELDS[k]: v for k, v in result.items() if k in _CONFIG_FIELDS and v is not None})

    async def get_client_version(self, settings: TransmissionSettings, force: bool = False) -> str:
        key = self._auth_key(settings)
        cached = self._versions.get(key)
        if cached and cached[0] > time.monotonic() and not force:
            return cached[1]
        version = (await self.get_config(settings)).version
        self._versions[key] = (time.monotonic() + VERSION_CACHE_SECONDS, version)
        return version

    async def remove_torrent(self, hash_string: str, remove_data: bool, settings: TransmissionSettings) -> None:
        await self.process_request("torrent-remove", {"ids": [hash_string], "delete-local-data": remove_data}, settings)

    async def set_torrent_labels(self, hash_: str, labels: list[str], settings: TransmissionSettings) -> None:
        await self.process_request("torrent-set", {"ids": [hash_], "labels": labels}, settings)

    async def start(self, hash_strings: list[str], settings: TransmissionSettings) -> None:
        await self.process_request("torrent-start", {"ids": hash_strings}, settings)

    async def stop(self, hash_strings: list[str], settings: TransmissionSettings) -> None:
        await self.process_request("torrent-stop", {"ids": hash_strings}, settings)

    # Mastarr: the queue page's queue order, pause all and the transfer panel (no "ids": every torrent)
    async def move_to_top(self, hash_strings: list[str], settings: TransmissionSettings) -> None:
        await self.process_request("queue-move-top", {"ids": hash_strings}, settings)

    async def start_all(self, settings: TransmissionSettings) -> None:
        await self.process_request("torrent-start", {}, settings)

    async def stop_all(self, settings: TransmissionSettings) -> None:
        await self.process_request("torrent-stop", {}, settings)

    async def session(self, settings: TransmissionSettings) -> dict[str, Any]:
        return await self.process_request("session-get", None, settings)

    async def session_stats(self, settings: TransmissionSettings) -> dict[str, Any]:
        return await self.process_request("session-stats", None, settings)

    async def set_session(self, values: dict[str, Any], settings: TransmissionSettings) -> None:
        await self.process_request("session-set", values, settings)



proxy = TransmissionProxy()
