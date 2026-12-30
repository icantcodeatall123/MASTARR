"""Radarr/Sonarr IndexerTests/TorznabTests/TorznabFixture and NewznabTests/NewznabCapabilitiesProviderFixture."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

import httpx
import pytest

from mastarr.db import session_scope
from mastarr.indexers import status
from mastarr.indexers.base import IndexerDefinition
from mastarr.indexers.generators import NewznabCapabilities, NewznabCategory
from mastarr.indexers.settings import TorznabSettings
from mastarr.indexers.torznab import Torznab
from mastarr.indexers.torznab_parser import parse_capabilities
from mastarr.models import IndexerRow

from .conftest import read_data

CAPS_CATEGORY_1 = """<?xml version="1.0" encoding="UTF-8"?>
<caps><server title="test"/><searching><search available="yes" supportedParams="q"/><movie-search available="yes" supportedParams="q,imdbid"/><tv-search available="yes" supportedParams="q,season,ep"/></searching>
<categories><category id="1" name="Test"/></categories></caps>"""


def _make(base_url: str = "http://indexer.local/", api_path: str = "/api") -> Torznab:
    with session_scope() as db:
        row = IndexerRow(name="Torznab", implementation="Torznab", settings={})
        db.add(row)
        db.flush()
        indexer_id = row.id
    settings = TorznabSettings(base_url=base_url, api_path=api_path, movie_categories=[1], tv_categories=[1])
    return Torznab(IndexerDefinition(indexer_id, "Torznab", "Torznab", settings))


def _feed(feed: str) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=CAPS_CATEGORY_1, headers={"content-type": "application/xml"})
        return httpx.Response(200, text=feed, headers={"content-type": "application/rss+xml"})

    return handler


async def test_should_parse_recent_feed_from_torznab_hdaccess_net(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(_feed(read_data("torznab_hdaccess_net.xml")))
    subject = _make()
    releases = await subject.fetch_recent()
    assert len(releases) == 5
    r = releases[0]
    assert r.title == "Better Call Saul S01E05 Alpine Shepherd 1080p NF WEBRip DD5.1 x264"
    assert r.download_protocol == "torrent"
    assert r.download_url == "https://hdaccess.net/download.php?torrent=11515&passkey=123456"
    assert r.info_url == "https://hdaccess.net/details.php?id=11515&hit=1"
    assert r.comment_url == "https://hdaccess.net/details.php?id=11515&hit=1#comments"
    assert r.indexer == "Torznab"
    assert r.publish_date == datetime(2015, 3, 14, 21, 10, 42, tzinfo=UTC)
    assert r.size == 2538463390
    assert r.info_hash == "63e07ff523710ca268567dad344ce1e0e6b7e8a3"
    assert r.seeders == 7
    assert r.peers == 7
    # Sonarr's fixture: tvdb/rage ids
    assert r.tvdb_id == 273181
    assert r.tv_rage_id == 37780


async def test_should_parse_recent_feed_from_torznab_tpb(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(_feed(read_data("torznab_tpb.xml")))
    releases = await _make().fetch_recent()
    assert len(releases) == 5
    r = releases[0]
    magnet = (
        "magnet:?xt=urn:btih:9fb267cff5ae5603f07a347676ec3bf3e35f75e1&dn=Game+of+Thrones+S05E02+HDTV+x264-Xclusive+%5Beztv%5D"
        "&tr=udp:%2F%2Fopen.demonii.com:1337&tr=udp:%2F%2Ftracker.coppersurfer.tk:6969&tr=udp:%2F%2Ftracker.leechers-paradise.org:6969"
        "&tr=udp:%2F%2Fexodus.desync.com:6969"
    )
    assert r.title == "Series Title S05E02 HDTV x264-Xclusive [eztv]"
    assert r.magnet_url == magnet
    assert r.download_url == magnet
    assert r.info_url == "https://thepiratebay.se/torrent/11811366/Series_Title_S05E02_HDTV_x264-Xclusive_%5Beztv%5D"
    assert r.comment_url == "https://thepiratebay.se/torrent/11811366/Series_Title_S05E02_HDTV_x264-Xclusive_%5Beztv%5D"
    assert r.publish_date == datetime(2015, 4, 12, 3, 34, 0, tzinfo=UTC)  # Sat, 11 Apr 2015 21:34:00 -0600
    assert r.size == 388895872
    assert r.info_hash == "9fb267cff5ae5603f07a347676ec3bf3e35f75e1"
    assert r.seeders == 34128
    assert r.peers == 36724


async def test_should_parse_recent_feed_from_torznab_animetosho(db: None, mock_http) -> None:  # noqa: ANN001
    mock_http(_feed(read_data("torznab_animetosho.xml")))
    releases = await _make().fetch_recent()
    assert len(releases) == 2
    r = releases[0]
    assert r.title == "[finFAGs]_Frame_Arms_Girl_07_(1280x720_TV_AAC)_[1262B6F7].mkv"
    assert r.download_url == "http://storage.localhost/torrents/123451.torrent"
    assert r.info_url == "https://localhost/view/finfags-_frame_arms_girl_07_-1280x720_tv_aac-_-1262b6f7-mkv.123451"
    assert r.comment_url == "https://localhost/view/finfags-_frame_arms_girl_07_-1280x720_tv_aac-_-1262b6f7-mkv.123451"
    assert r.publish_date == datetime(2017, 5, 17, 20, 36, 6, tzinfo=UTC)
    assert r.size == 316477946
    assert r.tmdb_id == 0
    assert r.tvdb_id == 0
    assert r.info_hash == "2d69a861bef5a9f2cdf791b7328e37b7953205e1"
    assert r.seeders is None
    assert r.peers is None


@pytest.mark.parametrize(("max_size", "default", "expected"), [(30, 25, 30), (250, 25, 100), (250, 200, 200)])
async def test_page_size_from_caps(db: None, max_size: int, default: int, expected: int, monkeypatch: pytest.MonkeyPatch) -> None:
    # should_use_best_pagesize_reported_by_caps / should_not_use_pagesize_over_100_even_if_reported_in_caps /
    # should_use_pagesize_over_100_if_reported_in_caps
    subject = _make()

    async def caps() -> NewznabCapabilities:
        return NewznabCapabilities(max_page_size=max_size, default_page_size=default, categories=[NewznabCategory(1, "x")])

    monkeypatch.setattr(subject, "get_capabilities", caps)
    assert await subject.page_size() == expected


def test_url_and_api_not_jackett_all() -> None:
    assert TorznabSettings(base_url="http://localhost:9117/", api_path="/api")


@pytest.mark.parametrize("base_url", ["http://localhost:9117/torznab/all/api", "http://localhost:9117/api/v2.0/indexers/all/results/torznab"])
async def test_jackett_all_url_should_warn(db: None, mock_http, base_url: str) -> None:  # noqa: ANN001
    mock_http(_feed(read_data("torznab_tpb.xml")))
    failures = await _make(base_url=base_url).test()
    assert not any(not f.is_warning for f in failures)  # IsValid
    assert any(f.is_warning for f in failures)  # HasWarnings


@pytest.mark.parametrize("api_path", ["/torznab/all/api", "/api/v2.0/indexers/all/results/torznab"])
async def test_jackett_all_api_should_warn(db: None, mock_http, api_path: str) -> None:  # noqa: ANN001
    mock_http(_feed(read_data("torznab_tpb.xml")))
    failures = await _make(api_path=api_path).test()
    assert not any(not f.is_warning for f in failures)
    assert any(f.is_warning for f in failures)


async def test_invalid_api_key_is_reported_and_backs_off(db: None, mock_http) -> None:  # noqa: ANN001
    error = '<?xml version="1.0" encoding="UTF-8"?><error code="100" description="Incorrect user credentials"/>'
    mock_http(lambda r: httpx.Response(200, text=error, headers={"content-type": "application/xml"}))
    subject = _make()
    failures = await subject.test()
    assert [f.message for f in failures] == ["Invalid API Key"] or "Invalid API key" in failures[0].message

    releases = await subject.fetch_recent()
    assert releases == []
    assert subject.last_error == "Invalid API key"
    with session_scope() as s:
        assert status.get_status(s, subject.definition.id).escalation_level == 1


async def test_rate_limited_response_uses_retry_after(db: None, mock_http) -> None:  # noqa: ANN001
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("t") == "caps":
            return httpx.Response(200, text=CAPS_CATEGORY_1)
        return httpx.Response(429, headers={"retry-after": "7200"})

    mock_http(handler)
    subject = _make()
    assert await subject.fetch_recent() == []
    with session_scope() as s:
        row = status.get_status(s, subject.definition.id)
        assert row.disabled_till is not None
        assert (row.disabled_till - row.most_recent_failure).total_seconds() >= 7200


async def test_request_url_matches_radarr(db: None, mock_http) -> None:  # noqa: ANN001
    seen = mock_http(_feed(read_data("torznab_tpb.xml")))
    subject = _make()
    subject.settings.api_key = "abcd"
    await subject.fetch_recent()
    feed = [str(r.url) for r in seen if r.url.params.get("t") != "caps"]
    assert feed == ["http://indexer.local/api?t=movie&cat=1&extended=1&apikey=abcd&offset=0&limit=100"]


# -- capabilities --------------------------------------------------------------------------------------


@pytest.fixture
def caps_xml() -> str:
    return read_data("newznab_caps.xml")


def test_should_report_pagesize(caps_xml: str) -> None:
    caps = parse_capabilities(caps_xml, "http://indxer.local/api?t=caps")
    assert caps.default_page_size == 25
    assert caps.max_page_size == 60


def test_should_use_default_pagesize_if_missing(caps_xml: str) -> None:
    caps = parse_capabilities(caps_xml.replace("<limits", "<abclimits"), "")
    assert caps.default_page_size == 100
    assert caps.max_page_size == 100


def test_should_throw_if_xml_invalid(caps_xml: str) -> None:
    import xml.etree.ElementTree as ET

    with pytest.raises(ET.ParseError):
        parse_capabilities(caps_xml.replace("<limits", "<>"), "")


async def test_should_not_throw_on_xml_data_unexpected(db: None, mock_http, caps_xml: str) -> None:  # noqa: ANN001
    mock_http(lambda r: httpx.Response(200, text=caps_xml.replace("5030", "asdf")))
    assert await _make().get_capabilities() is not None


async def test_should_not_request_same_caps_twice(db: None, mock_http, caps_xml: str) -> None:  # noqa: ANN001
    seen = mock_http(lambda r: httpx.Response(200, text=caps_xml))
    subject = _make()
    await subject.get_capabilities()
    await subject.get_capabilities()
    assert len(seen) == 1


async def test_should_throw_if_failed_to_get(db: None, mock_http) -> None:  # noqa: ANN001
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    mock_http(boom)
    with pytest.raises(httpx.ConnectError):
        await _make().get_capabilities()


def test_should_use_default_searchengine_if_missing(caps_xml: str) -> None:
    caps = parse_capabilities(caps_xml, "")
    assert caps.text_search_engine == "sphinx"
    assert caps.movie_text_search_engine == "sphinx"


def test_should_use_specified_searchengine(caps_xml: str) -> None:
    caps = parse_capabilities(caps_xml.replace("<search ", '<search searchEngine="raw" ').replace("<movie-search ", '<movie-search searchEngine="raw2" '), "")
    assert caps.text_search_engine == "raw"
    assert caps.movie_text_search_engine == "raw2"
