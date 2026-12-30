"""A small in-memory qBittorrent Web API v2 for tests (served through httpx.MockTransport)."""

from __future__ import annotations

import json
from email.parser import BytesParser
from email.policy import default as default_policy
from typing import Any
from urllib.parse import parse_qs

import httpx

from mastarr.indexers import bencode


class FakeQBittorrent:
    def __init__(self, api_version: str = "2.11.4", username: str = "admin", password: str = "adminpass") -> None:
        self.api_version = api_version
        self.username = username
        self.password = password
        self.sid = "sid-1"
        self.preferences: dict[str, Any] = {
            "save_path": "/data/downloads",
            "dht": True,
            "queueing_enabled": True,
            "max_ratio_enabled": False,
            "max_ratio_act": 0,
        }
        self.categories: dict[str, dict[str, str]] = {}
        self.torrents: dict[str, dict[str, Any]] = {}
        self.adds: list[dict[str, Any]] = []
        self.requests: list[httpx.Request] = []
        self.logins = 0
        self.expire_session_once = False
        # Phase 5: VPN and qBittorrent tools
        self.down = False  # every request fails to connect (container stopped or hung)
        self.files: dict[str, list[dict[str, Any]]] = {}
        self.preference_sets: list[dict[str, Any]] = []
        self.bottom_moves: list[str] = []
        self.top_moves: list[str] = []
        self.alt_speed = False

    # -- helpers --

    def add_torrent(self, hash_: str, **fields: Any) -> dict[str, Any]:
        torrent = {
            "hash": hash_.lower(),
            "name": "Some.Release.2024.1080p.WEB-DL-GRP",
            "size": 1000,
            "progress": 0.5,
            "eta": 120,
            "state": "downloading",
            "category": "mastarr-movies",
            "tags": "",
            "save_path": "/data/downloads/mastarr-movies",
            "content_path": "/data/downloads/mastarr-movies/Some.Release.2024.1080p.WEB-DL-GRP",
            "ratio": 0.0,
            "ratio_limit": -2,
            "seeding_time_limit": -2,
            "inactive_seeding_time_limit": -2,
            "last_activity": 0,
            "dlspeed": 1048576,
            "upspeed": 1024,
            "num_seeds": 12,
            "num_leechs": 3,
            "added_on": 1_700_000_000,
            "downloaded": 500,
            "time_active": 600,
            "priority": 0,
        }
        torrent.update(fields)
        self.torrents[torrent["hash"]] = torrent
        return torrent

    def _form(self, request: httpx.Request) -> tuple[dict[str, str], dict[str, bytes]]:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith("multipart/form-data"):
            message = BytesParser(policy=default_policy).parsebytes(b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + request.content)
            fields: dict[str, str] = {}
            files: dict[str, bytes] = {}
            for part in message.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if part.get_filename():
                    files[name] = part.get_payload(decode=True)
                else:
                    fields[name] = part.get_content().strip()
            return fields, files
        return {k: v[0] for k, v in parse_qs(request.content.decode(), keep_blank_values=True).items()}, {}

    def _authed(self, request: httpx.Request) -> bool:
        return f"SID={self.sid}" in request.headers.get("cookie", "")

    # -- the API --

    def _hashes(self, form: dict[str, str]) -> list[str]:
        value = form["hashes"]
        return list(self.torrents) if value == "all" else [h for h in value.split("|") if h in self.torrents]

    def _move_to_bottom(self, hash_: str) -> None:
        queue = sorted((t for t in self.torrents.values() if t["priority"] > 0), key=lambda t: t["priority"])
        moved = self.torrents[hash_]
        queue.remove(moved)
        queue.append(moved)
        for i, t in enumerate(queue, start=1):
            t["priority"] = i

    def _move_to_top(self, hash_: str) -> None:
        queue = sorted((t for t in self.torrents.values() if t["priority"] > 0), key=lambda t: t["priority"])
        moved = self.torrents[hash_]
        queue.remove(moved)
        queue.insert(0, moved)
        for i, t in enumerate(queue, start=1):
            t["priority"] = i

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("Connection refused", request=request)
        self.requests.append(request)
        path = request.url.path
        if path == "/api/v2/app/webapiVersion" and not self._authed(request):
            return httpx.Response(403, text="Forbidden")
        if path == "/api/v2/auth/login":
            form, _ = self._form(request)
            self.logins += 1
            if form.get("username") == self.username and form.get("password") == self.password:
                return httpx.Response(200, text="Ok.", headers={"set-cookie": f"SID={self.sid}; HttpOnly; path=/"})
            return httpx.Response(200, text="Fails.")
        if self.expire_session_once and self._authed(request):
            self.expire_session_once = False
            self.sid = "sid-2"
        if not self._authed(request):
            return httpx.Response(403, text="Forbidden")

        if path == "/api/v2/app/webapiVersion":
            return httpx.Response(200, text=self.api_version)
        if path == "/api/v2/app/version":
            return httpx.Response(200, text="v5.0.1")
        if path == "/api/v2/app/preferences":
            return httpx.Response(200, json=self.preferences)
        if path == "/api/v2/torrents/categories":
            return httpx.Response(200, json=self.categories)
        if path == "/api/v2/torrents/tags":
            tags = {t.strip() for torrent in self.torrents.values() for t in (torrent["tags"] or "").split(",") if t.strip()}
            return httpx.Response(200, json=sorted(tags))
        if path == "/api/v2/torrents/deleteTags":
            form, _ = self._form(request)
            gone = {t.strip() for t in form["tags"].split(",")}
            for torrent in self.torrents.values():
                torrent["tags"] = ",".join(t for t in (torrent["tags"] or "").split(",") if t.strip() and t.strip() not in gone)
            return httpx.Response(200)
        if path == "/api/v2/torrents/createCategory":
            form, _ = self._form(request)
            self.categories[form["category"]] = {"name": form["category"], "savePath": ""}
            return httpx.Response(200)
        if path == "/api/v2/torrents/info":
            category = request.url.params.get("category")
            items = [t for t in self.torrents.values() if category is None or t["category"] == category]
            return httpx.Response(200, text=json.dumps(items))
        if path == "/api/v2/torrents/properties":
            t = self.torrents.get(request.url.params["hash"])
            if t is None:
                return httpx.Response(404, text="Not Found")
            return httpx.Response(200, json={"hash": t["hash"], "save_path": t["save_path"], "seeding_time": 0})
        if path == "/api/v2/torrents/files":
            return httpx.Response(200, json=self.files.get(request.url.params["hash"], []))
        if path == "/api/v2/torrents/add":
            form, files = self._form(request)
            self.adds.append({"form": form, "files": files})
            if "torrents" in files:
                hash_ = bencode.info_hash(files["torrents"])
                name = bencode.decode(files["torrents"])[b"info"][b"name"].decode()
            else:
                from mastarr.downloadclients.magnet import info_hash

                hash_ = info_hash(form["urls"]).lower()
                name = "magnet"
            stopped = form.get("stopped") == "true"
            self.add_torrent(hash_, name=name, category=form.get("category", ""), tags=form.get("tags", ""), state="stoppedDL" if stopped else "downloading", progress=0.0)
            return httpx.Response(200, text="Ok.")
        if path in ("/api/v2/torrents/stop", "/api/v2/torrents/pause"):
            form, _ = self._form(request)
            for h in self._hashes(form):
                t = self.torrents[h]
                done = t["progress"] >= 1
                t["state"] = ("stoppedUP" if done else "stoppedDL") if path.endswith("stop") else ("pausedUP" if done else "pausedDL")
            return httpx.Response(200)
        if path in ("/api/v2/torrents/start", "/api/v2/torrents/resume"):
            form, _ = self._form(request)
            for h in self._hashes(form):
                self.torrents[h]["state"] = "uploading" if self.torrents[h]["progress"] >= 1 else "downloading"
            return httpx.Response(200)
        if path == "/api/v2/app/setPreferences":
            form, _ = self._form(request)
            prefs = json.loads(form["json"])
            self.preference_sets.append(prefs)
            self.preferences.update(prefs)
            return httpx.Response(200)
        if path == "/api/v2/torrents/bottomPrio":
            if not self.preferences.get("queueing_enabled"):
                return httpx.Response(409, text="Torrent queueing is not enabled")
            form, _ = self._form(request)
            self.bottom_moves.append(form["hashes"])
            self._move_to_bottom(form["hashes"])
            return httpx.Response(200)
        if path == "/api/v2/torrents/delete":
            form, _ = self._form(request)
            for h in self._hashes(form):
                self.torrents.pop(h, None)
            return httpx.Response(200)
        if path == "/api/v2/torrents/topPrio":
            form, _ = self._form(request)
            self.top_moves.append(form["hashes"])
            if self.preferences.get("queueing_enabled") and form["hashes"] in self.torrents and self.torrents[form["hashes"]]["priority"] > 0:
                self._move_to_top(form["hashes"])
            return httpx.Response(200)
        if path == "/api/v2/transfer/info":
            speeds = list(self.torrents.values())
            return httpx.Response(200, json={"dl_info_speed": sum(t["dlspeed"] for t in speeds), "up_info_speed": sum(t["upspeed"] for t in speeds)})
        if path == "/api/v2/transfer/speedLimitsMode":
            return httpx.Response(200, text="1" if self.alt_speed else "0")
        if path == "/api/v2/transfer/toggleSpeedLimitsMode":
            self.alt_speed = not self.alt_speed
            return httpx.Response(200)
        if path in ("/api/v2/torrents/setForceStart", "/api/v2/torrents/setShareLimits", "/api/v2/torrents/setCategory"):
            return httpx.Response(200)
        return httpx.Response(404, text="Not Found")
