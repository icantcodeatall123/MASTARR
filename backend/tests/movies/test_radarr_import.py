"""Radarr import (spec addendum) against a fake Radarr v3 API: preview, run, re-run."""

from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.arrimport import common
from mastarr.metadata import tmdb

from ..metadata.fake_tmdb import HEAT, FakeTmdb
from .conftest import write_video
from .test_api import api, fakes, root_of, settle  # noqa: F401 - fixtures

API_KEY = "radarr-test-key"

X265 = {
    "id": 5,
    "name": "x265",
    "includeCustomFormatWhenRenaming": False,
    "specifications": [
        {
            "name": "x265",
            "implementation": "ReleaseTitleSpecification",
            "negate": False,
            "required": True,
            "fields": [{"order": 0, "name": "value", "label": "Regular Expression", "value": r"[xh][ ._-]?265|\bHEVC(\b|\d)", "type": "textbox"}],
        }
    ],
}


def quality(qid: int, name: str, source: str, resolution: int) -> dict[str, Any]:
    return {"quality": {"id": qid, "name": name, "source": source, "resolution": resolution, "modifier": "none"}, "revision": {"version": 1, "real": 0, "isRepack": False}}


class FakeRadarr:
    """GET /api/v3/... with Radarr's resource shapes."""

    def __init__(self, profile_items: list[dict[str, Any]], cutoff: int, app: str = "Radarr") -> None:
        self.app = app
        self.profiles = [
            {
                "id": 4,
                "name": "HD-1080p",
                "upgradeAllowed": True,
                "cutoff": cutoff,
                "items": profile_items,
                "minFormatScore": 0,
                "cutoffFormatScore": 0,
                "minUpgradeFormatScore": 1,
                "formatItems": [{"format": 5, "name": "x265", "score": -100}],
                "language": {"id": -2, "name": "Original"},
            },
            {
                "id": 7,
                "name": "Remux Lovers",
                "upgradeAllowed": False,
                "cutoff": cutoff,
                "items": profile_items,
                "minFormatScore": 10,
                "cutoffFormatScore": 0,
                "minUpgradeFormatScore": 1,
                "formatItems": [{"format": 5, "name": "x265", "score": 50}],
                "language": {"id": 1, "name": "English"},
            },
        ]
        bluray = quality(7, "Bluray-1080p", "bluray", 1080)
        self.movies = [
            {
                "id": 11,
                "title": "Heat",
                "year": 1995,
                "tmdbId": 949,
                "path": "/movies/Heat (1995)",
                "rootFolderPath": "/movies",
                "qualityProfileId": 7,
                "monitored": True,
                "minimumAvailability": "released",
                "tags": [1],
                "added": "2023-01-02T03:04:05Z",
                "hasFile": True,
                "movieFile": {
                    "movieId": 11,
                    "relativePath": "Heat.1995.1080p.BluRay.x264-GRP.mkv",
                    "path": "/movies/Heat (1995)/Heat.1995.1080p.BluRay.x264-GRP.mkv",
                    "size": 1024,
                    "dateAdded": "2023-01-02T04:00:00Z",
                    "sceneName": "Heat.1995.1080p.BluRay.x264-GRP",
                    "releaseGroup": "GRP",
                    "edition": "",
                    "languages": [{"id": 1, "name": "English"}],
                    "quality": bluray,
                    "indexerFlags": 1,
                    "originalFilePath": "Heat.1995.1080p.BluRay.x264-GRP/Heat.1995.1080p.BluRay.x264-GRP.mkv",
                },
            },
            {
                "id": 12,
                "title": "The Matrix",
                "year": 1999,
                "tmdbId": 603,
                "path": "/movies/The Matrix (1999)",
                "rootFolderPath": "/movies",
                "qualityProfileId": 4,
                "monitored": False,
                "minimumAvailability": "announced",
                "tags": [],
                "hasFile": True,
                "movieFile": {"relativePath": "The.Matrix.1999.mkv", "quality": bluray, "languages": []},
            },
            {"id": 13, "title": "Elsewhere", "year": 2001, "tmdbId": 4242, "path": "/nas/Elsewhere (2001)", "rootFolderPath": "/nas", "qualityProfileId": 4, "hasFile": False},
        ]
        self.history = [
            {"movieId": 11, "sourceTitle": "Heat.1995.1080p.BluRay.x264-GRP", "quality": bluray, "date": "2023-01-02T03:30:00Z", "downloadId": "ABCDEF", "eventType": "grabbed", "data": {"indexer": "TorrentLeech", "releaseGroup": "GRP", "size": "1024"}},
            {"movieId": 11, "sourceTitle": "Heat.1995.1080p.BluRay.x264-GRP", "quality": bluray, "date": "2023-01-02T04:00:00Z", "downloadId": "ABCDEF", "eventType": "downloadFolderImported", "data": {"importedPath": "/movies/Heat (1995)/x.mkv"}},
            {"movieId": 99, "sourceTitle": "Unknown.Movie", "date": "2023-01-01T00:00:00Z", "eventType": "grabbed", "data": {}},
        ]
        self.blocklist = [
            {"movieId": 11, "sourceTitle": "Heat.1995.720p.HDTV.x264-BAD", "quality": quality(4, "HDTV-720p", "tv", 720), "date": "2022-12-30T00:00:00Z", "protocol": "torrent", "indexer": "TorrentLeech", "message": "Manually marked as failed", "languages": [{"id": 1, "name": "English"}]}
        ]
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.headers.get("x-api-key") != API_KEY:
            return httpx.Response(401, json={"message": "Unauthorized"})
        path = request.url.path.removeprefix("/api/v3")
        paged = {"/history": self.history, "/blocklist": self.blocklist}
        if path in paged:
            records = paged[path]
            return httpx.Response(200, json={"page": 1, "pageSize": 1000, "totalRecords": len(records), "records": records})
        routes = {
            "/system/status": {"appName": self.app, "version": "5.14.0.9383"},
            "/tag": [{"id": 1, "label": "Kids"}, {"id": 2, "label": "4k"}],
            "/customformat": [X265],
            "/qualityprofile": self.profiles,
            "/rootfolder": [{"id": 1, "path": "/movies", "accessible": True}, {"id": 2, "path": "/nas", "accessible": True}],
            "/movie": self.movies,
            "/config/naming": {"renameMovies": True, "replaceIllegalCharacters": True, "colonReplacementFormat": "dash", "standardMovieFormat": "{Movie CleanTitle} {Release Year} {Quality Title}", "movieFolderFormat": "{Movie Title} ({Release Year})"},
            "/config/mediamanagement": {"copyUsingHardlinks": True, "importExtraFiles": False, "extraFileExtensions": "srt", "downloadPropersAndRepacks": "doNotPrefer", "minimumFreeSpaceWhenImporting": 200},
            "/qualitydefinition": [{"quality": {"id": 7, "name": "Bluray-1080p"}, "title": "BD 1080p", "weight": 20, "minSize": 30, "maxSize": 900, "preferredSize": 120}],
        }
        if path in routes:
            return httpx.Response(200, json=routes[path])
        return httpx.Response(404)


@pytest.fixture
def radarr(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeRadarr:  # noqa: F811
    fake_tmdb = FakeTmdb()
    matrix = copy.deepcopy(HEAT)
    matrix.update(id=603, imdb_id="tt0133093", title="The Matrix", original_title="The Matrix", release_date="1999-03-31", external_ids={"imdb_id": "tt0133093"})
    fake_tmdb.movies[603] = matrix
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake_tmdb))
    # Radarr's profile items are the same tree as Mastarr's resource (quality ids are shared).
    [ours] = [p for p in api.get("/api/v1/qualityprofile").json() if p["media_type"] == "movie" and p["name"] == "HD-1080p"]
    fake = FakeRadarr(ours["items"], ours["cutoff"])
    monkeypatch.setattr(common, "transport", httpx.MockTransport(fake))
    return fake


def body(api: TestClient, **extra: Any) -> dict[str, Any]:  # noqa: F811
    return {"app": "radarr", "url": "radarr.local:7878", "api_key": API_KEY, "path_mappings": [{"source": "/movies", "target": str(root_of(api))}], **extra}


def test_preview_then_import(api: TestClient, radarr: FakeRadarr) -> None:  # noqa: F811
    root = root_of(api)
    write_video(root / "Heat (1995)" / "Heat.1995.1080p.BluRay.x264-GRP.mkv")

    suggest = api.post("/api/v1/arrimport/preview", json={**body(api), "path_mappings": []}).json()
    assert suggest["suggested_mappings"] == [{"source": "/movies", "target": str(root)}, {"source": "/nas", "target": ""}]

    preview = api.post("/api/v1/arrimport/preview", json=body(api)).json()
    assert preview["counts"] == {"ready": 1, "file_missing": 1, "unreachable": 1}
    assert [(m["title"], m["status"], m["target"]) for m in preview["items"]][0] == ("Heat", "ready", str(root / "Heat (1995)"))
    assert preview["formats"] == [{"name": "x265", "action": "create"}]
    assert preview["profiles"] == [{"name": "HD-1080p", "action": "replace"}, {"name": "Remux Lovers", "action": "create"}]
    assert preview["tags"] == [{"label": "Kids", "action": "create"}, {"label": "4k", "action": "create"}]
    assert [r["action"] for r in preview["root_folders"]] == ["existing", "unreachable"]
    # Nothing was written by the preview.
    assert api.get("/api/v1/movie").json() == []
    assert all(r.method == "GET" for r in radarr.requests)

    r = api.post("/api/v1/arrimport/run", json=body(api))
    assert r.status_code == 201, r.text
    assert "api_key" not in str(r.json()) and API_KEY not in str(api.get("/api/v1/command").json())
    commands = settle(api)
    done = next(c for c in commands if c["name"] == "arr_import")
    assert done["status"] == "completed", done
    assert done["message"].startswith("2 movies imported, 0 failed, 2 history events, 1 blocklisted releases")

    movies = {m["title"]: m for m in api.get("/api/v1/movie").json()}
    assert set(movies) == {"Heat", "The Matrix"}
    heat = movies["Heat"]
    assert heat["path"] == str(root / "Heat (1995)")
    assert heat["quality_profile_name"] == "Remux Lovers" and heat["monitored"] is True
    assert heat["added"].startswith("2023-01-02T03:04:05")
    tags = {t["id"]: t["label"] for t in api.get("/api/v1/tags").json()}
    assert [tags[t] for t in heat["tags"]] == ["kids"]
    file = heat["movie_file"]
    assert (file["relative_path"], file["quality"]["quality"]["name"], file["release_group"], file["languages"]) == ("Heat.1995.1080p.BluRay.x264-GRP.mkv", "Bluray-1080p", "GRP", ["English"])
    matrix = movies["The Matrix"]
    assert (matrix["has_file"], matrix["monitored"], matrix["minimum_availability"], matrix["quality_profile_name"]) == (False, False, "announced", "HD-1080p")

    profiles = {p["name"]: p for p in api.get("/api/v1/qualityprofile").json() if p["media_type"] == "movie"}
    assert profiles["Remux Lovers"]["min_format_score"] == 10 and profiles["Remux Lovers"]["language"] == 1
    assert [(f["name"], f["score"]) for f in profiles["HD-1080p"]["format_items"]] == [("x265", -100)]
    assert profiles["HD-1080p"]["upgrade_allowed"] is True

    history = api.get("/api/v1/history", params={"movie_id": heat["id"]}).json()["records"]
    assert [(h["event_type"], h["data"].get("release_group")) for h in history] == [("imported", None), ("grabbed", "GRP")]
    assert history[0]["data"]["imported_path"] == "/movies/Heat (1995)/x.mkv"
    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert (blocked["source_title"], blocked["movie_id"]) == ("Heat.1995.720p.HDTV.x264-BAD", heat["id"])

    naming = api.get("/api/v1/settings/naming").json()["values"]
    assert (naming["rename_movies"], naming["colon_replacement_format"]) == (True, "dash")
    # quality definition titles and sizes come over; sizes beyond Mastarr's slider range are clamped
    bluray = next(d for d in api.get("/api/v1/qualitydefinition?media_type=movie").json() if d["quality"]["id"] == 7)
    assert (bluray["title"], bluray["min_size"], bluray["preferred_size"]) == ("BD 1080p", 30, 120)
    assert bluray["max_size"] <= 900
    media = api.get("/api/v1/settings/media_management").json()["values"]
    assert (media["import_extra_files"], media["download_propers_and_repacks"], media["minimum_free_space_when_importing"]) == (False, "doNotPrefer", 200)

    # Running it again brings nothing over twice.
    assert api.post("/api/v1/arrimport/run", json=body(api)).status_code == 201
    again = next(c for c in settle(api) if c["name"] == "arr_import")
    assert again["message"].startswith("0 movies imported, 0 failed, 0 history events, 0 blocklisted releases")


def test_connection_errors(api: TestClient, radarr: FakeRadarr) -> None:  # noqa: F811
    r = api.post("/api/v1/arrimport/preview", json=body(api, api_key="wrong"))
    assert (r.status_code, r.json()["detail"]) == (502, "The API key was rejected (401)")
    radarr.app = "Sonarr"
    r = api.post("/api/v1/arrimport/preview", json=body(api))
    assert r.json()["detail"] == "That address isn't Radarr (it says Sonarr)"


def test_path_mapping() -> None:
    mappings = [common.PathMapping("/movies", "/data/media/movies"), common.PathMapping("/movies/4k", "/data/media/movies-4k"), common.PathMapping("M:\\", "/data/m")]
    assert common.map_path("/movies/Heat (1995)", mappings) == "/data/media/movies/Heat (1995)"
    assert common.map_path("/movies/4k/Heat (1995)", mappings) == "/data/media/movies-4k/Heat (1995)"
    assert common.map_path("/moviesX/Heat", mappings) == "/moviesX/Heat"
    assert common.map_path("M:\\Films\\Heat", mappings) == "/data/m/Films/Heat"
    assert common.map_path("/movies/Heat", [common.PathMapping("/movies", "D:\\Media")]) == "D:\\Media\\Heat"
    assert common.snake("ReleaseGroup") == common.snake("releaseGroup") == "release_group"
