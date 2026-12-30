"""Import lists: Trakt and Letterboxd lists and watchlists become requests (mastarr.requests.lists)."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from mastarr import settings
from mastarr.db import session_scope
from mastarr.models.request import MediaRequestRow
from mastarr.requests import lists
from mastarr.settings.sections import ImportList, RequestSettings

from .conftest import REQUESTER, Users
from .test_watchlists import owner_stats, run_task


def test_list_addresses() -> None:
    assert lists.parse_url("https://trakt.tv/users/alex/watchlist") == lists.ListSource("trakt", "alex", "")
    assert lists.parse_url("trakt.tv/users/alex/lists/horror-night?sort=rank") == lists.ListSource("trakt", "alex", "horror-night")
    assert lists.parse_url("https://app.trakt.tv/lists/123456") == lists.ListSource("trakt", "", "123456", official=True)
    assert lists.parse_url("https://letterboxd.com/Alex/watchlist/") == lists.ListSource("letterboxd", "alex", "")
    assert lists.parse_url("https://letterboxd.com/alex/list/a24-everything/page/2/") == lists.ListSource("letterboxd", "alex", "a24-everything")
    assert lists.parse_url("https://letterboxd.com/alex/list/x/").describe() == "alex's Letterboxd list x"
    with pytest.raises(lists.ListError):
        lists.parse_url("https://www.imdb.com/list/ls000")


# -- Letterboxd ------------------------------------------------------------------------------------------------------

POSTER = '<div class="react-component" data-component-class="LazyPoster" data-item-name="{name}" data-item-slug="{slug}" data-item-link="/film/{slug}/"></div>'


def page(films: list[tuple[str, str]], following: str | None = None, extra: str = "") -> str:
    grid = "".join(f"<li>{POSTER.format(slug=s, name=n)}</li>" for s, n in films)
    more = f'<a class="next" href="{following}">Older</a>' if following else ""
    return f'<html><body><ul class="poster-list -p125 -grid">{grid}</ul>{extra}{more}</body></html>'


def test_letterboxd_pages() -> None:
    html = page([("heat", "Heat (1995)"), ("heat", "Heat (1995)"), ("breaking-bad", "Breaking Bad (2008)")], "/alex/list/x/page/2/", extra=POSTER.format(slug="not-in-the-list", name="Sidebar"))
    films, following = lists.letterboxd_page(html)
    assert films == [("heat", "Heat (1995)"), ("breaking-bad", "Breaking Bad (2008)")] and following == "/alex/list/x/page/2/"
    assert lists.letterboxd_film('<body class="film" data-type="film" data-tmdb-type="movie" data-tmdb-id="949">') == ("movie", 949)
    assert lists.letterboxd_film('<a href="https://www.themoviedb.org/tv/1396/">TMDB</a>') == ("tv", 1396)
    assert lists.letterboxd_film("<body>nothing</body>") is None


class FakeLetterboxd:
    def __init__(self) -> None:
        self.pages = {
            "/alex/watchlist/": page([("heat", "Heat (1995)")], "/alex/watchlist/page/2/"),
            "/alex/watchlist/page/2/": page([("breaking-bad", "Breaking Bad (2008)"), ("lost-film", "Lost (1901)")]),
        }
        self.films = {"heat": ("movie", 949), "breaking-bad": ("tv", 1396)}
        self.film_requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/film/"):
            slug = path.split("/")[2]
            self.film_requests.append(slug)
            if slug not in self.films:
                return httpx.Response(200, text="<body>no ids</body>")
            kind, tmdb_id = self.films[slug]
            return httpx.Response(200, text=f'<body data-tmdb-type="{kind}" data-tmdb-id="{tmdb_id}">')
        if path in self.pages:
            return httpx.Response(200, text=self.pages[path])
        return httpx.Response(404, text="Not found")


@pytest.fixture
def letterboxd(monkeypatch: pytest.MonkeyPatch) -> FakeLetterboxd:
    fake = FakeLetterboxd()
    monkeypatch.setattr(lists, "transport", httpx.MockTransport(fake))

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(lists, "sleep", no_wait)
    return fake


def _save_lists(*entries: ImportList, client_id: str = "") -> None:
    with session_scope() as db:
        settings.save(db, settings.get(db, RequestSettings).model_copy(update={"import_lists": list(entries), "trakt_client_id": client_id}))


def test_a_letterboxd_watchlist_becomes_requests(users: Users, letterboxd: FakeLetterboxd) -> None:
    me = users.add("me", REQUESTER)
    _save_lists(ImportList(id="lb", name="Alex on Letterboxd", url="https://letterboxd.com/alex/watchlist/", user_id=me))
    run_task(users, lists.TASK)
    with session_scope() as db:
        rows = sorted((r.media_type, r.source, r.requested_by_id) for r in db.query(MediaRequestRow))
    assert rows == [("movie", "list", me), ("tv", "list", me)]
    stats = owner_stats(users, "list:lb")
    assert stats["label"] == "Alex on Letterboxd" and stats["requested"] == 2
    # film pages are read once: the TMDB ids are remembered
    assert sorted(letterboxd.film_requests) == ["breaking-bad", "heat", "lost-film"]
    run_task(users, lists.TASK)
    assert sorted(letterboxd.film_requests) == ["breaking-bad", "heat", "lost-film", "lost-film"]
    with session_scope() as db:
        assert db.query(MediaRequestRow).count() == 2


def test_checking_a_list(users: Users, letterboxd: FakeLetterboxd) -> None:
    client = users.use("admin")
    r = client.post("/api/v1/importlist/test", json={"url": "https://letterboxd.com/alex/watchlist/"}).json()
    assert (r["site"], r["description"], r["count"]) == ("letterboxd", "alex's Letterboxd watchlist", 3)
    assert [i["title"] for i in r["items"]] == ["Heat (1995)", "Breaking Bad (2008)", "Lost (1901)"]
    r = client.post("/api/v1/importlist/test", json={"url": "https://letterboxd.com/nobody/list/nothing/"})
    assert r.status_code == 400 and r.json()["detail"] == "Letterboxd has no nobody's Letterboxd list nothing (or it's private)"


# -- Trakt -----------------------------------------------------------------------------------------------------------


def _trakt(pages: list[list[dict[str, Any]]], key: str = "client-123") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("trakt-api-key") != key:
            return httpx.Response(401)
        assert request.headers["trakt-api-version"] == "2"
        if request.url.path != "/users/alex/lists/heist-night/items/movie,show":
            return httpx.Response(404)
        number = int(request.url.params["page"])
        return httpx.Response(200, json=pages[number - 1], headers={"X-Pagination-Page-Count": str(len(pages))})

    return httpx.MockTransport(handler)


TRAKT_PAGES = [
    [{"type": "movie", "movie": {"title": "Heat", "year": 1995, "ids": {"trakt": 1, "tmdb": 949, "imdb": "tt0113277"}}}],
    [
        {"type": "show", "show": {"title": "Breaking Bad", "year": 2008, "ids": {"trakt": 2, "tvdb": 81189, "tmdb": 1396}}},
        {"type": "episode", "episode": {"title": "Pilot"}},
    ],
]


def test_a_trakt_list_becomes_requests(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lists, "transport", _trakt(TRAKT_PAGES))
    me = users.add("me", REQUESTER)
    _save_lists(ImportList(id="tr", url="https://trakt.tv/users/alex/lists/heist-night", user_id=me), client_id="client-123")
    run_task(users, lists.TASK)
    with session_scope() as db:
        assert sorted(r.media_type for r in db.query(MediaRequestRow)) == ["movie", "tv"]
    assert owner_stats(users, "list:tr")["label"] == "Import list"


def test_trakt_errors(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lists, "transport", _trakt(TRAKT_PAGES))
    client = users.use("admin")
    r = client.post("/api/v1/importlist/test", json={"url": "https://trakt.tv/users/alex/lists/heist-night"})
    assert r.status_code == 400 and "needs an API key" in r.json()["detail"]
    r = client.post("/api/v1/importlist/test", json={"url": "https://trakt.tv/users/alex/lists/heist-night", "trakt_client_id": "wrong"})
    assert r.status_code == 400 and "refused the API key" in r.json()["detail"]
    r = client.post("/api/v1/importlist/test", json={"url": "https://trakt.tv/users/alex/lists/heist-night", "trakt_client_id": "client-123"}).json()
    assert r["count"] == 2 and r["description"] == "alex's Trakt list heist-night"
    me = users.add("me", REQUESTER)
    _save_lists(ImportList(id="tr", url="https://trakt.tv/users/alex/lists/nope", user_id=me), client_id="client-123")
    run_task(users, lists.TASK)
    stats = owner_stats(users, "list:tr")
    assert stats["error"] == "Trakt has no alex's Trakt list nope (or it's private)" and stats["requested"] == 0


def test_checking_a_list_reads_only_a_few_films(users: Users, letterboxd: FakeLetterboxd, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lists, "PREVIEW", 1)
    r = users.use("admin").post("/api/v1/importlist/test", json={"url": "https://letterboxd.com/alex/watchlist/"}).json()
    assert r["count"] == 3 and letterboxd.film_requests == ["heat"]  # every film counted, one looked up


# -- TMDB, MDBList, Simkl and IMDb exports (after Mediarium) ---------------------------------------------------------


def test_more_list_addresses() -> None:
    assert lists.parse_url("https://www.themoviedb.org/list/8204859-best") == lists.ListSource("tmdb", "", "8204859")
    assert lists.parse_url("https://mdblist.com/lists/alex/top-heists") == lists.ListSource("mdblist", "alex", "top-heists")
    assert lists.parse_url("https://simkl.com/12345/tv/plantowatch/") == lists.ListSource("simkl", "shows", "plantowatch")
    assert lists.parse_url("simkl:completed") == lists.ListSource("simkl", "", "completed")
    with pytest.raises(lists.ListError, match="Export the list"):
        lists.parse_url("https://www.imdb.com/user/ur1/watchlist")


MDBLIST_JSON = [
    {"id": 949, "title": "Heat", "imdb_id": "tt0113277", "mediatype": "movie", "release_year": 1995},
    {"id": 1396, "title": "Breaking Bad", "tvdbid": 81189, "imdb_id": "tt0903747", "mediatype": "show", "release_year": 2008},
]


def test_an_mdblist_list_becomes_requests(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/lists/alex/top-heists/json":
            return httpx.Response(200, json=MDBLIST_JSON)
        return httpx.Response(200, json={"error": "List not found"})

    monkeypatch.setattr(lists, "transport", httpx.MockTransport(handler))
    client = users.use("admin")
    r = client.post("/api/v1/importlist/test", json={"url": "https://mdblist.com/lists/alex/top-heists"}).json()
    assert (r["count"], r["description"]) == (2, "alex's MDBList list top-heists")
    assert client.post("/api/v1/importlist/test", json={"url": "https://mdblist.com/lists/alex/nope"}).json()["detail"] == "MDBList: List not found"
    me = users.add("me", REQUESTER)
    _save_lists(ImportList(id="mdb", url="https://mdblist.com/lists/alex/top-heists", user_id=me))
    run_task(users, lists.TASK)
    with session_scope() as db:
        assert sorted(r.media_type for r in db.query(MediaRequestRow)) == ["movie", "tv"]


def test_simkl_connects_with_a_pin_and_reads_the_plan_to_watch(users: Users, monkeypatch: pytest.MonkeyPatch) -> None:
    polls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["simkl-api-key"] == "simkl-app"
        if request.url.path == "/oauth/pin":
            return httpx.Response(200, json={"result": "OK", "user_code": "ABCDE", "verification_url": "https://simkl.com/pin/", "expires_in": 900, "interval": 5})
        if request.url.path == "/oauth/pin/ABCDE":
            polls["n"] += 1
            return httpx.Response(200, json={"result": "KO", "message": "Authorization pending"} if polls["n"] == 1 else {"result": "OK", "access_token": "tok"})
        assert request.headers["Authorization"] == "Bearer tok"
        if request.url.path == "/sync/all-items/movies/plantowatch":
            return httpx.Response(200, json={"movies": [{"movie": {"title": "Heat", "year": 1995, "ids": {"simkl": 1, "tmdb": "949"}}}]})
        return httpx.Response(200, json={})

    monkeypatch.setattr(lists, "transport", httpx.MockTransport(handler))
    client = users.use("admin")
    pin = client.post("/api/v1/importlist/simkl/pin", json={"client_id": "simkl-app"}).json()
    assert pin["user_code"] == "ABCDE"
    assert client.post("/api/v1/importlist/simkl/pin/ABCDE").json() == {"connected": False}
    assert client.post("/api/v1/importlist/simkl/pin/ABCDE").json() == {"connected": True}
    with session_scope() as db:
        config = settings.get(db, RequestSettings)
        assert (config.simkl_client_id, config.simkl_token) == ("simkl-app", "tok")
    r = client.post("/api/v1/importlist/test", json={"url": "https://simkl.com/me/movies/plantowatch/"}).json()
    assert r["count"] == 1 and r["items"][0]["tmdb_id"] == 949


IMDB_CSV = """\ufeffPosition,Const,Created,Modified,Description,Title,Original Title,URL,Title Type,IMDb Rating,Runtime (mins),Year,Genres,Num Votes,Release Date,Directors
1,tt0113277,2024-01-01,2024-01-01,,Heat,Heat,https://www.imdb.com/title/tt0113277/,Movie,8.3,170,1995,Crime,700000,1995-12-15,Michael Mann
2,tt0903747,2024-01-01,2024-01-01,,Breaking Bad,Breaking Bad,https://www.imdb.com/title/tt0903747/,TV Series,9.5,49,2008,Drama,2000000,2008-01-20,
3,tt0959621,2024-01-01,2024-01-01,,Pilot,Pilot,https://www.imdb.com/title/tt0959621/,TV Episode,9.0,58,2008,Drama,40000,2008-01-20,
"""


def test_an_imdb_export() -> None:
    items = lists.imdb_csv(IMDB_CSV)
    assert [(i.imdb_id, i.media_type, i.title) for i in items] == [("tt0113277", "movie", "Heat (1995)"), ("tt0903747", "tv", "Breaking Bad (2008)")]
    with pytest.raises(lists.ListError):
        lists.imdb_csv("a,b\n1,2\n")
