"""Similar titles (Mastarr's addition, `mastarr.metadata.similar`) and library titles opening their library page."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from ..metadata.fake_tmdb import HEAT, FakeTmdb
from .conftest import REQUESTER, Users


def movie(tmdb_id: int, title: str, genres: list[str], keywords: list[str], **fields: Any) -> dict[str, Any]:
    return {
        **HEAT,
        "id": tmdb_id,
        "title": title,
        "original_title": title,
        "imdb_id": f"tt{tmdb_id:07d}",
        "external_ids": {"imdb_id": f"tt{tmdb_id:07d}"},
        "genres": [{"id": i, "name": g} for i, g in enumerate(genres)],
        "keywords": {"keywords": [{"id": i, "name": k} for i, k in enumerate(keywords)]},
        "recommendations": {"results": []},
        "similar": {"results": []},
        **fields,
    }


def result(details: dict[str, Any]) -> dict[str, Any]:
    return {"id": details["id"], "title": details["title"], "release_date": details["release_date"], "poster_path": "/p.jpg", "vote_average": 7.0}


def add(client: TestClient, tmdb_id: int) -> int:
    profile = client.get("/api/v1/qualityprofile?media_type=movie").json()[0]["id"]
    root = client.get("/api/v1/rootfolder").json()[0]["path"]
    r = client.post("/api/v1/movie", json={"tmdb_id": tmdb_id, "quality_profile_id": profile, "root_folder_path": root, "search_for_movie": False})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_similar_lists_what_you_dont_have_very_similar_first(users: Users, fake_tmdb: FakeTmdb) -> None:
    space_horror = ["Horror", "Science Fiction"]
    collection = {"id": 8091, "name": "Alien Collection"}
    covenant = movie(126889, "Alien: Covenant", space_horror, ["alien", "android"], release_date="2017-05-09")
    aliens = movie(679, "Aliens", space_horror, ["alien", "marine"], release_date="1986-07-18", belongs_to_collection=collection)
    pandorum = movie(19898, "Pandorum", ["Science Fiction", "Thriller"], ["space"], release_date="2009-09-18")
    wildcat = movie(999001, "Wildcat", ["Western"], ["oil"], release_date="1942-09-01")
    alien = movie(
        348,
        "Alien",
        space_horror,
        ["space", "spaceship", "alien", "android"],
        release_date="1979-05-25",
        belongs_to_collection=collection,
        recommendations={"results": [result(covenant), result(aliens)]},
        similar={"results": [result(pandorum), result(wildcat)]},
    )
    alien3 = movie(8077, "Alien³", space_horror, ["alien", "prison"], release_date="1992-05-22", belongs_to_collection=collection)
    event_horizon = movie(8413, "Event Horizon", space_horror, ["space", "spaceship", "horror in space"], release_date="1997-08-15")
    toy_story = movie(862, "Toy Story", ["Animation"], ["toy"], release_date="1995-11-22")
    for m in (alien, covenant, aliens, pandorum, wildcat, alien3, event_horizon, toy_story):
        fake_tmdb.movies[m["id"]] = m
    fake_tmdb.collections[8091] = {**collection, "parts": [result(alien), result(aliens), result(alien3)]}
    client = users.client
    ids = {tmdb_id: add(client, tmdb_id) for tmdb_id in (348, 8077, 8413, 862)}

    refreshes = list(fake_tmdb.requests)
    row = client.get("/api/v1/discover/similar/movie/348").json()
    # TMDB's lists are asked for only when Similar is: never with a refresh
    asked = lambda: [r for r in fake_tmdb.requests if "recommendations" in (r.url.params.get("append_to_response") or "")]
    assert not [r for r in refreshes if "recommendations" in (r.url.params.get("append_to_response") or "")]
    assert [r.url.path.removeprefix("/3") for r in asked()] == ["/movie/348"]
    # very similar ones you don't have (a top recommendation, the rest of the collection), then the rest; none of
    # yours (Alien³, Event Horizon); TMDB's unrelated Wildcat isn't similar at all
    assert [(c["title"], c["very_similar"], c["library_id"]) for c in row] == [("Alien: Covenant", True, None), ("Aliens", True, None), ("Pandorum", False, None)]
    assert row[0]["similarity"] == 1.0 and 0.1 <= row[-1]["similarity"] < 0.5
    # getting one takes it off the row; the others stay to be got
    assert client.post("/api/v1/request", json={"media_type": "movie", "tmdb_id": 126889}).status_code == 201
    row = client.get("/api/v1/discover/similar/movie/348").json()
    assert len(asked()) == 2  # nothing kept between presses
    assert [(c["title"], c["library_id"], c["availability"]) for c in row] == [("Aliens", None, None), ("Pandorum", None, None)]

    # an admin opening a library title's page goes to its library page; others stay on the title page
    assert client.get("/api/v1/discover/title/movie/348/library").json() == {"library_id": ids[348]}
    assert client.get("/api/v1/discover/title/movie/679/library").json() == {"library_id": None}
    users.add("kid", REQUESTER)
    kid = users.use("kid")
    assert kid.get("/api/v1/discover/title/movie/348/library").json() == {"library_id": None}
    assert [c["title"] for c in kid.get("/api/v1/discover/similar/movie/348").json()] == ["Aliens", "Pandorum"]
    assert "recommendations" not in kid.get("/api/v1/discover/title/movie/348").json()


def test_similar_series_and_discover_leave_out_the_library(users: Users, fake_tmdb: FakeTmdb) -> None:
    client = users.client
    assert client.get("/api/v1/discover/similar/tv/1396").json() == []  # nothing in the library, nothing recommended
    assert 949 in {m["tmdb_id"] for m in client.get("/api/v1/discover/row/movies").json()["results"]}
    add(client, 949)
    assert 949 not in {m["tmdb_id"] for m in client.get("/api/v1/discover/row/movies").json()["results"]}
    assert client.get("/api/v1/discover/similar/movie/404404").status_code == 404
