"""Replace file on the series page: an episode's file goes once a release picked for it is downloading; what deleting
episode files and a series' folder frees."""

from __future__ import annotations

from fastapi.testclient import TestClient

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import Feed, settle, torrent, tv_root, write_video
from .test_api import SINGLE, add_series, episodes_by_number


def test_replace_an_episode_file(api: TestClient, qbit: FakeQBittorrent, feed: Feed) -> None:
    series = add_series(api, monitor="firstSeason")
    folder = tv_root(api) / "Breaking Bad" / "Season 1"
    video = write_video(folder / "Breaking.Bad.S01E03.1080p.BluRay.x264-GRP.mkv", 4000)
    assert api.post("/api/v1/command", json={"name": "rescan_series", "series_ids": [series["id"]]}).status_code == 201
    settle(api)
    episode = episodes_by_number(api.get(f"/api/v1/series/{series['id']}").json())[(1, 3)]
    assert episode["has_file"]

    r = api.post("/api/v1/library/frees", json={"media_type": "tv", "file_ids": [episode["episode_file_id"]]})
    assert (r.json()["size"], r.json()["frees"]) == (4000, 4000)
    r = api.post("/api/v1/library/frees", json={"media_type": "tv", "ids": [series["id"]]})
    assert (r.json()["size"], r.json()["files"]) == (4000, 1)

    feed.releases = [(SINGLE, 1500 * 1024**2)]  # an HDTV-720p: below the Bluray-1080p on disk
    query = {"series_id": series["id"], "episode_id": episode["id"]}
    [release] = api.get("/api/v1/release/episode", params=query).json()["releases"]
    assert any(m.startswith("Existing file") for m in release["rejections"])
    [release] = api.get("/api/v1/release/episode", params={**query, "replace": True}).json()["releases"]
    assert release["rejections"] == [] and release["episode_ids"] == [episode["id"]]

    body = {"guid": release["guid"], "media_type": "tv", "series_id": series["id"], "episode_ids": release["episode_ids"], "replace": True}
    r = api.post("/api/v1/release", json=body)
    assert r.status_code == 201, r.text
    assert r.json()["replaced"] == {"files": 1, "size": 4000}
    assert [a["files"]["torrents"] for a in qbit.adds] == [torrent(SINGLE)]
    assert not video.exists()
    assert not episodes_by_number(api.get(f"/api/v1/series/{series['id']}").json())[(1, 3)]["has_file"]
    [item] = api.get("/api/v1/recyclebin").json()["items"]
    assert (item["source"], item["title"]) == ("Replaced", "Breaking Bad · S01E03")
