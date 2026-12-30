"""Number, size, IMDb id and URL-encoding helpers shared by the indexers.

Ported from Prowlarr src/NzbDrone.Core/Parser/ParseUtil.cs, Radarr src/NzbDrone.Core/Indexers/RssParser.ParseSize
and the .NET encoders the C# relies on (WebUtility.UrlEncode, Uri.EscapeDataString).
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation

import regex

from mastarr.parser.common import is_null_or_whitespace

_IMDB_ID_REGEX = regex.compile(r"^(?:tt)?(\d{1,8})$")
_MULTI_SPACES = regex.compile(r"\s+")


def normalize_multi_spaces(s: str) -> str:
    return _MULTI_SPACES.sub(" ", s.strip())


def _normalize_number(s: str | None, is_int: bool = False) -> str | None:
    if s is None:
        return None
    val = "".join(c for c in s if c.isdigit() or c in ".,")
    val = val.strip().replace("-", "0")
    if is_int:
        if "," in val and "." in val:
            return val
        return "0" if not val else val.replace(".", ",")
    val = "0" if not val else val.replace(",", ".")
    if val.count(".") > 1:
        last = val.rindex(".")
        val = val[:last].replace(".", "") + val[last:]
    return val


def _parse_number_any(s: str) -> Decimal:
    # NumberStyles.Any with InvariantCulture: ',' is a group separator (accepted anywhere), '.' the decimal point.
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation as e:
        raise ValueError(f"Input string was not in a correct format: {s!r}") from e


def coerce_double(s: str | None) -> float:
    if s is None:
        raise ValueError("Value cannot be null")
    return float(_parse_number_any(_normalize_number(s)))  # type: ignore[arg-type]


def coerce_int(s: str | None) -> int:
    if s is None:
        raise ValueError("Value cannot be null")
    value = _parse_number_any(_normalize_number(s, True))  # type: ignore[arg-type]
    if value != value.to_integral_value():
        raise ValueError(f"Value was either too large or too small for an Int32: {s!r}")
    return int(value)


coerce_long = coerce_int


def get_long_from_string(s: str | None) -> int | None:
    if is_null_or_whitespace(s):
        return None
    extracted = ""
    for c in s:  # type: ignore[union-attr]
        if c < "0" or c > "9":
            if extracted:
                break
            continue
        extracted += c
    return coerce_long(extracted)


def get_imdb_id(value: str | None) -> int | None:
    if value is None:
        return None
    match = _IMDB_ID_REGEX.match(value)
    if not match:
        return None
    return int(match.group(1))


def get_full_imdb_id(value: str | None) -> str | None:
    imdb_id = get_imdb_id(value)
    if not imdb_id:
        return None
    return f"tt{imdb_id:07d}"


def get_bytes(s: str) -> int:
    """ParseUtil.GetBytes: "1.5 GB" -> bytes, binary multiples."""
    unit = "".join(c for c in s if c.isalpha())
    return _get_bytes(unit, coerce_double(s))


def _get_bytes(unit: str, value: float) -> int:
    unit = unit.replace("i", "").lower()
    if "kb" in unit:
        return int(value * 1024.0)
    if "mb" in unit:
        return int(value * 1024.0 * 1024.0)
    if "gb" in unit:
        return int(value * 1024.0 * 1024.0 * 1024.0)
    if "tb" in unit:
        return int(value * 1024.0 * 1024.0 * 1024.0 * 1024.0)
    return int(value)


_PARSE_SIZE_REGEX = regex.compile(r"(?<value>(?<!\.\d*)(?:\d+,)*\d+(?:\.\d{1,3})?)\W?(?<unit>[KMG]i?B)(?![\w/])", regex.IGNORECASE)


def parse_size(size_string: str | None, default_to_binary_prefix: bool) -> int:
    """Radarr RssParser.ParseSize."""
    if is_null_or_whitespace(size_string):
        return 0
    if all(c.isdigit() for c in size_string):  # type: ignore[union-attr]
        return int(size_string)  # type: ignore[arg-type]
    match = _PARSE_SIZE_REGEX.search(size_string)  # type: ignore[arg-type]
    if not match:
        return 0
    value = float(Decimal(match.group("value").replace(",", "")))
    unit = match.group("unit").lower()
    powers = {"kb": 1, "mb": 2, "gb": 3, "kib": 1, "mib": 2, "gib": 3}
    if unit not in powers:
        return int(value)
    binary = default_to_binary_prefix or unit.endswith("ib")
    return _round_half_even(value * math.pow(1024 if binary else 1000, powers[unit]))


def _round_half_even(value: float) -> int:
    # Convert.ToInt64(double) rounds to nearest, ties to even (Python's round does the same).
    return round(value)


# -- .NET URL encoders -------------------------------------------------------------------------------

_URL_ENCODE_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.!*()")
_ESCAPE_DATA_SAFE = frozenset(b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.~")


def web_url_encode(value: str | None, encoding: str = "utf-8") -> str | None:
    """System.Net.WebUtility.UrlEncode: space -> '+', unreserved set includes !*(), uppercase hex. Prowlarr's
    StringExtensions.UrlEncode(encoding) is the same on the string's bytes in another charset."""
    if value is None:
        return None
    out = []
    for b in value.encode(encoding, errors="replace"):
        if b in _URL_ENCODE_SAFE:
            out.append(chr(b))
        elif b == 0x20:
            out.append("+")
        else:
            out.append(f"%{b:02X}")
    return "".join(out)


def escape_data_string(value: str) -> str:
    """System.Uri.EscapeDataString (RFC 3986 unreserved characters are kept)."""
    return "".join(chr(b) if b in _ESCAPE_DATA_SAFE else f"%{b:02X}" for b in value.encode("utf-8"))
