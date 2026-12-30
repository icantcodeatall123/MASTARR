"""In-memory plex.tv and Plex Media Server for the Plex tests (httpx.MockTransport handlers)."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

OWNER_TOKEN = "plex-owner-token"
SERVER_TOKEN = "plex-server-token"
LAN = "192.168.1.10"


class FakePlexTv:
    """plex.tv: pins, the account, resources (servers) and shared users."""

    def __init__(self) -> None:
        self.pin_token: str | None = None
        self.pin_expired = False
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/v2/pins" and request.method == "POST":
            return httpx.Response(201, json={"id": 42, "code": "pin-code-42"})
        if path == "/api/v2/pins/42":
            if self.pin_expired:
                return httpx.Response(404)
            return httpx.Response(200, json={"id": 42, "code": "pin-code-42", "authToken": self.pin_token})
        if request.headers.get("X-Plex-Token") != OWNER_TOKEN:
            return httpx.Response(401)
        if path == "/users/account.json":
            return httpx.Response(
                200,
                json={"user": {"id": 1001, "uuid": "owner-uuid", "username": "owner", "email": "owner@example.com", "title": "owner", "thumb": "https://plex.tv/users/owner/avatar", "authToken": OWNER_TOKEN}},
            )
        if path == "/api/resources":
            return httpx.Response(
                200,
                text=f"""<MediaContainer size="2">
<Device name="Home Server" product="Plex Media Server" provides="server" owned="1" clientIdentifier="machine-1" accessToken="{SERVER_TOKEN}" publicAddress="203.0.113.5">
  <Connection protocol="https" address="{LAN}" port="32400" uri="https://192-168-1-10.abc.plex.direct:32400" local="1"/>
  <Connection protocol="https" address="203.0.113.5" port="32400" uri="https://203-0-113-5.abc.plex.direct:32400" local="0"/>
</Device>
<Device name="Phone" product="Plex for Android" provides="player" owned="1" clientIdentifier="phone-1"/>
</MediaContainer>""",
            )
        if path == "/api/users":
            return httpx.Response(
                200,
                text="""<MediaContainer><User id="2002" title="friend" username="friend" email="friend@example.com"><Server machineIdentifier="machine-1" name="Home Server"/></User>
<User id="3003" title="other" username="other"><Server machineIdentifier="machine-9"/></User></MediaContainer>""",
            )
        if path == "/api/v2/ping":
            return httpx.Response(200, json={"pong": True})
        return httpx.Response(404)


def _movie(key: str, title: str, guid: str, guids: list[str], added: int) -> dict[str, Any]:
    return {"ratingKey": key, "guid": guid, "title": title, "type": "movie", "addedAt": added, "Guid": [{"id": g} for g in guids], "Media": [{"videoResolution": "1080"}]}


class FakePlexServer:
    """A Plex Media Server reachable at http(s)://192.168.1.10:32400 only."""

    def __init__(self) -> None:
        now = int(time.time())
        self.movies: list[dict[str, Any]] = [
            _movie("101", "Heat", "plex://movie/5d776825880197001ec9038e", ["imdb://tt0113277", "tmdb://949"], now - 86400 * 30),
            _movie("102", "Pulp Fiction", "com.plexapp.agents.themoviedb://680?lang=en", [], now - 86400 * 20),
            _movie("103", "Home Movie", "local://103", [], now - 86400 * 10),
        ]
        self.show = {
            "ratingKey": "201",
            "guid": "plex://show/5d9c086c46115600200aa2fe",
            "title": "Breaking Bad",
            "type": "show",
            "addedAt": now - 86400 * 5,
            "Guid": [{"id": "tvdb://81189"}, {"id": "tmdb://1396"}],
        }
        # season index -> episode count on disk
        self.seasons = {1: 7, 2: 5}
        self.refreshed: list[tuple[str, str]] = []
        self.requests: list[httpx.Request] = []
        # Server Stats: what's playing, the play history (newest first), accounts, devices, and items by rating key
        self.sessions: list[dict[str, Any]] = []
        self.terminated: list[tuple[str, str]] = []
        self.plex_pass = True
        self.history: list[dict[str, Any]] = []
        self.accounts: list[dict[str, Any]] = [{"id": 1, "name": "owner"}]
        self.devices: list[dict[str, Any]] = []
        self.items: dict[str, dict[str, Any]] = {}

    def _episodes(self, season: int) -> list[dict[str, Any]]:
        return [{"ratingKey": f"4{season}{n:02d}", "type": "episode", "index": n, "parentIndex": season, "title": f"Episode {n}", "Media": []} for n in range(1, self.seasons[season] + 1)]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host != LAN:
            raise httpx.ConnectError("Connection refused", request=request)
        if request.headers.get("X-Plex-Token") not in (OWNER_TOKEN, SERVER_TOKEN):
            return httpx.Response(401)
        path, params = request.url.path, request.url.params
        if path == "/":
            return self._json({"machineIdentifier": "machine-1", "friendlyName": "Home Server", "version": "1.41.0.8992"})
        if path == "/library/sections":
            return self._json(
                {
                    "Directory": [
                        {"key": "1", "title": "Movies", "type": "movie", "agent": "tv.plex.agents.movie", "Location": [{"path": "/plex/movies"}]},
                        {"key": "2", "title": "TV Shows", "type": "show", "agent": "tv.plex.agents.series", "Location": [{"path": "/plex/tv"}]},
                        {"key": "3", "title": "Home Videos", "type": "movie", "agent": "com.plexapp.agents.none", "Location": [{"path": "/plex/home"}]},
                        {"key": "4", "title": "Music", "type": "artist", "agent": "tv.plex.agents.music", "Location": [{"path": "/plex/music"}]},
                    ]
                }
            )
        if path == "/library/sections/1/all":
            items = self.movies
            if "addedAt>>" in params:
                since = int(params["addedAt>>"])
                items = [m for m in items if m["addedAt"] >= since]
            start = int(request.headers.get("X-Plex-Container-Start", 0))
            size = int(request.headers.get("X-Plex-Container-Size", 50))
            return self._json({"totalSize": len(items), "Metadata": items[start : start + size]})
        if path == "/library/sections/2/all":
            if params.get("type") == "4":  # recently added: episodes
                since = int(params["addedAt>>"])
                show = self.show
                items = [{**e, "grandparentRatingKey": "201", "parentRatingKey": f"30{s}", "addedAt": show["addedAt"]} for s in self.seasons for e in self._episodes(s)] if show["addedAt"] >= since else []
                return self._json({"totalSize": len(items), "Metadata": items})
            return self._json({"totalSize": 1, "Metadata": [self.show]})
        if path == "/library/metadata/201":
            item = {**self.show}
            if params.get("includeChildren") == "1":
                item["Children"] = {"Metadata": [{"ratingKey": f"30{s}", "index": s, "type": "season"} for s in self.seasons]}
            return self._json({"Metadata": [item]})
        if path.startswith("/library/metadata/30") and path.endswith("/children"):
            season = int(path.split("/")[3][2:])
            return self._json({"Metadata": self._episodes(season)})
        if path.startswith("/library/sections/") and path.endswith("/refresh"):
            self.refreshed.append((path.split("/")[3], params["path"]))
            return httpx.Response(200)
        if path == "/status/sessions/terminate":
            if not self.plex_pass:
                return httpx.Response(403)
            self.terminated.append((params["sessionId"], params["reason"]))
            return httpx.Response(200)
        if path == "/status/sessions":
            return self._json({"size": len(self.sessions), "Metadata": self.sessions})
        if path == "/status/sessions/history/all":
            start = int(request.headers.get("X-Plex-Container-Start", 0))
            size = int(request.headers.get("X-Plex-Container-Size", 50))
            return self._json({"totalSize": len(self.history), "Metadata": self.history[start : start + size]})
        if path == "/accounts":
            return self._json({"Account": self.accounts})
        if path == "/devices":
            return self._json({"Device": self.devices})
        if path.startswith("/library/metadata/") and path.count("/") == 3:
            keys = path.rsplit("/", 1)[1].split(",")
            return self._json({"Metadata": [self.items[k] for k in keys if k in self.items]})
        if path == "/photo/:/transcode":
            return httpx.Response(200, content=b"JFIF poster", headers={"content-type": "image/jpeg"})
        return httpx.Response(404)

    @staticmethod
    def _json(container: dict[str, Any]) -> httpx.Response:
        return httpx.Response(200, content=json.dumps({"MediaContainer": container}), headers={"content-type": "application/json"})
