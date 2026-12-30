"""The Radarr/Sonarr-compatible API (mastarr/api/arrcompat.py): what Overseerr and Homepage ask for."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from .conftest import profile_id, settle, tv_root


def test_answers_as_radarr_with_the_api_key(api: TestClient, tmp_path: Path) -> None:
    key = api.get("/api/v1/settings/general/api-key").json()["api_key"]
    movies_root = tmp_path / "media" / "movies"
    movies_root.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(movies_root)}).status_code == 201
    api.post("/api/v1/auth/logout")
    api.cookies.clear()
    headers = {"X-Api-Key": key}
    api.headers.pop("X-Api-Key", None)

    assert api.get("/radarr/api/v3/system/status").status_code == 401
    status = api.get("/radarr/api/v3/system/status", headers=headers).json()
    assert status["appName"] == "Radarr" and status["version"].startswith("5.")
    profiles = api.get("/radarr/api/v3/qualityprofile", headers=headers).json()
    hd = next(p["id"] for p in profiles if p["name"] == "HD-1080p")
    [root] = api.get(f"/radarr/api/v3/rootfolder?apikey={key}").json()
    assert root["path"] == str(movies_root)

    # Overseerr: look the movie up, add it with a search, find it by TMDB id
    [found] = api.get("/radarr/api/v3/movie/lookup", params={"term": "tmdb:949"}, headers=headers).json()
    assert (found["id"], found["title"]) == (0, "Heat")
    body = {"tmdbId": 949, "title": "Heat", "qualityProfileId": hd, "rootFolderPath": root["path"], "monitored": True, "minimumAvailability": "released", "tags": [], "addOptions": {"searchForMovie": False}}
    added = api.post("/radarr/api/v3/movie", json=body, headers=headers)
    assert added.status_code == 201, added.text
    movie = added.json()
    assert (movie["tmdbId"], movie["qualityProfileId"], movie["hasFile"], movie["monitored"]) == (949, hd, False, True)
    [same] = api.get("/radarr/api/v3/movie", params={"tmdbId": 949}, headers=headers).json()
    assert same["id"] == movie["id"] and same["path"].endswith("Heat (1995)")
    assert api.get("/radarr/api/v3/movie/lookup", params={"term": "tmdb:949"}, headers=headers).json()[0]["id"] == movie["id"]

    # Homepage: the library, the queue and what's missing
    assert len(api.get("/radarr/api/v3/movie", headers=headers).json()) == 1
    assert api.get("/radarr/api/v3/queue/status", headers=headers).json()["totalCount"] == 0
    assert api.get("/radarr/api/v3/wanted/missing", headers=headers).json()["totalRecords"] == 1
    api.headers["X-Api-Key"] = key  # for settle()
    command = api.post("/radarr/api/v3/command", json={"name": "MoviesSearch", "movieIds": [movie["id"]]}, headers=headers)
    assert command.status_code == 201 and command.json()["status"] == "queued"
    assert api.post("/radarr/api/v3/command", json={"name": "Backup"}, headers=headers).status_code == 400
    settle(api)


def test_answers_as_sonarr(api: TestClient) -> None:
    status = api.get("/sonarr/api/v3/system/status").json()
    assert status["appName"] == "Sonarr" and status["version"].startswith("4.")
    [found] = api.get("/sonarr/api/v3/series/lookup", params={"term": "tvdb:81189"}).json()
    assert (found["id"], found["title"], found["tvdbId"]) == (0, "Breaking Bad", 81189)
    body = {
        "tvdbId": 81189,
        "title": "Breaking Bad",
        "qualityProfileId": profile_id("HD-720p"),
        "languageProfileId": 1,
        "seasons": [{"seasonNumber": 1, "monitored": True}, {"seasonNumber": 2, "monitored": False}],
        "seasonFolder": True,
        "rootFolderPath": str(tv_root(api)),
        "seriesType": "standard",
        "monitored": True,
        "tags": [],
        "addOptions": {"searchForMissingEpisodes": False},
    }
    added = api.post("/sonarr/api/v3/series", json=body)
    assert added.status_code == 201, added.text
    settle(api)
    [show] = api.get("/sonarr/api/v3/series", params={"tvdbId": 81189}).json()
    assert {s["seasonNumber"]: s["monitored"] for s in show["seasons"] if s["seasonNumber"] > 0} == {1: True, 2: False}
    episodes = api.get("/sonarr/api/v3/episode", params={"seriesId": show["id"]}).json()
    assert len([e for e in episodes if e["seasonNumber"] == 1]) == 7
    assert api.get("/sonarr/api/v3/queue", params={"pageSize": 10}).json()["totalRecords"] == 0
    assert api.get("/sonarr/api/v3/languageprofile").json()[0]["id"] == 1
    assert api.post("/sonarr/api/v3/command", json={"name": "SeasonSearch", "seriesId": show["id"], "seasonNumber": 1}).status_code == 201
    settle(api)
