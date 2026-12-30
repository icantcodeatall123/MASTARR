"""Pairing a download added to qBittorrent by hand with a library movie (the queue page; Mastarr's addition)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.downloads.fake_qbit import FakeQBittorrent

from .conftest import write_video
from .test_api import add_heat, api, fakes, history, root_of, settle  # noqa: F401 - fixtures

HAND = "a" * 40
NAME = "Heat.1995.1080p.BluRay.x264-HANDPICKED"


def test_pair_a_download_added_by_hand(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    movie = add_heat(api)
    settle(api)
    downloads = tmp_path / "downloads" / "mastarr-movies"
    fakes.add_torrent(HAND, name=NAME, category="", progress=0.4, save_path=str(downloads), content_path=str(downloads / NAME))
    fakes.add_torrent("b" * 40, name="Heat.2013.720p.WEB-DL-OTHER", category="", progress=0.2)
    fakes.add_torrent("c" * 40, name="Some.Other.Film.2010.1080p.BluRay-GRP", category="", progress=0.9)
    fakes.add_torrent("d" * 40, name="Heat.1995.Done.1080p-GRP", category="", progress=1.0)  # finished: manual import's
    fakes.add_torrent("e" * 40, name="Heat.1995.Mine.1080p-GRP")  # one of Mastarr's own

    outside = {o["title"]: o for o in api.get("/api/v1/queue/outside").json()}
    assert set(outside) == {NAME, "Heat.2013.720p.WEB-DL-OTHER", "Some.Other.Film.2010.1080p.BluRay-GRP"}
    assert outside[NAME]["suggestion"]["id"] == movie["id"] and outside[NAME]["parsed"] == {"title": "Heat", "year": 1995}

    # a pairing has to look right
    for hash_ in ("b" * 40, "c" * 40):
        r = api.post("/api/v1/queue/pair", json={"download_id": hash_.upper(), "movie_id": movie["id"]})
        assert r.status_code == 422, r.text
    assert "2013" in api.post("/api/v1/queue/pair", json={"download_id": "B" * 40, "movie_id": movie["id"]}).json()["detail"]
    assert api.post("/api/v1/queue/pair", json={"download_id": "E" * 40, "movie_id": movie["id"]}).status_code == 409
    assert api.post("/api/v1/queue/pair", json={"download_id": "F" * 40, "movie_id": movie["id"]}).status_code == 404

    r = api.post("/api/v1/queue/pair", json={"download_id": HAND.upper(), "movie_id": movie["id"]})
    assert r.status_code == 200, r.text
    assert r.json() == {"movie_id": movie["id"], "movie_title": "Heat (1995)"}
    moved = next(q for q in reversed(fakes.requests) if q.url.path == "/api/v2/torrents/setCategory")
    assert b"category=mastarr-movies" in moved.content
    assert history(api, movie["id"]) == [("grabbed", NAME)]

    # qBittorrent moved it: the queue tracks it for Heat, and imports it when it's done
    fakes.torrents[HAND]["category"] = "mastarr-movies"
    [item] = [i for i in api.post("/api/v1/queue/refresh").json()["items"] if i["download_id"] == HAND.upper()]
    assert item["tracked"]["movie_id"] == movie["id"]
    write_video(downloads / NAME / f"{NAME}.mkv")
    fakes.torrents[HAND].update(progress=1.0, state="uploading", eta=8640000)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert (root_of(api) / "Heat (1995)" / f"{NAME}.mkv").exists()
    assert history(api, movie["id"])[-1] == ("imported", NAME)
