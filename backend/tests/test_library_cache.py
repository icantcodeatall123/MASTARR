"""The Movies and TV lists, kept until the library changes (mastarr.library_cache)."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from mastarr import library_cache
from mastarr.db import session_scope
from mastarr.models import Notification, Tag, User
from mastarr.movies import service as movies
from mastarr.tv import service as tv_service


@pytest.fixture
def builds(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Each list built, by kind."""
    made: list[str] = []
    real_movies, real_series = movies.list_resources, tv_service.all_resources
    monkeypatch.setattr(movies, "list_resources", lambda db: (made.append("movie"), real_movies(db))[1])
    monkeypatch.setattr(tv_service, "all_resources", lambda db: (made.append("tv"), real_series(db))[1])
    return made


def add_tag(label: str) -> None:
    with session_scope() as db:
        db.add(Tag(label=label))


def test_built_once_and_a_304_while_unchanged(admin_client: TestClient, builds: list[str]) -> None:
    first = admin_client.get("/api/v1/movie")
    assert first.status_code == 200 and first.json() == [] and first.headers["cache-control"] == "no-cache"
    etag = first.headers["etag"]
    again = admin_client.get("/api/v1/movie")
    assert again.status_code == 200 and again.headers["etag"] == etag
    assert admin_client.get("/api/v1/movie", headers={"If-None-Match": etag}).status_code == 304
    assert builds == ["movie"]
    admin_client.get("/api/v1/series")
    assert builds == ["movie", "tv"]


def test_a_library_write_builds_it_again(admin_client: TestClient, builds: list[str]) -> None:
    etag = admin_client.get("/api/v1/movie").headers["etag"]
    add_tag("4k")
    r = admin_client.get("/api/v1/movie", headers={"If-None-Match": etag})
    # built again, and still the same list: the browser keeps its copy
    assert builds == ["movie", "movie"] and r.status_code == 304


def test_bulk_updates_and_deletes_count(admin_client: TestClient, builds: list[str]) -> None:
    add_tag("old")
    admin_client.get("/api/v1/movie")
    with session_scope() as db:
        db.query(Tag).filter(Tag.label == "old").update({"label": "new"})
    admin_client.get("/api/v1/movie")
    with session_scope() as db:
        db.query(Tag).filter(Tag.label == "new").delete()
    admin_client.get("/api/v1/movie")
    assert builds == ["movie"] * 3


def test_writes_elsewhere_keep_it(admin_client: TestClient, builds: list[str]) -> None:
    admin_client.get("/api/v1/movie")
    with session_scope() as db:
        user = db.query(User).one()
        db.add(Notification(user_id=user.id, kind="system", title="Hello"))
    admin_client.get("/api/v1/movie")
    assert builds == ["movie"]


def test_a_rolled_back_write_keeps_it(admin_client: TestClient, builds: list[str]) -> None:
    admin_client.get("/api/v1/movie")
    with pytest.raises(RuntimeError), session_scope() as db:
        db.add(Tag(label="never"))
        db.flush()
        raise RuntimeError
    admin_client.get("/api/v1/movie")
    assert builds == ["movie"]


def test_sent_compressed_when_the_browser_takes_it(admin_client: TestClient, builds: list[str]) -> None:
    raw = admin_client.get("/api/v1/series", headers={"Accept-Encoding": "identity"})
    assert raw.headers.get("content-encoding") is None and json.loads(raw.content) == []
    zipped = admin_client.get("/api/v1/series", headers={"Accept-Encoding": "gzip"})
    assert zipped.headers["content-encoding"] == "gzip" and zipped.json() == []  # (decompressed by the client)
    assert builds == ["tv"]


def wait_for(check, seconds: float = 5.0) -> bool:  # noqa: ANN001
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_built_ahead_after_starting_and_after_changes(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[str] = []
    builders = {
        "movie": lambda db: (made.append("movie"), movies.list_resources(db))[1],
        "tv": lambda db: (made.append("tv"), tv_service.all_resources(db))[1],
    }
    for name in ("WARM_START", "WARM_QUIET", "WARM_EVERY"):
        monkeypatch.setattr(library_cache, name, 0.0)
    library_cache.start_warming(builders)  # type: ignore[arg-type]
    try:
        assert wait_for(lambda: sorted(made) == ["movie", "tv"])  # both, right after starting
        before = list(made)
        assert admin_client.get("/api/v1/movie").status_code == 200  # kept already: nothing built for the visit
        assert made == before
        add_tag("4k")  # the library changed: the movies (asked for lately) are built again, the series aren't
        assert wait_for(lambda: made == [*before, "movie"])
        time.sleep(0.2)
        assert made == [*before, "movie"]
    finally:
        library_cache.stop_warming()


def test_what_changed_since_the_browsers_copy(admin_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"id": 1, "title": "Alien"}, {"id": 2, "title": "Brazil"}]
    monkeypatch.setattr(movies, "list_resources", lambda db: [dict(r) for r in rows])
    first = admin_client.get("/api/v1/movie")
    assert first.json() == rows
    etag = first.headers["etag"]
    # nothing new
    same = admin_client.get("/api/v1/movie", params={"since": etag}).json()
    assert same == {"etag": etag, "full": False, "rows": [], "removed": []}
    # one changed, one gone, one added
    rows[:] = [{"id": 2, "title": "Brazil (Director's Cut)"}, {"id": 3, "title": "Cube"}]
    add_tag("new")
    delta = admin_client.get("/api/v1/movie", params={"since": etag}).json()
    assert delta["full"] is False and delta["etag"] != etag
    assert delta["rows"] == rows and delta["removed"] == [1]
    assert delta["etag"] == admin_client.get("/api/v1/movie").headers["etag"]
    # a version it doesn't know (too old, or from before a restart): the whole list instead
    assert admin_client.get("/api/v1/movie", params={"since": '"unknown"'}).json() == {"etag": delta["etag"], "full": True}
