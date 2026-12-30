"""Prowlarr ParserTests/ParseUtilFixture, Radarr IndexerTests/BasicRssParserFixture (ParseSize) and
XElementExtensionsFixture (ParseDate), plus the .NET URL encoders."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mastarr.indexers import parse_util
from mastarr.indexers.torznab_parser import parse_date


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1023.4 KB", 1047961),
        ("1023.4 MB", 1073112678),
        ("1,023.4 MB", 1073112678),
        ("1.023,4 MB", 1073112678),
        ("1 023,4 MB", 1073112678),
        ("1.023.4 MB", 1073112678),
        ("1023.4 GB", 1098867382681),
        ("1023.4 TB", 1125240199865958),
    ],
)
def test_should_parse_size(value: str, expected: int) -> None:
    assert parse_util.get_bytes(value) == expected


def test_should_normalize_multiple_spaces() -> None:
    assert parse_util.normalize_multi_spaces(" some  string ") == "some string"


@pytest.mark.parametrize(("value", "expected"), [("1", 1), ("11", 11), ("1000 grabs", 1000), ("2.222", 2222), ("2,222", 2222), ("2 222", 2222), ("2,22", 222)])
def test_should_parse_int_from_string(value: str, expected: int) -> None:
    assert parse_util.coerce_int(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("1.0", 1.0), ("1.1", 1.1), ("1000 grabs", 1000.0), ("2.222", 2.222), ("2,222", 2.222), ("2.222,22", 2222.22), ("2,222.22", 2222.22), ("2 222", 2222.0), ("2,22", 2.22)],
)
def test_should_parse_double_from_string(value: str, expected: float) -> None:
    assert parse_util.coerce_double(value) == expected


@pytest.mark.parametrize(("value", "expected"), [(None, None), ("", None), ("1", 1), ("1000 grabs", 1000), ("asdf123asdf", 123), ("asdf123asdf456asdf", 123)])
def test_should_parse_long_from_string(value: str | None, expected: int | None) -> None:
    assert parse_util.get_long_from_string(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("tt0183790", "tt0183790"),
        ("0183790", "tt0183790"),
        ("183790", "tt0183790"),
        ("tt10001870", "tt10001870"),
        ("10001870", "tt10001870"),
        ("tt", None),
        ("tt0", None),
        ("abc", None),
        ("abc0", None),
        ("0", None),
        ("", None),
        (None, None),
    ],
)
def test_should_parse_full_imdb_id_from_string(value: str | None, expected: str | None) -> None:
    assert parse_util.get_full_imdb_id(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("5.64 GB", 6055903887),
        ("5.54 GiB", 5948529705),
        ("398.62 MiB", 417983365),
        ("7,162.1MB", 7510006170),
        ("162.1MB", 169974170),
        ("398.62 MB", 417983365),
        ("845 MB", 886046720),
        ("7,162,100.0KB", 7333990400),
        ("12341234", 12341234),
    ],
)
def test_rss_should_parse_size(value: str, expected: int) -> None:
    assert parse_util.parse_size(value, True) == expected


@pytest.mark.parametrize("value", ["100 Kbps", "100 Kb/s", " 12341234", "12341234 other"])
def test_rss_should_not_parse_size(value: str) -> None:
    assert parse_util.parse_size(value, True) == 0


@pytest.mark.parametrize("value", ["Wed, 07 Aug 2013 20:37:48 +0000", "Wed, 07 Aug 2013 18:08:46 MST"])
def test_should_parse_date(value: str) -> None:
    date = parse_date(value)
    assert date.year == 2013
    assert date.utcoffset() == timedelta(0)


def test_named_zone_is_dropped_like_dotnet() -> None:
    assert parse_date("Wed, 07 Aug 2013 18:08:46 MST").hour == 18


@pytest.mark.parametrize(
    ("value", "expected"),
    [("The Matrix", "The+Matrix"), ("a&b", "a%26b"), ("100%", "100%25"), ("(x)!*", "(x)!*"), ("~", "%7E"), ("é", "%C3%A9")],
)
def test_web_url_encode_matches_dotnet(value: str, expected: str) -> None:
    assert parse_util.web_url_encode(value) == expected


def test_escape_data_string_matches_dotnet() -> None:
    assert parse_util.escape_data_string("Some Movie & Title: Words") == "Some%20Movie%20%26%20Title%3A%20Words"
