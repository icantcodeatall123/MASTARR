""".NET compatibility helpers shared by the movie (Radarr) and TV (Sonarr) parsers.

The parsers are literal ports of C# code; these helpers reproduce the .NET framework behaviour
that code relies on (Regex options/quirks, int.TryParse, string.Remove/Insert bounds checks,
Path.GetExtension, RemoveAccent) so the ported logic can stay line-for-line comparable.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import regex

IGNORE_CASE = regex.IGNORECASE
IGNORE_PATTERN_WHITESPACE = regex.VERBOSE

_BACKREF = regex.compile(r"\\k<(\w+)>")
_DOLLAR = regex.compile(r"\$(?:\{(\w+)\}|(\d+)|(\$))")


@lru_cache(maxsize=4096)
def net_regex(pattern: str, flags: int = 0) -> regex.Pattern[str]:
    """Compile a .NET pattern. Rewrites the few constructs the `regex` package spells differently.

    Compiled once per pattern and shared (a compiled pattern is read-only): the `regex` package's own cache holds 500
    and the parsers alone fill most of it, so custom formats' patterns were compiled again for every library built (a
    queue poll, an announce, a search), a copy each."""
    pattern = _BACKREF.sub(r"(?P=\1)", pattern)
    return regex.compile(pattern, flags)


def net_replacement(replacement: str) -> str:
    """Convert a .NET replacement string ($1, ${name}, $$) to `regex` template syntax."""
    out = []
    last = 0
    for m in _DOLLAR.finditer(replacement):
        out.append(replacement[last : m.start()].replace("\\", "\\\\"))
        if m.group(3):
            out.append("$")
        else:
            out.append(f"\\g<{m.group(1) or m.group(2)}>")
        last = m.end()
    out.append(replacement[last:].replace("\\", "\\\\"))
    return "".join(out)


def group_success(match: regex.Match[str] | None, name: str) -> bool:
    """`match.Groups[name].Success`. Unknown group names are unsuccessful, as in .NET."""
    if match is None:
        return False
    try:
        return match.group(name) is not None
    except IndexError:
        return False


def group_value(match: regex.Match[str] | None, name: str) -> str:
    """`match.Groups[name].Value` ("" when the group didn't participate or doesn't exist)."""
    if match is None:
        return ""
    try:
        value = match.group(name)
    except IndexError:
        return ""
    return value if value is not None else ""


def group_captures(match: regex.Match[str] | None, name: str) -> list[str]:
    """`match.Groups[name].Captures` values."""
    if match is None:
        return []
    try:
        return list(match.captures(name))
    except IndexError:
        return []


def group_index(match: regex.Match[str], name: str) -> int:
    return match.start(name)


def last_match(pattern: regex.Pattern[str], text: str) -> regex.Match[str] | None:
    """`pattern.Matches(text).OfType<Match>().LastOrDefault()`."""
    found = None
    for found in pattern.finditer(text):  # noqa: B007
        pass
    return found


class RegexReplace:
    """Port of Radarr/Sonarr Parser/RegexReplace.cs."""

    def __init__(self, pattern: str, replacement: str | Callable[[regex.Match[str]], str], flags: int = 0) -> None:
        self._regex = net_regex(pattern, flags)
        if callable(replacement):
            self._func: Callable[[regex.Match[str]], str] | None = replacement
            self._template = ""
        else:
            self._func = None
            self._template = net_replacement(replacement)

    def replace(self, text: str) -> str:
        if self._func is not None:
            return self._regex.sub(self._func, text)
        return self._regex.sub(self._template, text)

    def try_replace(self, text: str) -> tuple[bool, str]:
        result = self._regex.search(text) is not None
        return result, self.replace(text)

    def __str__(self) -> str:
        return self._regex.pattern


# -- System.* behaviour ---------------------------------------------------------------------

_INT32 = (-(2**31), 2**31 - 1)
_INT64 = (-(2**63), 2**63 - 1)
_NET_WHITESPACE = " \t\n\v\f\r"


def _try_parse(text: str | None, bounds: tuple[int, int]) -> int | None:
    # NumberStyles.Integer: optional surrounding whitespace, optional sign, ASCII digits only.
    if text is None:
        return None
    s = text.strip(_NET_WHITESPACE)
    if not s:
        return None
    body = s[1:] if s[0] in "+-" else s
    if not body or not all("0" <= c <= "9" for c in body):
        return None
    value = int(s)
    if not bounds[0] <= value <= bounds[1]:
        return None
    return value


def try_parse_int(text: str | None) -> int | None:
    """int.TryParse: returns None when parsing fails."""
    return _try_parse(text, _INT32)


def try_parse_long(text: str | None) -> int | None:
    return _try_parse(text, _INT64)


def parse_int(text: str) -> int:
    """Convert.ToInt32 / int.Parse: raises ValueError like .NET throws FormatException."""
    value = try_parse_int(text)
    if value is None:
        raise ValueError(f"Input string was not in a correct format: {text!r}")
    return value


def is_null_or_whitespace(text: str | None) -> bool:
    return text is None or text.strip() == "" or all(c.isspace() for c in text)


def is_letter_or_digit(c: str) -> bool:
    # char.IsLetterOrDigit: Unicode letters (L*) or decimal digits (Nd)
    return c.isalpha() or unicodedata.category(c) == "Nd"


def net_remove(text: str, index: int, count: int) -> str:
    """string.Remove(index, count) with .NET's bounds checking."""
    if index < 0 or count < 0 or index + count > len(text):
        raise IndexError("Index and count must refer to a location within the string.")
    return text[:index] + text[index + count :]


def net_insert(text: str, index: int, value: str) -> str:
    """string.Insert(index, value) with .NET's bounds checking."""
    if index < 0 or index > len(text):
        raise IndexError("Index was out of range.")
    return text[:index] + value + text[index:]


def remove_accent(text: str) -> str:
    """NzbDrone.Common StringExtensions.RemoveAccent."""
    normalized = unicodedata.normalize("NFD", text)
    stripped = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return unicodedata.normalize("NFC", stripped)


# Diacritical.Net maps a few letters that have no Unicode decomposition.
_DIACRITIC_FALLBACK = str.maketrans({
    "ß": "ss", "æ": "ae", "Æ": "AE", "ø": "o", "Ø": "O", "œ": "oe", "Œ": "OE", "đ": "d", "Đ": "D",
    "ł": "l", "Ł": "L", "ð": "d", "Ð": "D", "þ": "th", "Þ": "TH", "ı": "i", "ħ": "h", "Ħ": "H",
})  # fmt: skip


def remove_diacritics(text: str) -> str:
    """StringExtensions.RemoveDiacritics (Diacritical.Net)."""
    # TODO(ref): Diacritical.Net is an external package with its own mapping table; this covers
    # decomposable characters plus the common non-decomposable Latin letters.
    normalized = unicodedata.normalize("NFD", text)
    stripped = "".join(c for c in normalized if unicodedata.category(c) != "Mn")
    return unicodedata.normalize("NFC", stripped).translate(_DIACRITIC_FALLBACK)


def get_path_extension(path: str) -> str:
    """NzbDrone.Common PathExtensions.GetPathExtension."""
    idx = path.rfind(".")
    if idx == -1 or idx == len(path) - 1:
        return ""
    return path[idx:]


def path_get_extension(path: str) -> str:
    """System.IO.Path.GetExtension on Linux ('/' is the only directory separator)."""
    name = path[path.rfind("/") + 1 :]
    idx = name.rfind(".")
    if idx == -1 or idx == len(name) - 1:
        return ""
    return name[idx:]


def path_get_file_name(path: str) -> str:
    """System.IO.Path.GetFileName (both separators, as on Windows and in FileInfo usage)."""
    return path[max(path.rfind("/"), path.rfind("\\")) + 1 :]


def path_get_file_name_without_extension(path: str) -> str:
    name = path_get_file_name(path)
    idx = name.rfind(".")
    return name if idx == -1 else name[:idx]


def contains_invalid_path_chars(text: str) -> bool:
    # Path.GetInvalidPathChars() on Linux is just '\0'.
    if is_null_or_whitespace(text):
        raise ValueError("text")
    return "\0" in text


_XML_INVALID_CHARS = regex.compile("[^\x09\x0a\x0d -퟿-�]")


def xml_replace_unicode(content: str) -> str:
    """Sonarr Indexers/XmlCleaner.ReplaceUnicode: strip characters that aren't valid in XML.

    .NET strings are UTF-16, so astral-plane characters (surrogate pairs) are removed too; in
    Python they're single code points above U+FFFD and fall outside the allowed ranges anyway.
    """
    return _XML_INVALID_CHARS.sub("", content)


def distinct(items: list[Any], key: Callable[[Any], Any] | None = None) -> list[Any]:
    """Enumerable.Distinct/DistinctBy preserving first occurrence."""
    seen: set[Any] = set()
    out = []
    for item in items:
        k = key(item) if key else item
        if k in seen:
            continue
        seen.add(k)
        out.append(item)
    return out
