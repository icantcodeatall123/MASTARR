"""Cardigann's Go-template subset and field filters.

Ported from Prowlarr src/NzbDrone.Core/Indexers/Definitions/Cardigann/CardigannBase.cs (ApplyGoTemplateText,
ApplyFilters), with ParseUtil.GetArgumentFromQueryString, StringUtil.MakeValidFileName and the .NET encoders the
filters call.
"""

from __future__ import annotations

import base64
import html
import json
import logging
import unicodedata
from collections.abc import Callable
from datetime import UTC, tzinfo
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote_plus

import regex

from mastarr.indexers.cardigann import dates
from mastarr.parser.common import RegexReplace, net_regex

log = logging.getLogger(__name__)

TemplateTextModifier = Callable[[str | None], str | None]

_SUPPORTED_LOGIC_FUNCTIONS = ("and", "or", "eq", "ne")
_LOGIC_FUNCTIONS_USING_STRING_LITERALS = ("eq", "ne")
_LOGIC_FUNCTION_REGEX = regex.compile(r'\b(' + "|".join(map(regex.escape, _SUPPORTED_LOGIC_FUNCTIONS)) + r')(?:\s+(\(?\.[^\)\s]+\)?|"[^"]+")){2,}')
_RE_REPLACE_REGEX = regex.compile(r'\{\{\s*re_replace\s+(\..+?)\s+"(.*?)"\s+"(.*?)"\s*\}\}')
_JOIN_REGEX = regex.compile(r'\{\{\s*join\s+(\..+?)\s+"(.*?)"\s*\}\}')
_IF_ELSE_REGEX = regex.compile(r"\{\{\s*if\s*(.+?)\s*\}\}(.*?)\{\{\s*else\s*\}\}(.*?)\{\{\s*end\s*\}\}")
_RANGE_REGEX = regex.compile(
    r"\{\{\s*range\s*(((?<index>\$.+?),)((\s*(?<element>.+?)\s*(:=)\s*)))?(?<variable>.+?)\s*\}\}(?<prefix>.*?)\{\{\.\}\}(?<postfix>.*?)\{\{end\}\}"
)
_VARIABLES_REGEX = regex.compile(r"\{\{\s*(\..+?)\s*\}\}")


def _to_string(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return "True" if value else "False"
    return str(value)


def apply_go_template_text(template: str | None, variables: dict[str, Any], modifier: TemplateTextModifier | None = None) -> str | None:
    if template is None or not template.strip() or "{{" not in template:
        return template

    # handle re_replace expression, e.g. {{ re_replace .Query.Keywords "[^a-zA-Z0-9]+" "%" }}
    for m in list(_RE_REPLACE_REGEX.finditer(template)):
        variable, pattern, new_value = m.group(1), m.group(2), m.group(3)
        expanded = RegexReplace(pattern, new_value).replace(variables.get(variable) or "")
        if modifier is not None:
            expanded = modifier(expanded) or ""
        template = template.replace(m.group(0), expanded)

    # handle join expression, e.g. {{ join .Categories "," }}
    for m in list(_JOIN_REGEX.finditer(template)):
        variable, delimiter = m.group(1), m.group(2)
        expanded = delimiter.join(variables.get(variable) or [])
        if modifier is not None:
            expanded = modifier(expanded) or ""
        template = template.replace(m.group(0), expanded)

    # logic functions; re-matched after each replacement so nested functions work
    logic = _LOGIC_FUNCTION_REGEX.search(template)
    while logic:
        start, length = logic.start(), logic.end() - logic.start()
        name = logic.group(1)
        parameters = [c.strip("()") for c in logic.captures(2)]
        result = ""
        if name not in _LOGIC_FUNCTIONS_USING_STRING_LITERALS:
            parameters = [p for p in parameters if not p.startswith('"')]
        if name in ("and", "or"):
            # and: first null or empty, else last; or: first not null or empty, else last
            is_and = name == "and"
            for parameter in parameters:
                result = parameter
                value = variables.get(parameter)
                empty = not isinstance(value, str) or not value.strip()
                if empty == is_and:
                    break
        else:
            want_equal = name == "eq"
            if len(parameters) > 2:
                length = logic.starts(2)[2] - start
            values = [p.strip('"') if p.startswith('"') else _str_or_none(variables.get(p)) for p in parameters[:2]]
            is_equal = len(set(values)) == 1
            result = ".True" if is_equal == want_equal else ".False"
        template = template[:start] + result + template[start + length :]
        logic = _LOGIC_FUNCTION_REGEX.search(template)

    # handle if ... else ... expression
    for m in list(_IF_ELSE_REGEX.finditer(template)):
        condition, on_true, on_false = m.group(1), m.group(2), m.group(3)
        if not condition.startswith("."):
            raise NotImplementedError(f"CardigannIndexer: Condition operation '{condition}' not implemented")
        value = variables.get(condition)
        if value is None:
            state = False
        elif isinstance(value, str):
            state = bool(value.strip())
        elif isinstance(value, (list, tuple, set, dict)):
            state = len(value) > 0
        else:
            raise TypeError(f"Unexpceted type for variable {condition}: {type(value).__name__}")
        template = template.replace(m.group(0), on_true if state else on_false)

    # handle range expression
    for m in list(_RANGE_REGEX.finditer(template)):
        index = m.group("index") or ""
        prefix, postfix = m.group("prefix"), m.group("postfix")
        index_replace = "{{" + index + "}}"
        expanded = ""
        for i, value in enumerate(variables.get(m.group("variable")) or []):
            new_value = modifier(value) if modifier is not None else value
            if index.strip():
                expanded += prefix.replace(index_replace, str(i)) + (new_value or "") + postfix.replace(index_replace, str(i))
            else:
                expanded += prefix + (new_value or "") + postfix
        template = template.replace(m.group(0), expanded)

    # handle simple variables
    for m in list(_VARIABLES_REGEX.finditer(template)):
        value = _to_string(variables.get(m.group(1)))
        if modifier is not None:
            value = modifier(value)
        template = template.replace(m.group(0), value or "")

    return template


def _str_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


_VALIDATE_DELIMITERS = regex.compile(r"[,\s/)(.;\[\]\"|:]")


def get_argument_from_query_string(url: str | None, argument: str | None) -> str | None:
    """ParseUtil.GetArgumentFromQueryString (a URL without "?" fails, as there)."""
    if url is None or argument is None:
        return None
    query = url.split("?", 1)[1].split("#", 1)[0]
    values = parse_qs(query, keep_blank_values=True).get(argument)
    return values[0] if values else None


def http_utility_url_encode(value: str, encoding: str = "utf-8") -> str:
    """HttpUtility.UrlEncode: '+' for spaces, lowercase hex, `-_.!*()` kept."""
    encoded = quote_plus(value, safe="-_.!*()", encoding=encoding, errors="replace")
    return regex.sub(r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), encoded)


_HTML_ENTITIES = {"<": "&lt;", ">": "&gt;", '"': "&quot;", "&": "&amp;", "'": "&#39;"}


def html_encode(value: str) -> str:
    """WebUtility.HtmlEncode: the markup characters, plus Latin-1 and astral characters as numeric entities."""
    out = []
    for c in value:
        if c in _HTML_ENTITIES:
            out.append(_HTML_ENTITIES[c])
        elif 160 <= ord(c) < 256 or ord(c) > 0xFFFF:
            out.append(f"&#{ord(c)};")
        else:
            out.append(c)
    return "".join(out)


def make_valid_file_name(text: str) -> str:
    """StringUtil.MakeValidFileName(text, '_', false) with Linux's invalid file name characters (Prowlarr runs there)."""
    return text.replace("\0", "_").replace("/", "_") or "_"


def _base64_url_decode(value: str) -> bytes:
    """WebEncoders.Base64UrlDecode (standard alphabet input works too)."""
    value = value.replace("-", "+").replace("_", "/")
    return base64.b64decode(value + "=" * (-len(value) % 4))


def apply_filters(
    data: str | None,
    filters: list[dict[str, Any]] | None,
    variables: dict[str, Any] | None = None,
    *,
    encoding: str = "utf-8",
    tz: tzinfo = UTC,
    definition_id: str = "",
) -> str | None:
    """CardigannBase.ApplyFilters. A filter that can't run on the value raises, which fails the field."""
    if not filters:
        return data
    variables = variables or {}
    for f in filters:
        name, args = f["name"], f.get("args")
        if name == "querystring":
            data = get_argument_from_query_string(data, args)
        elif name in ("timeparse", "dateparse"):
            try:
                data = dates.format_rfc1123z(dates.parse_datetime_golang(data, args, tz))  # type: ignore[arg-type]
            except dates.InvalidDateException as e:
                log.debug("%s: %s", definition_id, e)
        elif name == "regexp":
            match = net_regex(args).search(data)  # type: ignore[arg-type]
            data = (match.group(1) or "") if match is not None and match.re.groups >= 1 else ""
        elif name == "re_replace":
            replacement = apply_go_template_text(args[1], variables) or ""
            if data is None:
                raise ValueError("Value cannot be null. (Parameter 'input')")
            data = RegexReplace(args[0], replacement).replace(data)
        elif name == "split":
            parts = data.split(args[0][0])  # type: ignore[union-attr]
            position = int(args[1])
            data = parts[position + len(parts) if position < 0 else position]
        elif name == "replace":
            if not args[0]:
                raise ValueError("String cannot be of zero length. (Parameter 'oldValue')")
            data = data.replace(args[0], apply_go_template_text(args[1], variables) or "")  # type: ignore[union-attr]
        elif name == "trim":
            data = data.strip(args[0]) if args else data.strip()  # type: ignore[union-attr]
        elif name == "prepend":
            data = (apply_go_template_text(args, variables) or "") + (data or "")
        elif name == "append":
            data = (data or "") + (apply_go_template_text(args, variables) or "")
        elif name == "tolower":
            data = data.lower()  # type: ignore[union-attr]
        elif name == "toupper":
            data = data.upper()  # type: ignore[union-attr]
        elif name == "base64decode":
            data = _base64_url_decode(data).decode("utf-8", errors="replace")  # type: ignore[arg-type]
        elif name == "base64encode":
            data = base64.urlsafe_b64encode(data.encode("utf-8")).decode("ascii").rstrip("=")  # type: ignore[union-attr]
        elif name == "urldecode":
            data = unquote_plus(data, encoding=encoding, errors="replace")  # type: ignore[arg-type]
        elif name == "urlencode":
            data = http_utility_url_encode(data, encoding)  # type: ignore[arg-type]
        elif name == "htmldecode":
            data = html.unescape(data)  # type: ignore[arg-type]
        elif name == "htmlencode":
            data = html_encode(data)  # type: ignore[arg-type]
        elif name in ("timeago", "reltime"):
            data = dates.format_rfc1123z(dates.from_time_ago(data, tz))  # type: ignore[arg-type]
        elif name == "fuzzytime":
            data = dates.format_rfc1123z(dates.from_unknown(data, tz))  # type: ignore[arg-type]
        elif name == "validfilename":
            data = make_valid_file_name(data)  # type: ignore[arg-type]
        elif name == "diacritics":
            if args != "replace":
                raise ValueError("unsupported diacritics filter argument")
            # Should replace diacritics characters with their base character
            decomposed = unicodedata.normalize("NFD", data)  # type: ignore[arg-type]
            data = unicodedata.normalize("NFC", "".join(c for c in decomposed if unicodedata.category(c) != "Mn"))
        elif name == "jsonjoinarray":
            from mastarr.indexers.cardigann.selectors import jtoken_string, select_token

            parsed = json.loads(data)  # type: ignore[arg-type]
            if not isinstance(parsed, dict):
                raise ValueError("Error reading JObject from JsonReader.")
            result = select_token(parsed, args[0])
            items = result.values() if isinstance(result, dict) else result if isinstance(result, list) else None
            if items is None:
                raise ValueError(f"jsonjoinarray: {args[0]} is not an array")
            data = args[1].join(jtoken_string(j, tz) for j in items)
        elif name == "hexdump":
            # this is mainly for debugging invisible special char related issues
            log.debug("CardigannIndexer (%s): strdump: %s", definition_id, "".join(f"{c}({ord(c):02X})" for c in data or ""))
        elif name == "strdump":
            debug = (data or "").replace("\r", "\\r").replace("\n", "\\n").replace("\xa0", "\\xA0")
            log.debug("CardigannIndexer (%s): strdump%s %s", definition_id, f"({args}):" if args is not None else ":", debug)
        elif name == "validate":
            # Intersect keeps the order and distinctness of the allowed list.
            valid = [a.strip() for a in _VALIDATE_DELIMITERS.split(args.lower()) if a.strip()]
            given = {a.strip() for a in _VALIDATE_DELIMITERS.split((data or "").lower()) if a.strip()}
            data = ", ".join(dict.fromkeys(v for v in valid if v in given))
        else:
            log.error("CardigannIndexer (%s): Unsupported field filter: %s", definition_id, name)
    return data
