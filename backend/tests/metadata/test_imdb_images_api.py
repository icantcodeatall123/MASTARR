"""IMDb ratings dataset import, the TMDB image cache and the metadata routes."""

from __future__ import annotations

import gzip
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import health
from mastarr.db import session_scope
from mastarr.metadata import images, imdb, lookup, service
from mastarr.models import ImdbRatingRow, MovieMetadataRow, SeriesMetadataRow

from .conftest import ratings_gz
from .fake_tmdb import V3_KEY, FakeTmdb

JPEG = b"\xff\xd8\xff\xe0fake-jpeg"


# -- IMDb ratings --------------------------------------------------------------------------------------


async def test_import_replaces_ratings_and_updates_stored_titles(fake_tmdb: FakeTmdb, tmp_path: Path) -> None:
    await lookup.lookup("movie", "heat")
    await lookup.lookup("tv", "breaking bad")
    with session_scope() as db:
        db.add(ImdbRatingRow(tconst="tt9999999", rating=1.0, votes=1))  # gone from the new file
    path = tmp_path / "ratings.tsv.gz"
    path.write_bytes(ratings_gz())
    assert imdb.import_file(path) == 3
    with session_scope() as db:
        assert db.get(ImdbRatingRow, "tt9999999") is None
        assert db.get(ImdbRatingRow, "tt0113277").votes == 750123
        movie = db.query(MovieMetadataRow).one()
        show = db.query(SeriesMetadataRow).one()
        assert (movie.imdb_rating, movie.imdb_votes) == (8.3, 750123)
        assert (show.imdb_rating, show.imdb_votes) == (9.5, 2200000)


async def test_import_keeps_popular_and_known_titles_only(fake_tmdb: FakeTmdb, tmp_path: Path) -> None:
    await lookup.lookup("movie", "heat")  # tt0113277: stored metadata, so its rating is kept however few the votes
    path = tmp_path / "ratings.tsv.gz"
    path.write_bytes(ratings_gz("tconst\taverageRating\tnumVotes\ntt0113277\t8.3\t12\ntt0000002\t6.1\t40\ntt12345678\t7.0\t5000\n"))
    assert imdb.import_file(path) == 2
    with session_scope() as db:
        assert {r.tconst for r in db.query(ImdbRatingRow)} == {"tt0113277", "tt12345678"}  # not the obscure one
        assert db.query(MovieMetadataRow).one().imdb_rating == 8.3


def test_import_rejects_an_unexpected_file(db: None, tmp_path: Path) -> None:
    path = tmp_path / "ratings.tsv.gz"
    path.write_bytes(gzip.compress(b"id\tscore\n1\t2\n"))
    with pytest.raises(imdb.ImdbDatasetError, match="Unexpected header"):
        imdb.import_file(path)
    path.write_bytes(ratings_gz("tconst\taverageRating\tnumVotes\nbroken line\n"))
    with pytest.raises(imdb.ImdbDatasetError, match="no rows"):
        imdb.import_file(path)


async def test_refresh_downloads_and_imports(db: None) -> None:
    seen: list[httpx.Request] = []

    def dataset(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=ratings_gz())

    imdb.transport = httpx.MockTransport(dataset)
    assert await imdb.refresh() == 3
    assert str(seen[0].url) == imdb.DATASET_URL
    status = await imdb.status()
    assert status["count"] == 3 and status["imported_at"] and status["last_error"] is None

    imdb.transport = httpx.MockTransport(lambda request: httpx.Response(503))
    with pytest.raises(imdb.ImdbDatasetError, match="HTTP 503"):
        await imdb.refresh()
    assert imdb.state.last_error and any(r.source == "ImdbRatingsCheck" for r in service.imdb_ratings_check(None))  # type: ignore[arg-type]
    with session_scope() as session:
        assert session.query(ImdbRatingRow).count() == 3  # a failed refresh keeps the old ratings


# -- images ----------------------------------------------------------------------------------------------


@pytest.fixture
def cdn(db: None) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=JPEG, headers={"content-type": "image/jpeg", "cache-control": "max-age=31536000", "etag": '"abc-123"'})

    images.transport = httpx.MockTransport(handler)
    return seen


async def test_images_are_fetched_once_then_served_from_disk(cdn: list[httpx.Request]) -> None:
    first = await images.get_image("/t/p/w342/obpPQskaVpSksYi1aW0ZHnPQXnQ.jpg")
    second = await images.get_image("/t/p/w342/obpPQskaVpSksYi1aW0ZHnPQXnQ.jpg")
    assert (first.cache_miss, second.cache_miss) == (True, False)
    assert second.content == JPEG and second.content_type == "image/jpeg" and second.max_age == 31536000
    assert str(cdn[0].url) == "https://image.tmdb.org/t/p/w342/obpPQskaVpSksYi1aW0ZHnPQXnQ.jpg"
    assert len(cdn) == 1
    [file] = list((images.cache_dir() / first.cache_key).iterdir())
    assert file.name.startswith("31536000.") and file.name.endswith(".abc-123.jpg")


@pytest.mark.parametrize("path", ["/t/p/w342/../../etc/passwd", "//evil.example/x.jpg", "/t/p/w342/a.exe", "/3/movie/949", "/t/p/w342/https://x.jpg"])
async def test_only_tmdb_image_paths(cdn: list[httpx.Request], path: str) -> None:
    with pytest.raises(images.ImageError, match="Invalid image path"):
        await images.get_image(path)
    assert cdn == []


async def test_stale_images_are_served_then_refreshed_and_cleaned(cdn: list[httpx.Request]) -> None:
    path = "/t/p/w185/abc.jpg"
    first = await images.get_image(path)
    directory = images.cache_dir() / first.cache_key
    [file] = list(directory.iterdir())
    expired = file.with_name(f"60.{int(time.time() * 1000) - 1000}.old.jpg")
    file.rename(expired)
    stale = await images.get_image(path)
    assert stale.stale and stale.content == JPEG
    for task in list(images._background):
        await task
    assert len(cdn) == 2 and not list(directory.glob("60.*"))

    # an expired copy is kept a while (served and refreshed), then cleaned up
    [file] = list(directory.iterdir())
    file = file.rename(file.with_name(f"60.{int(time.time() * 1000) - 1000}.old.jpg"))
    assert images.clear_stale() == 0 and directory.exists()
    file.rename(file.with_name(f"60.{int(time.time() * 1000) - images.KEEP_EXPIRED * 1000 - 1000}.old.jpg"))
    assert images.clear_stale() == 1 and not directory.exists()


async def test_prefetch_fetches_only_what_isnt_cached(cdn: list[httpx.Request]) -> None:
    await images.get_image("/t/p/w342/one.jpg")
    assert await images.prefetch(["/t/p/w342/one.jpg", "/t/p/w342/two.jpg", "/t/p/w342/two.jpg", "/etc/passwd"]) == 1
    assert [r.url.path for r in cdn] == ["/t/p/w342/one.jpg", "/t/p/w342/two.jpg"]
    assert images.is_cached("/t/p/w342/two.jpg")
    assert await images.prefetch(["/t/p/w342/two.jpg"]) == 0


# -- routes ----------------------------------------------------------------------------------------------


def test_lookup_routes(admin_client: TestClient, fake_tmdb: FakeTmdb) -> None:
    r = admin_client.get("/api/v1/movie/lookup", params={"term": "imdb:tt0113277"})
    assert r.status_code == 200, r.text
    assert r.json()[0]["certification"] == "R"
    assert admin_client.get("/api/v1/series/lookup", params={"term": "Breaking Bad (2008)"}).json()[0]["network"] == "AMC"
    details = admin_client.get("/api/v1/movie/lookup/tmdb", params={"tmdb_id": 949}).json()
    assert details["directors"] == ["Michael Mann"]
    assert admin_client.get("/api/v1/series/lookup/tmdb", params={"tmdb_id": 999}).status_code == 404


def test_certification_list_in_rating_order(admin_client: TestClient, fake_tmdb: FakeTmdb) -> None:
    data = admin_client.get("/api/v1/metadata/certifications", params={"media_type": "movie"}).json()
    assert data["country"] == "US"
    assert [c["certification"] for c in data["certifications"]] == ["G", "PG", "PG-13", "R", "NC-17"]


def test_key_test_and_auth_health(admin_client: TestClient, fake_tmdb: FakeTmdb) -> None:
    r = admin_client.post("/api/v1/metadata/test", json={"tmdb_api_key": "********"})
    assert r.json() == {"ok": True, "key_type": "v3"}
    r = admin_client.post("/api/v1/metadata/test", json={"tmdb_api_key": "f" * 32})
    assert r.status_code == 502 and r.json()["detail"] == "TMDB rejected the API key"

    fake_tmdb.key = "a" * 32  # the stored key stops working
    assert admin_client.get("/api/v1/movie/lookup", params={"term": "heat"}).status_code == 502
    assert any(h["source"] == "MetadataCheck" and h["type"] == "error" for h in health.run_checks())
    fake_tmdb.key = V3_KEY
    assert admin_client.get("/api/v1/movie/lookup", params={"term": "heat"}).status_code == 200
    assert not any(h["source"] == "MetadataCheck" for h in health.run_checks())


def test_no_key_is_a_409(admin_client: TestClient, fake_tmdb: FakeTmdb, monkeypatch: pytest.MonkeyPatch) -> None:
    from mastarr.core.config import get_env

    monkeypatch.setenv("TMDB_API_KEY", "")
    get_env.cache_clear()
    r = admin_client.get("/api/v1/movie/lookup", params={"term": "heat"})
    assert r.status_code == 409 and "No TMDB API key" in r.json()["detail"]


def test_imdb_status_and_image_route(admin_client: TestClient, cdn: list[httpx.Request]) -> None:
    status = admin_client.get("/api/v1/metadata/imdb").json()
    assert status["count"] == 0 and status["source"] == imdb.DATASET_URL
    r = admin_client.get("/api/v1/imageproxy/tmdb/t/p/w92/abc.jpg")
    assert r.status_code == 200 and r.content == JPEG and r.headers["x-cache-status"] == "MISS"
    assert r.headers["cache-control"] == f"private, max-age={images.BROWSER_MAX_AGE}, immutable"
    assert admin_client.get("/api/v1/imageproxy/tmdb/t/p/w92/abc.jpg").headers["x-cache-status"] == "HIT"
    assert admin_client.get("/api/v1/imageproxy/tmdb/etc/passwd").status_code == 400


def test_routes_need_sign_in(client: TestClient) -> None:
    assert client.get("/api/v1/movie/lookup", params={"term": "x"}).status_code == 401
    assert client.get("/api/v1/imageproxy/tmdb/t/p/w92/abc.jpg").status_code == 401
