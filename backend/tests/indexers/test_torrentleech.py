"""TorrentLeech against a fake site: Cardigann form login, search URLs, JSON parsing, flags and download.

Prowlarr has no TorrentLeech fixture (the definition is YAML); expectations here follow
reference/Indexers/definitions/v11/torrentleech.yml and the Cardigann engine code paths.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from mastarr.db import session_scope
from mastarr.indexers import status
from mastarr.indexers.base import IndexerDefinition
from mastarr.indexers.exceptions import ReleaseDownloadException
from mastarr.indexers.generators import (
    DailyEpisodeSearchCriteria,
    IndexerRequest,
    MovieInfo,
    MovieSearchCriteria,
    SeasonSearchCriteria,
    SeriesInfo,
    SingleEpisodeSearchCriteria,
)
from mastarr.indexers.release import IndexerFlag, MovieIndexerFlags, TvIndexerFlags
from mastarr.indexers.settings import TorrentLeechSettings
from mastarr.indexers.torrentleech import TorrentLeech, criteria_from_request, unsupported_capabilities
from mastarr.models import IndexerRow

SITE = "https://www.torrentleech.org"

LOGIN_PAGE = """<html><body><div class="login-container">
<form name="login-form" method="post" action="/user/account/login/">
  <input type="hidden" name="csrf" value="tok123">
  <input type="text" name="username"><input type="password" name="password">
  <input type="text" name="alt2FAToken">
  <input type="checkbox" name="remember_me" value="on">
  <input type="submit" value="Log in">
</form></div></body></html>"""

LOGGED_IN_PAGE = '<html><body><a href="/user/account/logout">Logout</a></body></html>'



def bencode(value: Any) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, str):
        value = value.encode()
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, list):
        return b"l" + b"".join(bencode(v) for v in value) + b"e"
    return b"d" + b"".join(bencode(k) + bencode(v) for k, v in sorted(value.items())) + b"e"


TORRENT = bencode({"announce": "https://tracker.example/announce", "info": {"length": 1024, "name": "file.mkv", "piece length": 16384, "pieces": b"a" * 20}})


def tl_row(**overrides: Any) -> dict[str, Any]:
    row = {
        "fid": "240001",
        "filename": "The.Matrix.1999.1080p.BluRay.x264-GRP.torrent",
        "name": "The Matrix 1999 1080p BluRay x264-GRP",
        "addedTimestamp": "2024-03-01 12:00:00",
        "categoryID": 14,
        "size": 10737418240,
        "completed": 100,
        "seeders": 50,
        "leechers": 3,
        "numComments": 0,
        "tags": ["FREELEECH", "Action", "Sci-Fi"],
        "new": False,
        "imdbID": "tt0133093",
        "rating": 8.7,
        "download_multiplier": 0,
    }
    row.update(overrides)
    return row


class FakeTorrentLeech:
    """Just enough of the site for the Cardigann login and the JSON search."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, login_result: str = "ok") -> None:
        self.rows = rows if rows is not None else [tl_row()]
        self.login_result = login_result
        self.searches: list[str] = []
        self.logins: list[dict[str, list[str]]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.raw_path.decode()
        cookie = request.headers.get("cookie", "")
        if path == "/user/account/login/" and request.method == "GET":
            return httpx.Response(200, text=LOGIN_PAGE, headers={"content-type": "text/html", "set-cookie": "PHPSESSID=landing; path=/"})
        if path == "/user/account/login/" and request.method == "POST":
            form = parse_qs(request.content.decode())
            self.logins.append(form)
            if self.login_result == "bad":
                body = '<p class="text-danger">Invalid Username/password</p>' + LOGIN_PAGE
                return httpx.Response(200, text=body, headers={"content-type": "text/html"})
            if self.login_result == "2fa":
                body = '<div class="login-container"><h2>One Time Password</h2></div>'
                return httpx.Response(200, text=body, headers={"content-type": "text/html"})
            return httpx.Response(
                302,
                headers=[("location", "/"), ("set-cookie", "tluid=42; path=/"), ("set-cookie", "tlpass=sessionsecret; path=/")],
            )
        if path == "/":
            return httpx.Response(200, text=LOGGED_IN_PAGE, headers={"content-type": "text/html"})
        if path.startswith("/torrents/browse/list"):
            self.searches.append(path)
            if "tlpass=sessionsecret" not in cookie:
                return httpx.Response(302, headers={"location": "/user/account/login/"})
            body = {"numFound": len(self.rows), "torrentList": self.rows}
            return httpx.Response(200, text=json.dumps(body), headers={"content-type": "application/json"})
        if path.startswith("/download/"):
            if "tlpass=sessionsecret" not in cookie:
                return httpx.Response(302, headers={"location": "/user/account/login/"})
            return httpx.Response(200, content=TORRENT, headers={"content-type": "application/x-bittorrent"})
        return httpx.Response(404)


def make_tl(**settings: Any) -> TorrentLeech:
    with session_scope() as db:
        row = IndexerRow(name="TorrentLeech", implementation="TorrentLeech", settings={})
        db.add(row)
        db.flush()
        indexer_id = row.id
    values = {"username": "me", "password": "hunter2", **settings}
    return TorrentLeech(IndexerDefinition(indexer_id, "TorrentLeech", "TorrentLeech", TorrentLeechSettings(**values)), timezone="UTC")


def again(tl: TorrentLeech) -> TorrentLeech:
    """A fresh instance for the same indexer (cookies come from the database)."""
    return TorrentLeech(tl.definition, timezone="UTC")


MATRIX = MovieSearchCriteria(MovieInfo("The Matrix", 1999, "tt0133093", 603), scene_titles=["The Matrix"])


async def test_search_logs_in_then_parses_results(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech()
    seen = mock_http(site)
    tl = make_tl()
    releases = await tl.fetch_movie(MATRIX)

    assert tl.last_error is None
    assert [(r.method, r.url.raw_path.decode()) for r in seen] == [
        ("GET", site.searches[0]),
        ("GET", "/user/account/login/"),
        ("POST", "/user/account/login/"),
        ("GET", "/"),
        ("GET", site.searches[0]),
    ]
    # IMDb search first (TL caps advertise movie-search q,imdbid); TL categories for Radarr's movie categories.
    assert site.searches[0] == "/torrents/browse/list/categories/8%2C9%2C11%2C37%2C43%2C14%2C12%2C13%2C47%2C15%2C29%2C36/imdbID/tt0133093/newfilter/2/orderby/added/order/desc"
    form = site.logins[0]
    assert form == {"csrf": ["tok123"], "username": ["me"], "password": ["hunter2"]}  # empty alt2FAToken is dropped by parse_qs
    assert seen[2].headers["referer"] == f"{SITE}/user/account/login/"

    assert len(releases) == 1
    r = releases[0]
    assert r.title == "The Matrix 1999 1080p BluRay x264-GRP"
    assert r.download_url == f"{SITE}/download/240001/The.Matrix.1999.1080p.BluRay.x264-GRP.torrent"
    assert r.guid == r.download_url
    assert r.info_url == f"{SITE}/torrent/240001"
    assert r.categories == [2040, 100014]
    assert r.size == 10737418240
    assert (r.seeders, r.peers, r.grabs) == (50, 53, 100)
    assert r.imdb_id == 133093
    assert r.publish_date == datetime(2024, 3, 1, 12, 0, tzinfo=UTC)
    assert r.genres == ["action", "sci-fi"]
    assert r.description == "action, sci-fi"
    assert (r.minimum_ratio, r.minimum_seed_time) == (1.0, 864000)
    assert r.download_volume_factor == 0.0 and r.upload_volume_factor == 1.0
    assert IndexerFlag.FREELEECH in r.indexer_flags
    assert r.movie_flags() == MovieIndexerFlags.G_Freeleech
    assert r.tv_flags() == TvIndexerFlags.Freeleech
    assert (r.indexer_id, r.indexer) == (tl.definition.id, "TorrentLeech")

    with session_scope() as s:
        assert status.get_cookies(s, tl.definition.id) == {"PHPSESSID": "landing", "tluid": "42", "tlpass": "sessionsecret"}


async def test_saved_session_is_reused(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech()
    mock_http(site)
    tl = make_tl()
    await tl.fetch_movie(MATRIX)
    site.logins.clear()
    releases = await again(tl).fetch_movie(MATRIX)
    assert len(releases) == 1
    assert site.logins == []


async def test_bad_credentials_record_a_failure(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(FakeTorrentLeech(login_result="bad"))
    tl = make_tl()
    assert await tl.fetch_movie(MATRIX) == []
    assert tl.last_error == "Error: Invalid Username/password"
    with session_scope() as s:
        assert status.get_status(s, tl.definition.id).escalation_level == 1

    failures = await again(tl).test()
    assert [f.message for f in failures] == ["Error: Invalid Username/password"]


async def test_two_factor_message(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(FakeTorrentLeech(login_result="2fa"))
    tl = make_tl()
    await tl.fetch_movie(MATRIX)
    assert tl.last_error == "Error: Your TorrentLeech account has 2FA enabled. Please recheck your indexer settings."


async def test_missing_credentials_fail_without_posting(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech()
    mock_http(site)
    tl = make_tl(username="", password="")
    assert await tl.fetch_movie(MATRIX) == []
    assert tl.last_error is not None and "username and password" in tl.last_error
    assert site.logins == []


async def test_title_search_tier_runs_when_imdb_search_finds_nothing(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[])
    mock_http(site)
    tl = make_tl()
    await tl.fetch_movie(MATRIX)
    queries = [p.split("/categories/")[1].split("/", 1)[1] for p in site.searches]
    # IMDb tier (retried once after the login), then the title tier: raw engine, so the title isn't cleaned
    assert queries[0] == queries[1] == "imdbID/tt0133093/newfilter/2/orderby/added/order/desc"
    assert queries[2:] == ["exact/1/query/The%20Matrix%201999/orderby/added/order/desc"]


async def test_full_page_does_not_request_more_pages(db: None, mock_http) -> None:  # noqa: ANN001
    rows = [tl_row(fid=str(i), filename=f"f{i}.torrent", name=f"The Matrix 1999 Copy {i} 1080p") for i in range(100)]
    site = FakeTorrentLeech(rows=rows)
    mock_http(site)
    tl = make_tl()
    releases = await tl.fetch_movie(MATRIX)
    assert len(releases) == 100
    # A full page asks for offset=100, which Prowlarr answers with nothing for non-paging indexers.
    assert len(set(site.searches)) == 1


async def test_tv_episode_keywords(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[tl_row(name="[REQ] Breaking.Bad.S01E05.720p.HDTV.x264-GRP", categoryID=32, download_multiplier=1, tags=[], imdbID="")])
    mock_http(site)
    tl = make_tl()
    criteria = SingleEpisodeSearchCriteria(SeriesInfo("Breaking Bad", tvdb_id=81189), ["Breaking Bad"], season_number=1, episode_number=5)
    releases = await tl.fetch_episode(criteria)
    assert site.searches[-1] == "/torrents/browse/list/categories/26%2C32/exact/1/query/Breaking%20Bad%20S01E05/orderby/added/order/desc"
    r = releases[0]
    assert r.title == "Breaking.Bad.S01E05.720p.HDTV.x264-GRP"  # [REQ] removed
    assert r.indexer_flags == []
    assert r.genres == [] and r.description is None and r.imdb_id == 0


async def test_season_search_asks_for_tv_boxsets(db: None, mock_http) -> None:  # noqa: ANN001
    """TorrentLeech keeps season packs in TV Boxsets (27, mapped to plain TV): a season search must ask for it, and the
    pack must survive the category filter. TorrentLeech searches by title only, so this is the title request."""
    site = FakeTorrentLeech(rows=[tl_row(name="Barry.S03.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb", categoryID=27, download_multiplier=1, tags=[], imdbID="")])
    mock_http(site)
    tl = make_tl(tv_categories=[5030, 5040, 5020])
    criteria = SeasonSearchCriteria(SeriesInfo("Barry", tvdb_id=328749), ["Barry"], season_number=3)
    releases = await tl.fetch_episode(criteria)
    # 27 TV Boxsets comes with plain TV, as do the other categories mapped under it (34 Anime, 35 Cartoons)
    assert site.searches[-1] == "/torrents/browse/list/categories/26%2C32%2C27%2C34%2C35%2C44/exact/1/query/Barry%20S03/orderby/added/order/desc"
    assert [r.title for r in releases] == ["Barry.S03.1080p.AMZN.WEB-DL.DDP5.1.H.264-NTb"]


async def test_daily_episode_keywords(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[])
    mock_http(site)
    tl = make_tl()
    criteria = DailyEpisodeSearchCriteria(SeriesInfo("The Daily Show"), ["The Daily Show"], air_date=date(2024, 3, 14))
    await tl.fetch_episode(criteria)
    # TL is a raw search engine, so Sonarr queries every scene title, cleaned ones included.
    queries = {p.split("/exact/1/query/")[1] for p in site.searches}
    assert queries == {"The%20Daily%20Show%202024.03.14/orderby/added/order/desc", "Daily%20Show%202024.03.14/orderby/added/order/desc"}


async def test_freeleech_scene_and_archive_options(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[])
    mock_http(site)
    tl = make_tl(freeleech=True, exclude_scene=True, exclude_archives=True, sort="seeders", type="asc")
    await tl.fetch_manual(search_type="search", categories=[], query="-Dune Part Two")
    # leading dash removed (#3096), " -tags:rar" appended, facets for freeleech + nonscene
    assert site.searches[-1] == "/torrents/browse/list/facets/tags:FREELEECH,nonscene/exact/1/query/%20Dune%20Part%20Two%20-tags%3Arar/orderby/seeders/order/asc"


async def test_results_outside_searched_categories_are_dropped(db: None, mock_http) -> None:  # noqa: ANN001
    rows = [tl_row(), tl_row(fid="2", filename="b.torrent", name="Some Show S01E01", categoryID=26)]
    mock_http(FakeTorrentLeech(rows=rows))
    tl = make_tl()
    releases = await tl.fetch_manual(search_type="search", categories=[2000], query="Matrix")
    assert [r.title for r in releases] == ["The Matrix 1999 1080p BluRay x264-GRP"]


async def test_num_found_zero_is_no_results(db: None, mock_http) -> None:  # noqa: ANN001
    site = FakeTorrentLeech(rows=[tl_row()])

    def handler(request: httpx.Request) -> httpx.Response:
        response = site(request)
        if request.url.raw_path.decode().startswith("/torrents/") and response.status_code == 200:
            return httpx.Response(200, text='{"numFound": 0, "torrentList": [{"fid": "x"}]}', headers={"content-type": "application/json"})
        return response

    mock_http(handler)
    tl = make_tl()
    assert await tl.fetch_manual(search_type="search", categories=[], query="x") == []
    assert tl.last_error is None


async def test_missing_title_uses_placeholder(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(FakeTorrentLeech(rows=[tl_row(name=None)]))
    releases = await make_tl().fetch_manual(search_type="search", categories=[], query="x")
    assert releases[0].title == "TorrentLeech did not provide a title"


async def test_download_uses_session_and_validates_torrent(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(FakeTorrentLeech())
    tl = make_tl()
    releases = await tl.fetch_movie(MATRIX)
    data = await again(tl).download(releases[0].download_url)  # type: ignore[arg-type]
    assert data == TORRENT


async def test_download_rejects_html(db: None, mock_http) -> None:  # noqa: ANN001
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>login</html>", headers={"content-type": "text/html"})

    mock_http(handler)
    with pytest.raises(ReleaseDownloadException):
        await make_tl().download(f"{SITE}/download/1/x.torrent")


def test_criteria_from_radarr_and_sonarr_queries() -> None:
    movie = criteria_from_request(IndexerRequest("movie", (2000,), "&imdbid=0133093", 0, 100))
    assert movie.full_imdb_id == "tt0133093" and movie.search_term is None
    tv = criteria_from_request(IndexerRequest("tvsearch", (5000,), "&q=Doctor%20Who&season=00&ep=3", 0, 100))
    assert (tv.search_term, tv.season, tv.episode, tv.episode_search_string) == ("Doctor Who", 0, "3", "")
    daily = criteria_from_request(IndexerRequest("tvsearch", (5000,), "&q=Show&season=2024&ep=03/14"))
    assert daily.episode_search_string == "2024.03.14"
    season = criteria_from_request(IndexerRequest("tvsearch", (5000,), "&q=Show&season=2"))
    assert season.episode_search_string == "S02"


def test_unsupported_parameters_skip_the_search() -> None:
    assert unsupported_capabilities(criteria_from_request(IndexerRequest("movie", (2000,), "&tmdbid=603")))
    assert unsupported_capabilities(criteria_from_request(IndexerRequest("tvsearch", (5000,), "&tvdbid=81189&season=1")))
    assert not unsupported_capabilities(criteria_from_request(IndexerRequest("movie", (2000,), "&imdbid=0133093")))


def test_legacy_link_is_replaced() -> None:
    assert TorrentLeechSettings(base_url="https://v4.torrentleech.org/").base_url == "https://www.torrentleech.org/"
    assert TorrentLeechSettings(base_url="https://www.torrentleech.cc").base_url == "https://www.torrentleech.cc/"


def test_rate_limit_cannot_go_below_request_delay() -> None:
    with pytest.raises(ValueError):
        TorrentLeechSettings(rate_limit=1)
