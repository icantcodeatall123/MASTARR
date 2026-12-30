"""The Cardigann engine end to end.

Three Prowlarr definitions copied unchanged from reference/Indexers/definitions/v11 (tests/indexers/cardigann/data:
1337x for HTML, 0dayfiles-api for a UNIT3D JSON API, showrss for XML) run against fake sites, and a custom definition
covers form, cookie and captcha logins, merged rows, date headers and a private download link.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.core import crypto
from mastarr.db import session_scope
from mastarr.indexers import status
from mastarr.indexers.base import IndexerDefinition
from mastarr.indexers.cardigann import settings as cardigann_settings
from mastarr.indexers.cardigann import store
from mastarr.indexers.cardigann.indexer import Cardigann
from mastarr.indexers.generators import MovieInfo, MovieSearchCriteria, SeriesInfo, SingleEpisodeSearchCriteria
from mastarr.indexers.release import IndexerFlag
from mastarr.models import IndexerRow

from ..test_torrentleech import TORRENT

DATA = Path(__file__).parent / "data"
MATRIX = MovieSearchCriteria(MovieInfo("The Matrix", 1999, "tt0133093", 603), scene_titles=["The Matrix"])
HTML = {"content-type": "text/html; charset=utf-8"}

TEST_TRACKER = """---
id: testtracker
name: Test Tracker
description: "A private tracker for tests"
language: en-US
type: private
encoding: UTF-8
links:
  - https://tracker.test/
legacylinks:
  - https://old.tracker.test/

caps:
  categorymappings:
    - {id: 1, cat: Movies/HD, desc: "Movies HD"}
    - {id: 2, cat: TV/HD, desc: "TV HD"}
    - {id: 3, cat: Movies/UHD, desc: "Movies 4K", default: true}
  modes:
    search: [q]
    tv-search: [q, season, ep]
    movie-search: [q, imdbid]

settings:
  - name: username
    type: text
    label: Username
  - name: password
    type: password
    label: Password
  - name: freeleech
    type: checkbox
    label: Freeleech only
    default: false
  - name: sort
    type: select
    label: Sort
    default: added
    options:
      added: Date added
      seeders: Seeders
  - name: info_note
    type: info
    label: About
    default: "Use your <b>site</b> account."

login:
  path: login.php
  method: form
  form: form#login
  inputs:
    username: "{{ .Config.username }}"
    password: "{{ .Config.password }}"
  error:
    - selector: div.error
  test:
    path: index.php
    selector: a[href="logout.php"]

search:
  paths:
    - path: browse.php
  inputs:
    search: "{{ .Keywords }}"
    $raw: "{{ range .Categories }}c{{.}}=1&{{end}}"
    imdb: "{{ .Query.IMDBID }}"
    free: "{{ if .Config.freeleech }}1{{ else }}{{ end }}"
    sort: "{{ .Config.sort }}"
  rows:
    selector: table.torrents > tbody > tr:not(.date)
    after: 1
    dateheaders:
      selector: td.date-header
      filters:
        - name: dateparse
          args: "2006-01-02"
  fields:
    category:
      selector: a[href*="cat="]
      attribute: href
      filters:
        - name: querystring
          args: cat
    title:
      selector: a.title
      remove: span.tag
    details:
      selector: a.title
      attribute: href
    download:
      selector: a[href^="download.php"]
      attribute: href
    size:
      selector: td.size
    seeders:
      selector: td.seeders
    leechers:
      selector: td.leechers
    grabs:
      selector: td.snatched
      optional: true
      default: 0
    imdbid:
      selector: a[href*="imdb.com/title/tt"]
      attribute: href
    downloadvolumefactor:
      case:
        img[alt="Free"]: 0
        "*": 1
    uploadvolumefactor:
      text: 1
"""


@pytest.fixture
def definitions(config_dir: Path) -> Iterator[Path]:
    folder = config_dir / "definitions"
    (folder / "custom").mkdir(parents=True, exist_ok=True)
    for path in DATA.glob("*.yml"):
        shutil.copy(path, folder / path.name)
    (folder / "custom" / "testtracker.yml").write_text(TEST_TRACKER, encoding="utf-8")
    store.clear_cache()
    yield folder
    store.clear_cache()


def make(file: str, **values: Any) -> Cardigann:
    with session_scope() as db:
        row = IndexerRow(name=f"{file} {db.query(IndexerRow).count()}", implementation="Cardigann", settings={})
        db.add(row)
        db.flush()
        indexer_id = row.id
    model = cardigann_settings.settings_model(file)
    return Cardigann(IndexerDefinition(indexer_id, file, "Cardigann", model(definition_file=file, **values)), timezone="UTC")


def path_and_query(request: httpx.Request) -> str:
    return request.url.raw_path.decode()


# -- 1337x (HTML) ------------------------------------------------------------------------------------------------------------


def x_row(tid: int, title: str, cat: int, date: str, size: str, seeders: int = 50, leechers: int = 3, slug: str | None = None) -> str:
    slug = slug or title.replace(".", "-")
    return (
        f'<tr><td class="coll-1 name"><a href="/sub/{cat}/0/" class="icon"><i class="flaticon-hd"></i></a>'
        f'<a href="/torrent/{tid}/{slug}/">{title}</a></td>'
        f'<td class="coll-2 seeds">{seeders}</td><td class="coll-3 leeches">{leechers}</td><td class="coll-date">{date}</td>'
        f'<td class="coll-4 size mob-uploader">{size}</td><td class="coll-5 uploader"><a href="/user/GRP/">GRP</a></td></tr>'
    )


def x_page(*rows: str) -> str:
    return "<html><body><table class='table-list'><thead><tr><th>name</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></body></html>"


async def test_1337x_html_search(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    pages = [
        x_page(
            x_row(240001, "The.Matrix.1999.1080p.BluRay.x264-GRP", 42, "7am Sep. 14th", "10.5 GB"),
            x_row(240002, "The Matrix Reloaded 2003...", 76, "Apr. 18th '11", "40 GB", slug="The-Matrix-Reloaded-2003-2160p-UHD-x265-GRP"),
        ),
        x_page(x_row(240003, "The.Matrix.Resurrections.S01E01.720p-GRP", 41, "12:25am", "1 GB")),
    ]
    seen = mock_http(lambda request: httpx.Response(200, text=pages[min(len(seen) - 1, 1)], headers=HTML))
    indexer = make("1337x")
    releases = await indexer.fetch_movie(MATRIX)

    assert indexer.last_error is None
    # page 2 returned fewer rows than page 1, so pages 3 and 4 aren't asked for (Prowlarr's paging with PageSize 1)
    assert [path_and_query(r) for r in seen] == ["/sort-search/The%20Matrix%201999/time/desc/1/", "/sort-search/The%20Matrix%201999/time/desc/2/"]
    # the TV result is outside Radarr's movie categories
    assert [r.title for r in releases] == ["The.Matrix.1999.1080p.BluRay.x264-GRP", "The Matrix Reloaded 2003 2160p UHD x265-GRP"]
    first, second = releases
    assert first.categories == [2040, 100042] and second.categories == [2045, 100076]
    assert first.info_url == "https://1337x.to/torrent/240001/The-Matrix-1999-1080p-BluRay-x264-GRP/"
    assert first.download_url == first.info_url  # the .torrent and magnet are on the details page
    assert first.guid.startswith("cardigann:")
    assert (first.size, first.seeders, first.peers) == (11274289152, 50, 53)
    assert first.publish_date == datetime(datetime.now(UTC).year, 9, 14, 7, 0, tzinfo=UTC)
    assert second.publish_date == datetime(2011, 4, 18, tzinfo=UTC)
    assert first.description == "Uploader: GRP"
    assert IndexerFlag.FREELEECH in first.indexer_flags
    assert first.indexer == "1337x"


async def test_1337x_download_selectors(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    magnet = "magnet:?xt=urn:btih:0123456789ABCDEF0123456789ABCDEF01234567&dn=x"
    details = f'<html><body><ul><li><a href="{magnet}">Magnet</a></li><li><a href="http://itorrents.org/torrent/X.torrent">iTorrents</a></li></ul></body></html>'

    def site(request: httpx.Request) -> httpx.Response:
        if request.url.host == "itorrents.net":
            return httpx.Response(200, content=TORRENT, headers={"content-type": "application/x-bittorrent"})
        return httpx.Response(200, text=details, headers=HTML)

    seen = mock_http(site)
    link = "https://1337x.to/torrent/240001/The-Matrix/"
    assert await make("1337x").download(link) == magnet.encode()
    seen.clear()
    assert await make("1337x", primarydownloadlink="//itorrents.").download(link) == TORRENT
    # the details page, the link test (Prowlarr's TestLinkTorrent), then the download itself
    assert [str(r.url) for r in seen] == [link, "https://itorrents.net/torrent/X.torrent", "https://itorrents.net/torrent/X.torrent"]


# -- 0dayfiles (UNIT3D JSON API) -----------------------------------------------------------------------------------------------


def unit3d_row(**overrides: Any) -> dict[str, Any]:
    attributes = {
        "name": "The.Matrix.1999.1080p.BluRay.x264-GRP",
        "category_id": 18,
        "num_file": 1,
        "files": [{"name": "The.Matrix.1999.1080p.BluRay.x264-GRP.mkv", "size": 10737418240}],
        "details_link": "https://0dayfiles.net/torrents/1",
        "download_link": "https://0dayfiles.net/torrent/download/1.RSSKEYSECRET",
        "meta": {"poster": "https://image.tmdb.org/t/p/w92/poster.jpg", "genres": "Action, Science Fiction"},
        "imdb_id": 133093,
        "tmdb_id": 603,
        "tvdb_id": 0,
        "internal": True,
        "seeders": 50,
        "leechers": 3,
        "times_completed": 100,
        "created_at": "2021-10-18T00:34:50.000000Z",
        "size": 10737418240,
        "featured": False,
        "freeleech": "100%",
        "double_upload": False,
    }
    attributes.update(overrides)
    return {"type": "torrent", "id": "1", "attributes": attributes}


async def test_unit3d_json_api(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    body = {"data": [unit3d_row(), unit3d_row(name="Other", files=[], num_file=3, download_link="https://0dayfiles.net/torrent/download/2.RSSKEYSECRET", freeleech="25%", internal=False)]}
    seen = mock_http(lambda request: httpx.Response(200, text=json.dumps(body), headers={"content-type": "application/json"}))
    indexer = make("0dayfiles-api", apikey="APIKEYSECRET")
    releases = await indexer.fetch_movie(MATRIX)

    assert indexer.last_error is None
    request = seen[0]
    assert request.headers["authorization"] == "Bearer APIKEYSECRET"
    query = parse_qs(request.url.query.decode())
    assert query["categories[]"] == ["9", "10", "11", "12", "13", "14", "17", "18", "19", "20", "58"]
    assert {k: v[0] for k, v in query.items() if k != "categories[]"} == {"imdbId": "0133093", "tmdbId": "603", "sortField": "created_at", "sortDirection": "desc", "perPage": "100"}

    first, second = releases
    # single file releases use the file name (single_file_release_use_filename defaults to on)
    assert (first.title, second.title) == ("The.Matrix.1999.1080p.BluRay.x264-GRP.mkv", "Other")
    # "2021-10-18T00:34:50Z" reaches the definition as Newtonsoft prints a date: 10/18/2021 00:34:50
    assert first.publish_date == datetime(2021, 10, 18, 0, 34, 50, tzinfo=UTC)
    assert (first.imdb_id, first.tmdb_id, first.categories) == (133093, 603, [2040, 100018])
    assert first.description == "Internal | Action, Science Fiction" and first.genres == ["Action", "Science Fiction"]
    assert IndexerFlag.INTERNAL in first.indexer_flags and IndexerFlag.FREELEECH in first.indexer_flags
    assert second.download_volume_factor == 0.75 and IndexerFlag.INTERNAL not in second.indexer_flags
    assert (first.minimum_ratio, first.minimum_seed_time) == (1.0, 604800)
    # the download link carries the RSS key, so the guid the API hands out is a hash of it
    assert "RSSKEYSECRET" not in first.guid and first.guid != second.guid


async def test_unit3d_rejected_key_is_reported(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    def site(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/torrents":  # the "login": a GET whose page names the problem
            return httpx.Response(200, text='<html><body><a href="/login">Log in</a></body></html>', headers=HTML)
        return httpx.Response(401, text="Unauthenticated.")

    mock_http(site)
    indexer = make("0dayfiles-api", apikey="wrong")
    assert await indexer.fetch_movie(MATRIX) == []
    assert indexer.last_error == "Error: The API key was not accepted by https://0dayfiles.net/."


# -- showRSS (XML) ----------------------------------------------------------------------------------------------------------------


def rss_item(title: str, info_hash: str) -> str:
    return (
        f"<item><title>{title}</title><raw_title>{title}</raw_title><link>magnet:?xt=urn:btih:{info_hash}&amp;dn=x</link>"
        "<pubDate>Sat, 18 Jul 2026 07:33:19 +0000</pubDate></item>"
    )


async def test_showrss_xml_with_andmatch(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    feed = (
        "<?xml version='1.0' encoding='UTF-8'?><rss version='2.0'><channel><title>showRSS</title>"
        + rss_item("Breaking Bad S01E01 1080p WEB", "A" * 40)
        + rss_item("Breaking Bad S01E01 480p", "B" * 40)
        + rss_item("Better Call Saul S01E01 1080p", "C" * 40)
        + "</channel></rss>"
    )
    seen = mock_http(lambda request: httpx.Response(200, text=feed, headers={"content-type": "application/rss+xml"}))
    indexer = make("showrss")
    criteria = SingleEpisodeSearchCriteria(SeriesInfo("Breaking Bad", tvdb_id=81189), ["Breaking Bad"], season_number=1, episode_number=1)
    releases = await indexer.fetch_episode(criteria)

    assert path_and_query(seen[0]) == "/other/all.rss"
    # andmatch keeps the releases naming at least two of the searched words
    assert [(r.title, r.categories) for r in releases] == [("Breaking Bad S01E01 1080p WEB", [5040]), ("Breaking Bad S01E01 480p", [5030])]
    first = releases[0]
    assert first.magnet_url == "magnet:?xt=urn:btih:" + "A" * 40 + "&dn=x" and first.download_url is None
    assert first.info_hash == "A" * 40
    assert first.publish_date == datetime(2026, 7, 18, 7, 33, 19, tzinfo=UTC)
    assert first.size == 536870912


# -- custom definition: form login, merged rows, date headers ---------------------------------------------------------------------

LANDING = """<html><body><form id="login" action="takelogin.php" method="post">
<input type="hidden" name="csrf" value="tok123"><input name="username"><input type="password" name="password">
<input type="checkbox" name="keep" value="1"><input type="submit" name="go" value="Log in" disabled>
</form>{captcha}</body></html>"""

RESULTS = """<html><body><a href="logout.php">Log out</a><table class="torrents"><tbody>
<tr class="date"><td class="date-header">2024-03-01</td></tr>
<tr><td><a href="browse.php?cat=1">Movies</a></td><td><a class="title" href="details.php?id=7">The Matrix 1999 1080p BluRay x264-GRP<span class="tag">NEW</span></a>
<img alt="Free"></td><td><a href="download.php?id=7&amp;passkey=PASSKEYSECRET">DL</a></td></tr>
<tr><td class="size">8.5 GB</td><td class="seeders">12</td><td class="leechers">1</td><td><a href="https://www.imdb.com/title/tt0133093/">IMDb</a></td></tr>
<tr class="date"><td class="date-header">2024-02-28</td></tr>
<tr><td><a href="browse.php?cat=3">4K</a></td><td><a class="title" href="details.php?id=8">The Matrix 1999 2160p UHD x265-GRP</a></td>
<td><a href="download.php?id=8&amp;passkey=PASSKEYSECRET">DL</a></td></tr>
<tr><td class="size">40 GB</td><td class="seeders">5</td><td class="leechers">0</td><td class="snatched">9</td></tr>
</tbody></table></body></html>"""


class FakeTracker:
    def __init__(self, password: str = "hunter2", captcha: bool = False) -> None:
        self.password = password
        self.captcha = captcha
        self.logins: list[dict[str, list[str]]] = []
        self.searches: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        cookie = request.headers.get("cookie", "")
        if path == "/login.php":
            image = '<img id="captcha" src="captcha.php?r=1">' if self.captcha else ""
            return httpx.Response(200, text=LANDING.format(captcha=image), headers=[*HTML.items(), ("set-cookie", "PHPSESSID=landing; path=/")])
        if path == "/captcha.php":
            return httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
        if path == "/takelogin.php":
            form = parse_qs(request.content.decode())
            self.logins.append(form)
            if form.get("password") != [self.password] or (self.captcha and form.get("captcha") != ["XK3P"]):
                return httpx.Response(200, text='<div class="error">Wrong password</div>' + LANDING.format(captcha=""), headers=HTML)
            return httpx.Response(302, headers=[("location", "/index.php"), ("set-cookie", "uid=1; path=/"), ("set-cookie", "pass=session; path=/")])
        if path == "/index.php":
            return httpx.Response(200, text='<a href="logout.php">Log out</a>', headers=HTML)
        if path == "/browse.php":
            self.searches.append(path_and_query(request))
            if "pass=session" not in cookie:
                return httpx.Response(200, text=LANDING.format(captcha=""), headers=HTML)
            return httpx.Response(200, text=RESULTS, headers=HTML)
        return httpx.Response(404)


async def test_form_login_then_merged_rows(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    site = FakeTracker()
    seen = mock_http(site)
    indexer = make("testtracker", username="me", password="hunter2")
    releases = await indexer.fetch_movie(MATRIX)

    assert indexer.last_error is None
    assert [(r.method, r.url.path) for r in seen] == [
        ("GET", "/browse.php"), ("GET", "/login.php"), ("POST", "/takelogin.php"), ("GET", "/index.php"), ("GET", "/browse.php"),
    ]  # fmt: skip
    assert site.searches[0] == "/browse.php?c1=1&c3=1&imdb=tt0133093&sort=added"
    # hidden inputs kept, the unticked checkbox and the disabled button left out
    assert site.logins == [{"csrf": ["tok123"], "username": ["me"], "password": ["hunter2"]}]
    assert seen[2].headers["referer"] == "https://tracker.test/login.php"
    with session_scope() as db:
        assert status.get_cookies(db, indexer.definition.id) == {"PHPSESSID": "landing", "uid": "1", "pass": "session"}

    first, second = releases
    assert first.title == "The Matrix 1999 1080p BluRay x264-GRP"  # the span.tag removed
    assert first.categories == [2040, 100001] and second.categories == [2045, 100003]
    assert (first.size, first.seeders, first.peers, first.grabs) == (9126805504, 12, 13, 0)
    assert second.grabs == 9
    assert first.imdb_id == 133093 and second.imdb_id == 0
    assert first.download_volume_factor == 0.0 and second.download_volume_factor == 1.0
    assert first.publish_date == datetime(2024, 3, 1, tzinfo=UTC) and second.publish_date == datetime(2024, 2, 28, tzinfo=UTC)
    assert first.info_url == "https://tracker.test/details.php?id=7"
    assert first.download_url == "https://tracker.test/download.php?id=7&passkey=PASSKEYSECRET"
    assert "PASSKEYSECRET" not in first.guid
    assert first.magnet_url is None  # private: no magnet from an info hash


async def test_form_login_error_is_reported(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    mock_http(FakeTracker())
    indexer = make("testtracker", username="me", password="wrong")
    assert await indexer.fetch_movie(MATRIX) == []
    assert indexer.last_error == "Error: Wrong password"
    failures = await make("testtracker", username="me", password="wrong").test()
    assert [(f.property_name, f.message) for f in failures] == [("username", "Error: Wrong password")]


async def test_captcha_from_the_login_page_is_submitted(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    text = TEST_TRACKER.replace("  error:\n", "  captcha:\n    type: image\n    selector: img#captcha\n    input: captcha\n  error:\n")
    (definitions / "custom" / "testtracker.yml").write_text(text, encoding="utf-8")
    site = FakeTracker(captcha=True)
    seen = mock_http(site)

    # an automatic login can't solve a captcha
    indexer = make("testtracker", username="me", password="hunter2")
    assert await indexer.fetch_movie(MATRIX) == []
    assert indexer.last_error == "Found captcha during automatic login, aborting"

    # the UI shows the image, the user types it in, and the next login sends it with the same page's form
    captcha = await make("testtracker", username="me", password="hunter2").get_configuration_for_setup(False)
    assert captcha == {"type": "image", "content_type": "image/png", "image": "iVBORw=="}
    seen.clear()
    indexer = make("testtracker", username="me", password="hunter2", cardigann_captcha="XK3P")
    assert len(await indexer.fetch_movie(MATRIX)) == 2
    assert [r.url.path for r in seen].count("/login.php") == 0
    assert site.logins[-1]["captcha"] == ["XK3P"]


async def test_cookie_login_uses_the_cookie_setting(db: None, definitions: Path, mock_http) -> None:  # noqa: ANN001
    text = TEST_TRACKER.replace("  method: form\n", "  method: cookie\n").replace(
        "  - name: password\n    type: password\n    label: Password\n", "  - name: password\n    type: password\n    label: Password\n  - name: cookie\n    type: text\n    label: Cookie\n"
    )
    (definitions / "custom" / "testtracker.yml").write_text(text, encoding="utf-8")
    seen = mock_http(FakeTracker())
    indexer = make("testtracker", cookie="uid=1; pass=session; path=/")
    assert len(await indexer.fetch_movie(MATRIX)) == 2
    assert seen[0].headers["cookie"] == "uid=1; pass=session"


# -- settings and the API -------------------------------------------------------------------------------------------------------------


def test_settings_model_follows_the_definition(config_dir: Path, definitions: Path) -> None:
    model = cardigann_settings.settings_model("testtracker")
    settings = model(definition_file="testtracker", password="x", base_url="https://old.tracker.test/")
    assert settings.base_url == "https://tracker.test/"  # legacy links become the first link
    assert settings.extra_field_data() == {"username": "", "password": "x", "freeleech": False, "sort": "added"}
    with pytest.raises(ValueError):
        model(definition_file="testtracker", sort="nonsense")
    schema = cardigann_settings.json_schema(model)
    props = schema["properties"]
    assert props["password"]["secret"] is True
    assert props["sort"]["enum"] == ["added", "seeders"] and props["sort"]["enum_labels"] == {"added": "Date added", "seeders": "Seeders"}
    assert props["info_4"] == {"title": "About", "description": "Use your site account.", "widget": "info", "site": True}
    assert props["username"]["site"] is True and "site" not in props["base_url"]
    assert list(props)[-5:] == ["username", "password", "freeleech", "sort", "info_4"]
    assert cardigann_settings.field_name("2fa_code") == "s_2fa_code" and cardigann_settings.field_name("filter-id") == "filter_id"


def test_api_lists_definitions_and_keeps_site_secrets(admin_client: TestClient, definitions: Path) -> None:
    r = admin_client.get("/api/v1/indexer/definitions")
    assert r.status_code == 200
    listed = {d["file"]: d for d in r.json()}
    assert set(listed) == {"1337x", "0dayfiles-api", "showrss", "testtracker"}
    assert listed["testtracker"]["custom"] is True and listed["1337x"]["privacy"] == "public"

    schema = admin_client.get("/api/v1/indexer/definitions/0dayfiles-api/schema").json()
    assert schema["implementation"] == "Cardigann" and schema["defaults"]["definition_file"] == "0dayfiles-api"
    assert schema["json_schema"]["properties"]["apikey"]["secret"] is True
    assert admin_client.get("/api/v1/indexer/definitions/nope/schema").status_code == 404

    body = {"name": "0DayFiles", "implementation": "Cardigann", "settings": {**schema["defaults"], "apikey": "APIKEYSECRET"}}
    r = admin_client.post("/api/v1/indexer?force_save=true", json=body)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["settings"]["apikey"] == "********"
    with session_scope() as db:
        stored = db.get(IndexerRow, created["id"]).settings
    assert stored["apikey"].startswith("enc:") and stored["definition_file"] == "0dayfiles-api"
    # a masked secret sent back keeps the stored one
    r = admin_client.put(f"/api/v1/indexer/{created['id']}?force_save=true", json={**body, "settings": created["settings"]})
    assert r.status_code == 200, r.text
    with session_scope() as db:
        assert crypto.decrypt(db.get(IndexerRow, created["id"]).settings["apikey"]) == "APIKEYSECRET"

    missing = admin_client.post("/api/v1/indexer?force_save=true", json={"name": "Nope", "implementation": "Cardigann", "settings": {"definition_file": "nope"}})
    assert missing.status_code == 422
