"""Selectors in Cardigann definitions: CSS on HTML and XML documents, and JSON paths with Prowlarr's row filters.

Ported from Prowlarr CardigannBase (QuerySelector with its manual `:root`, JsonParseRowsSelector,
JsonParseFieldSelector), standing in for the libraries Prowlarr uses:
- AngleSharp's HTML5 parser and CSS engine: html5lib builds the same tree (implied <tbody>, closed cells) and soupsieve
  runs the selectors, with AngleSharp's `:contains()` spelled `:-soup-contains()`;
- AngleSharp's XML parser: Python's HTML parser with no void elements, matching tag names case-insensitively;
- Newtonsoft's JToken.SelectToken, Value<string>() and ToString(), including how JToken.Parse turns ISO 8601 strings
  into dates that read back as "MM/dd/yyyy HH:mm:ss" (definitions for UNIT3D APIs rely on that).
"""

from __future__ import annotations

import json
import warnings
from datetime import UTC, datetime, timedelta, tzinfo
from functools import lru_cache
from typing import Any

import regex
import soupsieve
from bs4 import BeautifulSoup, Tag, XMLParsedAsHTMLWarning
from bs4.builder import HTMLParserTreeBuilder

# parse_xml reads XML with the HTML parser on purpose (it stands in for AngleSharp's XML parser, see above).
warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning, module=r"mastarr\.indexers\.cardigann\.selectors")

# -- documents ----------------------------------------------------------------------------------------------------------


def parse_html(text: str) -> BeautifulSoup:
    return BeautifulSoup(text, "html5lib", multi_valued_attributes=None)


def parse_xml(text: str) -> BeautifulSoup:
    builder = HTMLParserTreeBuilder(multi_valued_attributes=None)
    # Any element may hold text (<link>url</link> in RSS) and none is treated as script or style.
    builder.empty_element_tags = set()
    builder.string_containers = {}
    return BeautifulSoup(text, builder=builder)


def text_content(element: Tag) -> str:
    """IElement.TextContent."""
    return element.get_text()


def outer_html(element: Tag, limit: int = 2000) -> str:
    """IElement.ToHtmlPretty() for error messages."""
    text = str(element)
    return text if len(text) <= limit else text[:limit] + "…"


# -- CSS ------------------------------------------------------------------------------------------------------------------


def _contains_argument(selector: str, start: int) -> tuple[str, int]:
    """The argument of a `:contains(` starting at `start`, and the index after its closing parenthesis."""
    depth = 0
    quote = None
    i = start
    while i < len(selector):
        c = selector[i]
        if quote:
            if c == "\\":
                i += 1
            elif c == quote:
                quote = None
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            if depth == 0:
                return selector[start:i], i + 1
            depth -= 1
        i += 1
    raise soupsieve.SelectorSyntaxError(f"Unclosed :contains( in {selector!r}", selector, start)


@lru_cache(maxsize=4096)
def css(selector: str) -> str:
    """AngleSharp's selector dialect in soupsieve's: `:contains(text)` becomes `:-soup-contains("text")`."""
    out = []
    i = 0
    while True:
        j = selector.find(":contains(", i)
        if j < 0:
            out.append(selector[i:])
            return "".join(out)
        argument, end = _contains_argument(selector, j + len(":contains("))
        argument = argument.strip()
        if not (len(argument) >= 2 and argument[0] == argument[-1] and argument[0] in "'\""):
            argument = '"' + argument.replace('"', '\\"') + '"'
        out.append(selector[i:j])
        out.append(":-soup-contains(" + argument + ")")
        i = end


@lru_cache(maxsize=4096)
def _compiled(selector: str) -> soupsieve.SoupSieve:
    return soupsieve.compile(css(selector))


def _root(element: Tag) -> Tag:
    while isinstance(element.parent, Tag) and not isinstance(element.parent, BeautifulSoup):
        element = element.parent
    return element


def query_selector(element: Tag, selector: str) -> Tag | None:
    """CardigannBase.QuerySelector: AngleSharp has no `:root`, so it is the document's root element."""
    if selector.startswith(":root"):
        selector = selector[5:]
        element = _root(element)
    return _compiled(selector).select_one(element)


def query_selector_all(element: Tag, selector: str) -> list[Tag]:
    return _compiled(selector).select(element)


def matches(element: Tag, selector: str) -> bool:
    """IElement.Matches (AngleSharp: false for a selector it can't apply to the element itself)."""
    if selector.startswith(":root"):
        return False
    return isinstance(element, Tag) and not isinstance(element, BeautifulSoup) and _compiled(selector).match(element)


# -- JSON -----------------------------------------------------------------------------------------------------------------

_PATH_PART = regex.compile(r"\.\.(?P<scan>[^.\[]+)|\.?(?P<name>[^.\[]+)|\[\s*(?P<index>-?\d+)\s*\]|\[\s*(?P<quote>['\"])(?P<key>.*?)(?P=quote)\s*\]|\[\s*\*\s*\]")


class _Missing:
    def __repr__(self) -> str:
        return "MISSING"


MISSING: Any = _Missing()  # SelectToken found nothing (a JSON null is None)


def _scan(token: Any, name: str) -> Any:
    if isinstance(token, dict):
        if name in token:
            return token[name]
        children = list(token.values())
    elif isinstance(token, list):
        children = token
    else:
        return MISSING
    for child in children:
        found = _scan(child, name)
        if found is not MISSING:
            return found
    return MISSING


def select_token(token: Any, path: str) -> Any:
    """JToken.SelectToken: `$`, `.name`, `['name']`, `[n]`, `[*]` and `..name`; MISSING when nothing matches."""
    path = path.strip()
    if path.startswith("$"):
        path = path[1:]
    current = token
    pos = 0
    while pos < len(path):
        m = _PATH_PART.match(path, pos)
        if m is None or m.end() == pos:
            raise ValueError(f"Unexpected character while parsing path: {path[pos:]!r}")
        pos = m.end()
        name = m.group("name") if m.group("name") is not None else m.group("key")
        if m.group("scan") is not None:
            current = _scan(current, m.group("scan"))
        elif name is not None:
            current = current.get(name, MISSING) if isinstance(current, dict) else MISSING
        elif m.group("index") is not None:
            index = int(m.group("index"))
            current = current[index] if isinstance(current, list) and -len(current) <= index < len(current) else MISSING
        else:
            current = list(current.values()) if isinstance(current, dict) else current if isinstance(current, list) else MISSING
        if current is MISSING:
            return MISSING
    return current


_ISO_DATE = regex.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{1,7}))?(Z|[+-]\d{2}(?::?\d{2})?)?$")


def newtonsoft_date(value: str, tz: tzinfo) -> str | None:
    """A string JToken.Parse reads as a date (DateTimeUtils.TryParseDateTimeIso), as Value<string>() prints it:
    UTC dates keep their clock, dates with an offset move to the local clock."""
    if not (19 <= len(value) <= 40 and value[0].isdigit() and value[10] == "T"):
        return None
    m = _ISO_DATE.match(value)
    if m is None:
        return None
    try:
        parsed = datetime(*(int(m.group(i)) for i in range(1, 7)))
    except ValueError:
        return None
    zone = m.group(8)
    if zone and zone != "Z":
        sign = -1 if zone[0] == "-" else 1
        digits = zone[1:].replace(":", "")
        offset = sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:] or 0))
        parsed = (parsed - offset).replace(tzinfo=UTC).astimezone(tz).replace(tzinfo=None)
    return parsed.strftime("%m/%d/%Y %H:%M:%S")


def _number(value: float | int) -> str:
    if isinstance(value, int):
        return str(value)
    if value.is_integer() and abs(value) < 1e15:
        return str(int(value))
    return repr(value).upper()  # double.ToString(): "0.5", "1E+20"


def jvalue_string(value: Any, tz: tzinfo) -> str | None:
    """JToken.Value<string>() on a JSON scalar."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int | float):
        return _number(value)
    if isinstance(value, str):
        return newtonsoft_date(value, tz) or value
    raise ValueError(f"Cannot cast {'JObject' if isinstance(value, dict) else 'JArray'} to JToken.")


def jtoken_string(value: Any, tz: tzinfo) -> str:
    """JToken.ToString(): scalars as Value<string>(), objects and arrays as indented JSON."""
    if isinstance(value, dict | list):
        return json.dumps(value, indent=2, ensure_ascii=False)
    return jvalue_string(value, tz) or ""


_JSON_SELECTOR = regex.compile(r"\:(?P<filter>.+?)\((?P<key>.+?)\)(?=:|\Z)")


def json_parse_field_selector(parsed: Any, row_selector: str, tz: tzinfo, log: Any = None) -> str | None:
    """JsonParseFieldSelector: the selector before the first ':' if the token exists and passes the :has/:not/:contains
    filters after it, else None."""
    selector = row_selector.split(":")[0]
    if not selector.strip():
        token = parsed
    else:
        token = select_token(parsed, selector)
        if token is MISSING:
            return None
    for m in _JSON_SELECTOR.finditer(row_selector):
        name, key = m.group("filter"), m.group("key")
        if name in ("has", "not"):
            if _JSON_SELECTOR.search(key):
                found = json_parse_field_selector(token, key, tz, log) is not None
            else:
                found = select_token(token, key) is not MISSING
            if found != (name == "has"):
                return None
        elif name == "contains":
            if key not in jtoken_string(token, tz):
                return None
        elif log is not None:
            log.error("Unsupported selector: %s", row_selector)
    return selector


def json_parse_rows_selector(parsed: Any, row_selector: str, tz: tzinfo, log: Any = None) -> list[Any] | None:
    """JsonParseRowsSelector: the array the selector names, without the rows its filters reject; None on any failure."""
    selector = row_selector.split(":")[0]
    try:
        rows = select_token(parsed, selector)
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError("Rows selector didn't select an array of objects")
        rest = row_selector[len(selector) :]
        return [r for r in rows if json_parse_field_selector(r, rest, tz, log) is not None]
    except Exception as e:  # noqa: BLE001 - Prowlarr treats every failure as "no rows"
        if log is not None:
            log.debug('Failed to parse JSON rows for selector "%s": %s', row_selector, e)
        return None
