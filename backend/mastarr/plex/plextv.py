"""plex.tv: the OAuth PIN flow, the account, its servers and its shared users.

Ported from Seerr server/api/plextv.ts (getUser, getDevices, getUsers, checkUserAccess, pingToken) and the PIN flow of
src/utils/plex.ts (POST /api/v2/pins?strong=true, the app.plex.tv/auth URL with the device context, then polling the
pin until it carries an authToken). Mastarr runs the PIN calls on the server so the token never passes through the
browser. The watchlist calls are in `plex.watchlist`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

PLEX_TV = "https://plex.tv"
AUTH_APP = "https://app.plex.tv/auth/#!?"
PRODUCT = "Mastarr"

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


class PlexTvError(Exception):
    pass


def headers(client_id: str, token: str | None = None) -> dict[str, str]:
    """The X-Plex headers Seerr's PlexOAuth sends (Mastarr as the product)."""
    out = {
        "Accept": "application/json",
        "X-Plex-Product": PRODUCT,
        "X-Plex-Version": __version__,
        "X-Plex-Client-Identifier": client_id,
        "X-Plex-Model": "Plex OAuth",
        "X-Plex-Platform": "Web",
        "X-Plex-Device": "Mastarr",
        "X-Plex-Device-Name": "Mastarr",
        "X-Plex-Language": "en",
    }
    if token:
        out["X-Plex-Token"] = token
    return out


def _client(client_id: str, token: str | None = None, timeout: float = 15.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=PLEX_TV, transport=transport, verify=ssl_context(), timeout=timeout, headers=headers(client_id, token))


@dataclass
class Pin:
    id: int
    code: str
    auth_url: str
    auth_token: str | None = None
    expired: bool = False


def auth_url(client_id: str, code: str, forward_url: str | None = None) -> str:
    """The app.plex.tv sign-in page for a PIN (PlexOAuth.login)."""
    h = headers(client_id)
    params = {
        "clientID": client_id,
        "context[device][product]": h["X-Plex-Product"],
        "context[device][version]": h["X-Plex-Version"],
        "context[device][platform]": h["X-Plex-Platform"],
        "context[device][platformVersion]": "",
        "context[device][device]": h["X-Plex-Device"],
        "context[device][deviceName]": h["X-Plex-Device-Name"],
        "context[device][model]": h["X-Plex-Model"],
        "context[device][layout]": "desktop",
        "code": code,
    }
    if forward_url:
        params["forwardUrl"] = forward_url
    return AUTH_APP + "&".join(f"{quote(k, safe='')}={quote(v, safe='')}" for k, v in params.items())


async def create_pin(client_id: str, forward_url: str | None = None) -> Pin:
    async with _client(client_id) as client:
        r = await client.post("/api/v2/pins", params={"strong": "true"})
    if r.status_code >= 400:
        raise PlexTvError(f"plex.tv refused the sign-in request ({r.status_code})")
    data = r.json()
    return Pin(int(data["id"]), str(data["code"]), auth_url(client_id, str(data["code"]), forward_url))


async def check_pin(client_id: str, pin_id: int) -> Pin:
    """One poll of the pin: its token once the user has signed in, or `expired`."""
    async with _client(client_id) as client:
        r = await client.get(f"/api/v2/pins/{pin_id}")
    if r.status_code == 404:
        return Pin(pin_id, "", "", expired=True)
    if r.status_code >= 400:
        raise PlexTvError(f"plex.tv didn't answer the sign-in check ({r.status_code})")
    data = r.json()
    return Pin(pin_id, str(data.get("code") or ""), "", auth_token=data.get("authToken") or None, expired=bool(data.get("expired")))


@dataclass
class PlexAccount:
    id: int
    uuid: str
    username: str
    email: str | None
    title: str
    thumb: str | None
    auth_token: str


async def get_user(client_id: str, token: str) -> PlexAccount:
    """getUser: GET /users/account.json."""
    async with _client(client_id, token) as client:
        r = await client.get("/users/account.json")
    if r.status_code in (401, 403):
        raise PlexTvError("Invalid auth token")
    if r.status_code >= 400:
        raise PlexTvError(f"plex.tv returned {r.status_code} for the account")
    user = r.json()["user"]
    return PlexAccount(
        id=int(user["id"]),
        uuid=str(user.get("uuid") or ""),
        username=user.get("username") or user.get("title") or "",
        email=user.get("email") or None,
        title=user.get("title") or user.get("username") or "",
        thumb=user.get("thumb") or None,
        auth_token=user.get("authToken") or token,
    )


@dataclass
class PlexConnection:
    protocol: str
    address: str
    port: int
    uri: str
    local: bool
    status: int | None = None
    message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


@dataclass
class PlexDevice:
    name: str
    product: str
    client_identifier: str
    provides: list[str]
    owned: bool
    access_token: str | None
    public_address: str | None
    connections: list[PlexConnection] = field(default_factory=list)


def _flag(value: str | None) -> bool:
    return value == "1"


async def get_devices(client_id: str, token: str) -> list[PlexDevice]:
    """getDevices: GET /api/resources?includeHttps=1 (XML)."""
    async with _client(client_id, token) as client:
        r = await client.get("/api/resources", params={"includeHttps": "1"}, headers={"Accept": "application/xml"})
    if r.status_code >= 400:
        raise PlexTvError("Invalid auth token")
    root = ElementTree.fromstring(r.text)
    devices = []
    for d in root.iter("Device"):
        a = d.attrib
        connections = [
            PlexConnection(c.get("protocol", "http"), c.get("address", ""), int(c.get("port") or 32400), c.get("uri", ""), _flag(c.get("local")))
            for c in d.iter("Connection")
        ]
        devices.append(
            PlexDevice(
                name=a.get("name", ""),
                product=a.get("product", ""),
                client_identifier=a.get("clientIdentifier", ""),
                provides=(a.get("provides") or "").split(","),
                owned=_flag(a.get("owned")),
                access_token=a.get("accessToken"),
                public_address=a.get("publicAddress"),
                connections=connections,
            )
        )
    return devices


def with_direct_connections(device: PlexDevice) -> list[PlexConnection]:
    """The settings route's plex.direct handling: for each connection whose URI host isn't its address, also offer the
    address itself (over HTTP), as Seerr does."""
    out = list(device.connections)
    for c in device.connections:
        host = urlsplit(c.uri).hostname or ""
        if host and host != c.address:
            out.append(PlexConnection(c.protocol, host, c.port, c.uri, c.local))
            c.protocol = "http"
    return out


async def get_shared_users(client_id: str, token: str) -> list[dict[str, Any]]:
    """getUsers: GET /api/users (XML), each with the servers shared with them."""
    async with _client(client_id, token) as client:
        r = await client.get("/api/users", headers={"Accept": "application/xml"})
    if r.status_code >= 400:
        raise PlexTvError(f"plex.tv returned {r.status_code} for the shared users")
    root = ElementTree.fromstring(r.text)
    return [
        {
            "id": int(u.get("id") or 0),
            "title": u.get("title") or "",
            "username": u.get("username") or "",
            "email": u.get("email") or None,
            "thumb": u.get("thumb") or None,
            "servers": [s.get("machineIdentifier") for s in u.iter("Server")],
        }
        for u in root.iter("User")
    ]


async def check_user_access(client_id: str, owner_token: str, machine_id: str, plex_user_id: int) -> bool:
    """checkUserAccess: is the user on the owner's shared list with the selected server? Never raises."""
    try:
        if not machine_id:
            raise PlexTvError("Plex is not configured!")
        users = await get_shared_users(client_id, owner_token)
        user = next((u for u in users if u["id"] == plex_user_id), None)
        if user is None:
            raise PlexTvError("This user does not exist on the main Plex account's shared list")
        return machine_id in user["servers"]
    except (PlexTvError, httpx.HTTPError, ElementTree.ParseError) as e:
        log.error("Error checking user access: %s", e)
        return False


async def ping(client_id: str, token: str) -> bool:
    """pingToken: keeps the token alive (the daily Plex Refresh Token job)."""
    try:
        async with _client(client_id, token) as client:
            r = await client.get("/api/v2/ping")
        return r.status_code < 400 and bool(r.json().get("pong"))
    except (httpx.HTTPError, ValueError) as e:
        log.error("Failed to ping token: %s", e)
        return False
