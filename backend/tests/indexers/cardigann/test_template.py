"""Cardigann templates and filters.

ApplyGoTemplateText cases ported from Prowlarr src/NzbDrone.Core.Test/IndexerTests/CardigannTests/
ApplyGoTemplateTextFixture.cs; the filter cases are new, one per filter in CardigannBase.ApplyFilters.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from mastarr.indexers.cardigann import selectors
from mastarr.indexers.cardigann.template import apply_filters, apply_go_template_text


@pytest.fixture
def variables() -> dict[str, object]:
    return {
        ".Config.sitelink": "https://somesite.com/",
        ".True": "True",
        ".False": None,
        ".Today.Year": str(datetime.today().year),
        ".Categories": ["tv", "movies"],
    }


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{{ range .Categories}}&categories[]={{.}}{{end}}", "&categories[]=tv&categories[]=movies"),
        ("{{ range $i, $e := .Categories}}&categories[{{$i}}]={{.}}{{end}}", "&categories[0]=tv&categories[1]=movies"),
        (
            "{{ range $index, $element := .Categories}}&categories[{{$index}}]={{.}}+postIndex[{{$index}}]{{end}}",
            "&categories[0]=tv+postIndex[0]&categories[1]=movies+postIndex[1]",
        ),
    ],
)
def test_should_handle_range_statements(variables: dict[str, object], template: str, expected: str) -> None:
    assert apply_go_template_text(template, variables) == expected


def test_should_handle_re_replace_statements(variables: dict[str, object]) -> None:
    variables[".Query.Keywords"] = "abc def"
    assert apply_go_template_text('{{ re_replace .Query.Keywords "[^a-zA-Z0-9]+" "%" }}', variables) == "abc%def"


def test_should_handle_join_statements(variables: dict[str, object]) -> None:
    assert apply_go_template_text('{{ join .Categories ", " }}', variables) == "tv, movies"


def test_should_handle_variables_statements(variables: dict[str, object]) -> None:
    assert apply_go_template_text("{{ .Today.Year }}", variables) == str(datetime.now().year)


@pytest.mark.parametrize(("template", "expected"), [("{{if .False }}0{{else}}1{{end}}", "1"), ("{{if .True }}0{{else}}1{{end}}", "0")])
def test_should_handle_if_statements(variables: dict[str, object], template: str, expected: str) -> None:
    assert apply_go_template_text(template, variables) == expected


def test_logic_functions(variables: dict[str, object]) -> None:
    variables.update({".A": "x", ".B": None, ".C": "y"})
    assert apply_go_template_text("{{ if and .A .C }}both{{ else }}no{{ end }}", variables) == "both"
    assert apply_go_template_text("{{ if and .A .B }}both{{ else }}no{{ end }}", variables) == "no"
    assert apply_go_template_text("{{ or .B .C }}", variables) == "y"
    assert apply_go_template_text('{{ if and (eq .B .False) (eq .A "x") }}ok{{ else }}no{{ end }}', variables) == "ok"
    assert apply_go_template_text('{{ if ne .A "x" }}ne{{ else }}eq{{ end }}', variables) == "eq"


def f(name: str, args: object = None) -> dict[str, object]:
    return {"name": name, "args": args}


@pytest.mark.parametrize(
    ("data", "filters", "expected"),
    [
        ("https://site/details.php?id=42&hit=1", [f("querystring", "id")], "42"),
        ("Size: 1.5 GB", [f("regexp", r"([\d\.]+ GB)")], "1.5 GB"),
        ("no match", [f("regexp", r"(\d+)")], ""),
        ("Movie.Name.2020", [f("re_replace", [r"\.", " "])], "Movie Name 2020"),
        ("a/b/c", [f("split", ["/", "1"])], "b"),
        ("a/b/c", [f("split", ["/", "-1"])], "c"),
        ("x-y", [f("replace", ["-", " "])], "x y"),
        ("  padded  ", [f("trim")], "padded"),
        ("**starred**", [f("trim", "*")], "starred"),
        ("mid", [f("prepend", "pre-"), f("append", "-post")], "pre-mid-post"),
        ("MiXeD", [f("tolower")], "mixed"),
        ("MiXeD", [f("toupper")], "MIXED"),
        ("a+b%20c", [f("urldecode")], "a b c"),
        ("a b&c", [f("urlencode")], "a+b%26c"),
        ("&lt;b&gt; &amp; caf&#233;", [f("htmldecode")], "<b> & café"),
        ("<b> 'café'", [f("htmlencode")], "&lt;b&gt; &#39;caf&#233;&#39;"),
        ("Bad/Name\0", [f("validfilename")], "Bad_Name_"),
        ("Šđčćž café", [f("diacritics", "replace")], "Sđccz cafe"),
        ('{"genres": ["Drama", "Crime"]}', [f("jsonjoinarray", ["$.genres", ", "])], "Drama, Crime"),
        ("aGVsbG8gd29ybGQ", [f("base64decode")], "hello world"),
        ("hello world", [f("base64encode")], "aGVsbG8gd29ybGQ"),
        ("Action, Comedy, Thing", [f("validate", "comedy, action, drama")], "comedy, action"),
        ("2022-08-08 02:07:39", [f("dateparse", "2006-01-02 15:04:05")], "Mon, 08 Aug 2022 02:07:39 +0"),
        ("garbage", [f("dateparse", "2006-01-02")], "garbage"),
        ("unchanged", [f("strdump"), f("hexdump"), f("nosuchfilter")], "unchanged"),
    ],
)
def test_filters(data: str, filters: list[dict[str, object]], expected: str) -> None:
    assert apply_filters(data, filters, {}) == expected


def test_time_filters() -> None:
    ago = apply_filters("2 hours ago", [f("timeago")], {})
    assert ago is not None and ago.endswith("+0")
    fuzzy = apply_filters("Apr 1st, 2008 14:16:32", [f("fuzzytime")], {})
    assert fuzzy == "Tue, 01 Apr 2008 14:16:32 +0"


def test_filters_that_cannot_apply_raise() -> None:
    with pytest.raises(IndexError):
        apply_filters("no query string", [f("querystring", "id")], {})
    with pytest.raises(ValueError):
        apply_filters(None, [f("re_replace", ["a", "b"])], {})


def test_newtonsoft_reads_iso_strings_as_dates() -> None:
    """JToken.Parse turns ISO 8601 strings into dates; definitions for UNIT3D APIs parse the result."""
    token = json.loads('{"created_at": "2021-10-18T00:34:50.000000Z", "plain": "2021-10-18 00:34:50", "local": "2021-10-18T02:34:50+02:00"}')
    assert selectors.jvalue_string(token["created_at"], UTC) == "10/18/2021 00:34:50"
    assert selectors.jvalue_string(token["plain"], UTC) == "2021-10-18 00:34:50"
    assert selectors.jvalue_string(token["local"], UTC) == "10/18/2021 00:34:50"
    assert selectors.jvalue_string(True, UTC) == "True"
    assert selectors.jvalue_string(0.5, UTC) == "0.5" and selectors.jvalue_string(2.0, UTC) == "2"


def test_json_rows_selector_filters() -> None:
    data = {"data": [{"id": 1, "p": {"down": 1}}, {"id": 2, "p": {"down": 0.5}}, {"id": 3, "p": {"down": 0}}, {"id": 4, "name": "x"}]}
    rows = selectors.json_parse_rows_selector(data, "data:not(p.down:contains(1)):not(p.down:contains(.))", UTC)
    assert [r["id"] for r in rows or []] == [3, 4]
    assert [r["id"] for r in selectors.json_parse_rows_selector(data, "data:has(name)", UTC) or []] == [4]
    assert selectors.json_parse_rows_selector(data, "missing", UTC) is None
    assert selectors.select_token(data, "$.data[0].p.down") == 1
    assert selectors.select_token(data, "data[9]") is selectors.MISSING
    assert selectors.select_token({"a": None}, "a") is None


def test_css_selectors_in_anglesharp_dialect() -> None:
    doc = selectors.parse_html("<table id=t><tr><td>a<td><a href='/x?id=1'>Only Upload</a><td>12 MB</table>")
    row = selectors.query_selector_all(doc, "table#t > tbody > tr")[0]  # html5 tree: implied tbody
    assert selectors.query_selector(row, "td:contains(Only Upload) a").get("href") == "/x?id=1"
    assert selectors.query_selector(row, r"td:contains(\00a0MB)") is not None
    assert selectors.query_selector(row, ":root body table").get("id") == "t"
    assert selectors.query_selector(row, 'td:not(:contains("Upload")):nth-child(1)').get_text() == "a"
    feed = selectors.parse_xml("<rss><channel><item><title>T</title><link>http://a/b</link><pubDate>Sat</pubDate></item></channel></rss>")
    item = selectors.query_selector_all(feed, "rss > channel > item")[0]
    assert (selectors.query_selector(item, "link").get_text(), selectors.query_selector(item, "pubDate").get_text()) == ("http://a/b", "Sat")
