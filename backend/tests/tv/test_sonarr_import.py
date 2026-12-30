"""Sonarr import (spec addendum) against a fake Sonarr v3 API: series found by TVDB id, Sonarr's monitoring and files
attached to TMDB episodes, history and blocklist, naming settings, idempotent re-run."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.arrimport import common

from .conftest import profile_id, settle, tv_root, write_video

API_KEY = "sonarr-test-key"


def quality(qid: int, name: str, source: str, resolution: int) -> dict[str, Any]:
    return {"quality": {"id": qid, "name": name, "source": source, "resolution": resolution}, "revision": {"version": 1, "real": 0, "isRepack": False}}


class FakeSonarr:
    def __init__(self, items: list[dict[str, Any]], cutoff: int) -> None:
        hdtv = quality(4, "HDTV-720p", "television", 720)
        self.profiles = [{"id": 6, "name": "Sonarr Custom", "upgradeAllowed": True, "cutoff": cutoff, "items": items, "minFormatScore": 0, "cutoffFormatScore": 0, "minUpgradeFormatScore": 1, "formatItems": []}]
        self.series = [
            {
                "id": 3,
                "title": "Breaking Bad",
                "year": 2008,
                "tvdbId": 81189,
                "tmdbId": 0,
                "path": "/tv/Breaking Bad",
                "rootFolderPath": "/tv",
                "qualityProfileId": 6,
                "seriesType": "standard",
                "seasonFolder": True,
                "monitored": True,
                "monitorNewItems": "all",
                "tags": [],
                "seasons": [{"seasonNumber": 0, "monitored": False}, {"seasonNumber": 1, "monitored": True}, {"seasonNumber": 2, "monitored": False}],
                "statistics": {"episodeFileCount": 1},
            }
        ]
        self.episodes = [{"id": 100 + n, "seriesId": 3, "seasonNumber": 1, "episodeNumber": n, "monitored": n != 7, "episodeFileId": 900 if n == 1 else 0} for n in range(1, 8)]
        self.files = [{"id": 900, "seriesId": 3, "seasonNumber": 1, "relativePath": "Season 1/Breaking.Bad.S01E01.720p.HDTV.x264-CTU.mkv", "size": 10, "dateAdded": "2020-01-01T00:00:00Z", "sceneName": "Breaking.Bad.S01E01.720p.HDTV.x264-CTU", "releaseGroup": "CTU", "languages": [{"id": 1, "name": "English"}], "quality": hdtv}]
        self.history = [{"episodeId": 101, "seriesId": 3, "sourceTitle": "Breaking.Bad.S01E01.720p.HDTV.x264-CTU", "quality": hdtv, "date": "2020-01-01T00:00:00Z", "downloadId": "HASH", "eventType": "downloadFolderImported", "data": {"importedPath": "/tv/Breaking Bad/Season 1/x.mkv"}}]
        self.blocklist = [{"seriesId": 3, "episodeIds": [102], "sourceTitle": "Breaking.Bad.S01E02.720p.HDTV.x264-BAD", "quality": hdtv, "date": "2020-01-02T00:00:00Z", "protocol": "torrent", "indexer": "TL", "message": "Failed"}]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.headers.get("x-api-key") != API_KEY:
            return httpx.Response(401)
        path = request.url.path.removeprefix("/api/v3")
        paged = {"/history": self.history, "/blocklist": self.blocklist}
        if path in paged:
            return httpx.Response(200, json={"page": 1, "pageSize": 1000, "totalRecords": len(paged[path]), "records": paged[path]})
        routes = {
            "/system/status": {"appName": "Sonarr", "version": "4.0.10"},
            "/series": self.series,
            "/episode": self.episodes,
            "/episodefile": self.files,
            "/qualityprofile": self.profiles,
            "/customformat": [],
            "/tag": [],
            "/rootfolder": [{"id": 1, "path": "/tv"}],
            "/config/naming": {"renameEpisodes": True, "replaceIllegalCharacters": True, "colonReplacementFormat": 1, "multiEpisodeStyle": 0, "standardEpisodeFormat": "{Series Title} - S{season:00}E{episode:00}", "dailyEpisodeFormat": "{Series Title} - {Air-Date}", "seriesFolderFormat": "{Series Title}", "seasonFolderFormat": "Season {season:00}", "specialsFolderFormat": "Specials"},
            "/config/mediamanagement": {"autoUnmonitorPreviouslyDownloadedEpisodes": True, "createEmptySeriesFolders": False},
            "/qualitydefinition": [{"quality": {"id": 3, "name": "WEBDL-1080p"}, "title": "WEB-DL 1080p", "weight": 12, "minSize": 5, "maxSize": 100, "preferredSize": 60}],
        }
        return httpx.Response(200, json=routes[path]) if path in routes else httpx.Response(404)


@pytest.fixture
def sonarr(api: TestClient, monkeypatch: pytest.MonkeyPatch) -> FakeSonarr:
    [ours] = [p for p in api.get("/api/v1/qualityprofile").json() if p["media_type"] == "tv" and p["name"] == "HD-720p"]
    fake = FakeSonarr(ours["items"], ours["cutoff"])
    monkeypatch.setattr(common, "transport", httpx.MockTransport(fake))
    return fake


def test_sonarr_preview_and_import(api: TestClient, sonarr: FakeSonarr) -> None:
    root = tv_root(api)
    write_video(root / "Breaking Bad" / "Season 1" / "Breaking.Bad.S01E01.720p.HDTV.x264-CTU.mkv")
    body = {"app": "sonarr", "url": "sonarr:8989", "api_key": API_KEY, "path_mappings": [{"source": "/tv", "target": str(root)}]}
    preview = api.post("/api/v1/arrimport/preview", json=body).json()
    assert preview["counts"] == {"ready": 1}
    assert preview["profiles"] == [{"name": "Sonarr Custom", "action": "create"}]

    assert api.post("/api/v1/arrimport/run", json=body).status_code == 201
    done = next(c for c in settle(api) if c["name"] == "arr_import")
    assert done["message"].startswith("1 series imported, 0 failed, 1 history events, 1 blocklisted releases"), done
    [series] = api.get("/api/v1/series").json()
    assert (series["tmdb_id"], series["quality_profile_name"], series["path"]) == (1396, "Sonarr Custom", str(root / "Breaking Bad"))
    detail = api.get(f"/api/v1/series/{series['id']}").json()
    episodes = {(e["season_number"], e["episode_number"]): e for e in detail["episodes"]}
    assert episodes[(1, 1)]["has_file"] and episodes[(1, 1)]["episode_file"]["release_group"] == "CTU"
    assert episodes[(1, 1)]["monitored"] and not episodes[(1, 7)]["monitored"]
    assert [(s["season_number"], s["monitored"]) for s in detail["seasons"]] == [(0, False), (1, True), (2, False)]
    [imported] = api.get("/api/v1/history", params={"event_type": "imported"}).json()["records"]
    assert imported["data"]["imported_from"] == "sonarr"
    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert blocked["media_type"] == "tv"
    web = next(d for d in api.get("/api/v1/qualitydefinition?media_type=tv").json() if d["quality"]["id"] == 3)
    assert (web["title"], web["min_size"], web["max_size"], web["preferred_size"]) == ("WEB-DL 1080p", 5, 100, 60)
    naming = api.get("/api/v1/settings/tv_naming").json()["values"]
    assert (naming["rename_episodes"], naming["colon_replacement_format"], naming["multi_episode_style"], naming["season_folder_format"]) == (True, "dash", "extend", "Season {season:00}")

    assert api.post("/api/v1/arrimport/run", json=body).status_code == 201
    again = next(c for c in settle(api) if c["name"] == "arr_import")
    assert again["message"].startswith("0 series imported, 0 failed, 0 history events, 0 blocklisted releases")
    assert profile_id("Sonarr Custom") > 0
