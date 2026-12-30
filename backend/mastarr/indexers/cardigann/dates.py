"""Dates in Cardigann definitions.

Ported from Prowlarr src/NzbDrone.Core/Parser/DateTimeUtil.cs (FromTimeAgo, FromUnknown, ParseDateTimeGoLang and the
Rfc1123Z pattern the date filters write), DateTimeRoutines.cs (the fuzzy parser behind FromFuzzyTime), and the part of
.NET's DateTime.ParseExact that Go layouts are translated into.

.NET's local and unspecified DateTimes are aware datetimes in the indexer's timezone (`tz`) here: Prowlarr reads tracker
times on the server's clock, and Mastarr's clock for that is Settings > General > Timezone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

import regex

from mastarr.indexers.parse_util import coerce_double


class InvalidDateException(ValueError):
    pass


RFC1123Z_PATTERN = "ddd, dd MMM yyyy HH':'mm':'ss z"

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")


def format_rfc1123z(value: datetime) -> str:
    """value.ToString(Rfc1123ZPattern, CultureInfo.InvariantCulture); `z` is the offset in whole hours, e.g. "+2"."""
    offset = value.utcoffset() or timedelta(0)
    hours = abs(int(offset.total_seconds() / 3600))
    sign = "-" if offset < timedelta(0) else "+"
    return f"{_DAYS[value.weekday()][:3]}, {value.day:02d} {_MONTHS[value.month - 1][:3]} {value.year:04d} {value:%H:%M:%S} {sign}{hours}"


# -- DateTime.ParseExact ----------------------------------------------------------------------------------------------

_SPECIFIERS = "dfFhHKmMstyz"


def _tokens(fmt: str) -> list[tuple[str, int | str]]:
    """A .NET custom format as (specifier, repeat) and ("lit", text) tokens."""
    out: list[tuple[str, int | str]] = []
    i = 0
    while i < len(fmt):
        c = fmt[i]
        if c in "'\"":
            end = fmt.find(c, i + 1)
            if end < 0:
                raise InvalidDateException(f"Cannot find a matching quote character for the character '{c}'.")
            out.append(("lit", fmt[i + 1 : end]))
            i = end + 1
        elif c == "\\":
            out.append(("lit", fmt[i + 1 : i + 2]))
            i += 2
        elif c == "%" and i + 1 < len(fmt) and fmt[i + 1] in _SPECIFIERS:
            i += 1  # "%d": a single specifier on its own
        elif c in _SPECIFIERS:
            j = i
            while j < len(fmt) and fmt[j] == c:
                j += 1
            out.append((c, j - i))
            i = j
        else:
            # ':' and '/' are the invariant culture's time and date separators
            out.append(("lit", c))
            i += 1
    return out


def _names(names: tuple[str, ...], abbreviated: bool) -> str:
    return "(" + "|".join(n[:3] if abbreviated else n for n in names) + ")"


def _token_pattern(kind: str, count: int) -> str:
    digits = {1: r"(\d{1,2})", 2: r"(\d{2})"}
    if kind == "d":
        return digits[count] if count <= 2 else _names(_DAYS, count == 3)
    if kind == "M":
        return digits[count] if count <= 2 else _names(_MONTHS, count == 3)
    if kind == "y":
        return {1: r"(\d{1,2})", 2: r"(\d{2})", 3: r"(\d{3,4})"}.get(count, rf"(\d{{{count}}})")
    if kind in "hHms":
        return digits[min(count, 2)]
    if kind == "f":
        return rf"(\d{{{count}}})"
    if kind == "F":
        return rf"(\d{{0,{count}}})"
    if kind == "t":
        return r"([AP])" if count == 1 else r"(AM|PM)"
    if kind == "z":
        return {1: r"([+-]\d{1,2})", 2: r"([+-]\d{2})"}.get(count, r"([+-]\d{2}:?\d{2})")
    if kind == "K":
        return r"(Z|[+-]\d{2}:\d{2}|)"
    raise InvalidDateException(f"Unsupported format specifier {kind}")


def _offset(text: str) -> timedelta:
    if text in ("", "Z"):
        return timedelta(0)
    sign = -1 if text[0] == "-" else 1
    body = text[1:].replace(":", "")
    hours, minutes = (int(body[:-2]), int(body[-2:])) if len(body) > 2 else (int(body), 0)
    return sign * timedelta(hours=hours, minutes=minutes)


def parse_exact(text: str, fmt: str, tz: tzinfo, now: datetime | None = None) -> datetime:
    """DateTime.ParseExact(text, fmt, CultureInfo.InvariantCulture) with DateTimeStyles.None."""
    tokens = _tokens(fmt)
    pattern = []
    kinds = []
    for kind, value in tokens:
        if kind == "lit":
            pattern.append(regex.escape(str(value)))
        else:
            pattern.append(_token_pattern(kind, int(value)))
            kinds.append((kind, int(value)))
    m = regex.fullmatch("".join(pattern), text, regex.IGNORECASE)
    if m is None:
        raise InvalidDateException(f"String '{text}' was not recognized as a valid DateTime.")

    year = month = day = dow = None
    hour = minute = second = 0
    micro = 0
    ampm = None
    offset = None
    for (kind, count), value in zip(kinds, m.groups(), strict=True):
        if kind == "d":
            if count <= 2:
                day = int(value)
            else:
                dow = [n.lower()[: 3 if count == 3 else None] for n in _DAYS].index(value.lower())
        elif kind == "M":
            month = int(value) if count <= 2 else [n.lower()[: 3 if count == 3 else None] for n in _MONTHS].index(value.lower()) + 1
        elif kind == "y":
            year = int(value)
            if count <= 2:
                year += 2000 if year <= 49 else 1900  # Calendar.ToFourDigitYear with TwoDigitYearMax 2049
        elif kind in "hH":
            hour = int(value)
        elif kind == "m":
            minute = int(value)
        elif kind == "s":
            second = int(value)
        elif kind in "fF":
            micro = int((value + "000000")[:6]) if value else 0
        elif kind == "t":
            ampm = value[0].upper()
        elif kind in "zK":
            offset = _offset(value)
    if ampm == "P" and hour < 12:
        hour += 12
    elif ampm == "A" and hour == 12:
        hour = 0

    # DateTimeParse.CheckDefaultDateTime: missing parts come from today or default to the first month/day
    current = (now or datetime.now(tz)).astimezone(tz)
    if month is None and day is None:
        if year is None:
            year, month, day = current.year, current.month, current.day
        else:
            month = day = 1
    else:
        year = current.year if year is None else year
        month = month or 1
        day = day or 1
    try:
        parsed = datetime(year, month, day, hour, minute, second, micro)
    except ValueError as e:
        raise InvalidDateException(f"String '{text}' was not recognized as a valid DateTime: {e}") from e
    if dow is not None and parsed.weekday() != dow:
        raise InvalidDateException(f"String '{text}' was not recognized as a valid DateTime because the day of week was incorrect.")
    if offset is not None:
        return (parsed - offset).replace(tzinfo=UTC).astimezone(tz)
    return parsed.replace(tzinfo=tz)


def try_parse_exact(text: str, fmt: str, tz: tzinfo, now: datetime | None = None) -> datetime | None:
    try:
        return parse_exact(text, fmt, tz, now)
    except InvalidDateException:
        return None


# -- DateTimeUtil -------------------------------------------------------------------------------------------------------

_TIME_AGO = regex.compile(r"(?i)\bago")
_TODAY = regex.compile(r"(?i)\btoday(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)")
_TOMORROW = regex.compile(r"(?i)\btomorrow(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)")
_YESTERDAY = regex.compile(r"(?i)\byesterday(?:[\s,]+(?:at){0,1}\s*|[\s,]*|$)")
_DAYS_OF_WEEK = regex.compile(r"(?i)\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\s+at\s+")
_MISSING_YEAR = regex.compile(r"^(\d{1,2}-\d{1,2})(\s|$)")
_MISSING_YEAR2 = regex.compile(r"^(\d{1,2}\s+\w{3})\s+(\d{1,2}\:\d{1,2}.*)$")  # 1 Jan 10:30
_TIME_AGO_PARTS = regex.compile(r"\s*?([\d\.]+)\s*?([^\d\s\.]+)\s*?")


def unix_timestamp_to_datetime(unix_time: int, tz: tzinfo) -> datetime:
    return (datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=unix_time)).astimezone(tz)


def from_time_ago(text: str, tz: tzinfo) -> datetime:
    """FromTimeAgo, e.g. "2 hours 1 day"."""
    text = text.lower()
    if "now" in text:
        return datetime.now(tz)
    text = text.replace(",", "").replace("ago", "").replace("and", "")
    time_ago = timedelta(0)
    for m in _TIME_AGO_PARTS.finditer(text):
        val = coerce_double(m.group(1))
        unit = m.group(2)
        if "sec" in unit or unit == "s":
            time_ago += timedelta(seconds=val)
        elif "min" in unit or unit == "m":
            time_ago += timedelta(minutes=val)
        elif "hour" in unit or "hr" in unit or unit == "h":
            time_ago += timedelta(hours=val)
        elif "day" in unit or unit == "d":
            time_ago += timedelta(days=val)
        elif "week" in unit or "wk" in unit or unit == "w":
            time_ago += timedelta(days=val * 7)
        elif "month" in unit or unit == "mo":
            time_ago += timedelta(days=val * 30)
        elif "year" in unit or unit == "y":
            time_ago += timedelta(days=val * 365)
        else:
            raise InvalidDateException("TimeAgo parsing failed, unknown unit: " + unit)
    return datetime.now(tz) - time_ago


def from_fuzzy_time(text: str, tz: tzinfo, fmt: str | None = None) -> datetime:
    """FromFuzzyTime: DateTimeRoutines with US dates unless the format is "UK"."""
    parsed = try_parse_date_or_time(text, UK_DATE if fmt == "UK" else US_DATE, datetime.now(tz))
    if parsed is None:
        raise InvalidDateException(f"FromFuzzyTime parsing failed for string {text}")
    return parsed.date_time.replace(tzinfo=tz)


_CLOCK = regex.compile(r"^\s*(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?\s*(am|pm|a\.m\.|p\.m\.)?\s*$", regex.IGNORECASE)


def _time_of_day(text: str) -> timedelta:
    """ParseTimeSpan: DateTime.Parse(time).TimeOfDay."""
    if not text.strip():
        return timedelta(0)
    m = _CLOCK.match(text)
    if m is not None:
        hour, minute, second = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
        meridiem = (m.group(4) or "").lower()[:1]
        if meridiem == "p" and hour < 12:
            hour += 12
        elif meridiem == "a" and hour == 12:
            hour = 0
        return timedelta(hours=hour, minutes=minute, seconds=second)
    # TODO(ref): .NET's DateTime.Parse accepts more shapes; the fuzzy parser covers the rest.
    parsed = try_parse_date_or_time(text, US_DATE, datetime.now(UTC))
    if parsed is None:
        raise InvalidDateException(f"String '{text}' was not recognized as a valid DateTime.")
    t = parsed.date_time.time()
    return timedelta(hours=t.hour, minutes=t.minute, seconds=t.second)


def from_unknown(text: str, tz: tzinfo, fmt: str | None = None) -> datetime:
    """FromUnknown: Prowlarr's own pattern, a unix timestamp, "now", "... ago", today/yesterday/tomorrow, a weekday,
    then the fuzzy parser."""
    try:
        text = text.strip()
        parsed = try_parse_exact(text, RFC1123Z_PATTERN, tz)
        if parsed is not None:
            return parsed

        # try parsing the str as an unix timestamp
        if text and text.isascii() and text.isdigit():
            return unix_timestamp_to_datetime(int(text), tz)

        if "now" in text.lower():
            return datetime.now(UTC)

        # ... ago
        if _TIME_AGO.search(text):
            return from_time_ago(text, tz)

        today = datetime.now(UTC).date()
        for pattern, days in ((_TODAY, 0), (_YESTERDAY, -1), (_TOMORROW, 1)):
            m = pattern.search(text)
            if m is not None:
                clock = text.replace(m.group(0), "")
                return (datetime.combine(today, time()) + _time_of_day(clock) + timedelta(days=days)).replace(tzinfo=tz)

        # [day of the week] at ... (eg: Saturday at 14:22)
        m = _DAYS_OF_WEEK.search(text)
        if m is not None:
            clock = text.replace(m.group(0), "")
            dt = datetime.combine(today, time()) + _time_of_day(clock)
            wanted = [d.lower() for d in _DAYS].index(m.group(1).lower())
            while dt.weekday() != wanted:
                dt -= timedelta(days=1)
            return dt.replace(tzinfo=tz)

        # add missing year
        m = _MISSING_YEAR.match(text)
        if m is not None:
            missing = m.group(1)
            text = text.replace(missing, f"{datetime.now(tz).year}-{missing}")

        # add missing year 2
        m = _MISSING_YEAR2.match(text)
        if m is not None:
            text = f"{m.group(1)} {datetime.now(tz).year} {m.group(2)}"

        return from_fuzzy_time(text, tz, fmt)
    except Exception as e:  # noqa: BLE001 - any failure is an invalid date, as in Prowlarr
        raise InvalidDateException(f'DateTime parsing failed for "{text}": {e}') from e


def parse_datetime_golang(value: str, layout: str, tz: tzinfo) -> datetime:
    """ParseDateTimeGoLang: a .NET layout is tried as is, else the Go layout is translated to one."""
    value = value.strip()
    if any(f in layout.lower() for f in ("y", "h", "d")):
        parsed = try_parse_exact(value, layout, tz)
        if parsed is not None:
            return parsed

    fmt = (
        layout
        # year
        .replace("2006", "yyyy")
        .replace("06", "yy")
        # month
        .replace("January", "MMMM")
        .replace("Jan", "MMM")
        .replace("01", "MM")
        # day
        .replace("Monday", "dddd")
        .replace("Mon", "ddd")
        .replace("02", "dd")
        .replace("2", "d")
        # hours/minutes/seconds
        .replace("05", "ss")
        .replace("15", "HH")
        .replace("03", "hh")
        .replace("3", "h")
        .replace("04", "mm")
        .replace("4", "m")
        .replace("5", "s")
        # month again
        .replace("1", "M")
        # fractional seconds
        .replace(".0000", "ffff")
        .replace(".000", "fff")
        .replace(".00", "ff")
        .replace(".0", "f")
        .replace(".9999", "FFFF")
        .replace(".999", "FFF")
        .replace(".99", "FF")
        .replace(".9", "F")
        # AM/PM
        .replace("PM", "tt")
        .replace("pm", "tt")
        # timezones
        .replace("Z07:00", "'Z'zzz")
        .replace("Z07", "'Z'zz")
        .replace("-07:00", "zzz")
        .replace("-07", "zz")
    )
    try:
        return parse_exact(value, fmt, tz)
    except InvalidDateException as e:
        raise InvalidDateException(f'Error while parsing DateTime "{value}", using layout "{layout}" ({fmt}): {e}') from e


# -- DateTimeRoutines (Sergey Stoyan, CliverSoft.com) ---------------------------------------------------------------------

US_DATE = 0
UK_DATE = 1


@dataclass
class ParsedDateTime:
    index_of_date: int
    length_of_date: int
    index_of_time: int
    length_of_time: int
    date_time: datetime  # naive, like an Unspecified DateTime
    utc_offset: timedelta | None = None


def try_parse_date_or_time(text: str, default_format: int, default_date: datetime) -> ParsedDateTime | None:
    parsed_date = try_parse_date(text, default_format, default_date)
    if parsed_date is None:
        parsed_time = try_parse_time(text, default_format, None)
        if parsed_time is None:
            return None
        t = parsed_time.date_time
        date_time = datetime(default_date.year, default_date.month, default_date.day, t.hour, t.minute, t.second)
        return ParsedDateTime(-1, -1, parsed_time.index_of_time, parsed_time.length_of_time, date_time, parsed_time.utc_offset)
    parsed_time = try_parse_time(text, default_format, parsed_date)
    d = parsed_date.date_time
    if parsed_time is None:
        return ParsedDateTime(parsed_date.index_of_date, parsed_date.length_of_date, -1, -1, datetime(d.year, d.month, d.day))
    t = parsed_time.date_time
    date_time = datetime(d.year, d.month, d.day, t.hour, t.minute, t.second)
    return ParsedDateTime(parsed_date.index_of_date, parsed_date.length_of_date, parsed_time.index_of_time, parsed_time.length_of_time, date_time, parsed_time.utc_offset)


def try_parse_time(text: str, default_format: int, parsed_date: ParsedDateTime | None) -> ParsedDateTime | None:
    time_zone_r = r"(?:\s*(?P<time_zone>UTC|GMT|CST|EST))?" if default_format == US_DATE else r"(?:\s*(?P<time_zone>UTC|GMT))?"
    clock = r"(?P<hour>\d{1,2})\s*:\s*(?P<minute>\d{2})\s*(?::\s*(?P<second>\d{2}))?(?:\s*(?P<ampm>AM|am|PM|pm))?" + time_zone_r
    offset_clock = r"(?P<hour>\d{2})\s*:\s*(?P<minute>\d{2})\s*:\s*(?P<second>\d{2})\s+(?P<offset_sign>[\+\-])(?P<offset_hh>\d{2}):?(?P<offset_mm>\d{2})"
    if parsed_date is not None and parsed_date.index_of_date > -1:
        after = text[parsed_date.index_of_date + parsed_date.length_of_date :]
        # look for <date> hh:mm:ss <UTC offset>
        m = regex.search(r"(?<=^\s*,?\s+|^\s*at\s*|^\s*[T\-]\s*)" + offset_clock + r"(?=$|[^\d\w])", after)
        if m is None:
            # look for <date> [h]h:mm[:ss] [PM/AM] [UTC/GMT]
            m = regex.search(r"(?<=^\s*,?\s+|^\s*at\s*|^\s*[T\-]\s*)" + clock + r"(?=$|[^\d\w])", after)
        if m is None:
            # look for [h]h:mm:ss [PM/AM] [UTC/GMT] <date>
            m = regex.search(r"(?<=^|[^\d])" + clock + r"(?=$|[\s,]+)", text[: parsed_date.index_of_date])
        if m is None:
            # look for [h]h:mm:ss [PM/AM] [UTC/GMT] within <date>
            m = regex.search(r"(?<=^|[^\d])" + clock + r"(?=$|[\s,]+)", text[parsed_date.index_of_date : parsed_date.index_of_date + parsed_date.length_of_date])
    else:
        # look anywhere within string: hh:mm:ss <UTC offset>
        m = regex.search(r"(?<=^|\s+|\s*T\s*)" + offset_clock.replace(r"(?P<offset_mm>\d{2})", r"(?P<offset_mm>\d{2})?") + r"(?=$|[^\d\w])", text)
        if m is None:
            # look for [h]h:mm[:ss] [PM/AM] [UTC/GMT]
            m = regex.search(r"(?<=^|\s+|\s*T\s*)" + clock + r"(?=$|[^\d\w])", text)
    if m is None:
        return None

    groups = m.groupdict()
    hour = int(groups["hour"])
    if hour < 0 or hour > 23:
        return None
    minute = int(groups["minute"])
    if minute < 0 or minute > 59:
        return None
    second = 0
    if groups.get("second"):
        second = int(groups["second"])
        if second < 0 or second > 59:
            return None
    ampm = (groups.get("ampm") or "").upper()
    if ampm == "PM" and hour < 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour -= 12
    date_time = datetime(1, 1, 1, hour, minute, second)

    if groups.get("offset_hh") is not None:
        offset = timedelta(hours=int(groups["offset_hh"]), minutes=int(groups.get("offset_mm") or 0))
        if groups["offset_sign"] == "-":
            offset = -offset
        return ParsedDateTime(-1, -1, m.start(), m.end() - m.start(), date_time, offset)
    if groups.get("time_zone") is not None:
        offset = {"UTC": timedelta(0), "GMT": timedelta(0), "CST": timedelta(hours=-6), "EST": timedelta(hours=-5)}[groups["time_zone"]]
        return ParsedDateTime(-1, -1, m.start(), m.end() - m.start(), date_time, offset)
    return ParsedDateTime(-1, -1, m.start(), m.end() - m.start(), date_time)


_MONTH_NUMBERS = {
    "Jan": 1, "JAN": 1, "Feb": 2, "FEB": 2, "Mar": 3, "MAR": 3, "Apr": 4, "APR": 4, "May": 5, "MAY": 5, "Jun": 6, "JUN": 6,
    "Jul": 7, "Aug": 8, "AUG": 8, "Sep": 9, "SEP": 9, "Oct": 10, "OCT": 10, "Nov": 11, "NOV": 11, "Dec": 12, "DEC": 12,
}  # fmt: skip
_MONTH = r"(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[uarychilestmbro]*"
_DATE_PATTERNS = [
    # month dd yyyy
    regex.compile(r"(?:^|[^\d\w])" + _MONTH + r"\s+(?P<day>\d{1,2})(?:-?st|-?th|-?rd|-?nd)?\s*,?\s*(?P<year>\d{4})(?=$|[^\d\w])", regex.IGNORECASE),
    # dd month [yy]yy
    regex.compile(r"(?:^|[^\d\w:])(?P<day>\d{1,2})(?:-?st\s+|-?th\s+|-?rd\s+|-?nd\s+|-|\s+)" + _MONTH + r"(?:\s*,?\s*|-)'?(?P<year>\d{2}|\d{4})(?=$|[^\d\w])", regex.IGNORECASE),
    # yyyy month dd
    regex.compile(r"(?:^|[^\d\w])(?P<year>\d{4})\s+" + _MONTH + r"\s+(?P<day>\d{1,2})(?:-?st|-?th|-?rd|-?nd)?(?=$|[^\d\w])", regex.IGNORECASE),
    # month dd hh:mm:ss MDT|UTC yyyy
    regex.compile(r"(?:^|[^\d\w])" + _MONTH + r"\s+(?P<day>\d{1,2})\s+\d{2}\:\d{2}\:\d{2}\s+(?:MDT|UTC)\s+(?P<year>\d{4})(?=$|[^\d\w])", regex.IGNORECASE),
    # month dd [yyyy]
    regex.compile(r"(?:^|[^\d\w])" + _MONTH + r"\s+(?P<day>\d{1,2})(?:-?st|-?th|-?rd|-?nd)?(?:\s*,?\s*(?P<year>\d{4}))?(?=$|[^\d\w])", regex.IGNORECASE),
]
_SLASHED = regex.compile(r"(?<=^|[^\d])(?P<day>\d{1,2})\s*(?P<separator>[\\/\.])+\s*(?P<month>\d{1,2})\s*(?P=separator)+\s*(?P<year>\d{2}|\d{4})(?=$|[^\d])", regex.IGNORECASE)
_DASHED = regex.compile(r"(?<=^|[^\d])(?P<year>\d{2}|\d{4})\s*(?P<separator>[\-])\s*(?P<month>\d{1,2})\s*(?P=separator)+\s*(?P<day>\d{1,2})(?=$|[^\d])", regex.IGNORECASE)


def try_parse_date(text: str, default_format: int, default_date: datetime) -> ParsedDateTime | None:
    if not text:
        return None

    # look for dd/mm/yy
    m = _SLASHED.search(text)
    if m is not None:
        year, first, second = int(m.group("year")), int(m.group("day")), int(m.group("month"))
        # USDate reads the first number as the month
        parsed = _convert_to_date(year, first, second) if (default_format ^ US_DATE) == US_DATE else _convert_to_date(year, second, first)
        return ParsedDateTime(m.start(), m.end() - m.start(), -1, -1, parsed) if parsed else None

    # look for [yy]yy-mm-dd
    m = _DASHED.search(text)
    if m is not None:
        parsed = _convert_to_date(int(m.group("year")), int(m.group("month")), int(m.group("day")))
        return ParsedDateTime(m.start(), m.end() - m.start(), -1, -1, parsed) if parsed else None

    for pattern in _DATE_PATTERNS:
        m = pattern.search(text)
        if m is not None:
            break
    else:
        return None
    month = _MONTH_NUMBERS.get(m.group("month"), -1)
    year = int(m.group("year")) if m.group("year") else default_date.year
    parsed = _convert_to_date(year, month, int(m.group("day")))
    return ParsedDateTime(m.start(), m.end() - m.start(), -1, -1, parsed) if parsed else None


def _convert_to_date(year: int, month: int, day: int) -> datetime | None:
    if year >= 100:
        if year < 1000:
            return None
    elif year > 30:
        year += 1900
    else:
        year += 2000
    try:
        return datetime.combine(date(year, month, day), time())
    except ValueError:
        return None
