"""A small iCalendar (RFC 5545) writer for the calendar feed, standing in for Ical.Net in Radarr and Sonarr.

Only what the feeds use: VCALENDAR with NAME / X-WR-CALNAME and VEVENTs with UID, DTSTAMP, DTSTART/DTEND (dates or UTC
times), STATUS, SUMMARY, DESCRIPTION and CATEGORIES. Text is escaped and lines are folded at 75 octets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime


def escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\\n").replace("\n", "\\n")


def fold(line: str) -> str:
    """Folds a content line into 75-octet pieces (continuations start with a space), never splitting a character."""
    out: list[str] = []
    current, size, limit = "", 0, 75
    for char in line:
        width = len(char.encode())
        if size + width > limit:
            out.append(current)
            current, size, limit = " ", 1, 75
        current += char
        size += width
    out.append(current)
    return "\r\n".join(out)


def _when(value: date | datetime) -> tuple[str, str]:
    """(parameters, value) for DTSTART/DTEND: a date, or a time in UTC."""
    if isinstance(value, datetime):
        moment = value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
        return "", moment.strftime("%Y%m%dT%H%M%SZ")
    return ";VALUE=DATE", value.strftime("%Y%m%d")


@dataclass
class Event:
    uid: str
    start: date | datetime
    end: date | datetime | None
    summary: str
    status: str = "CONFIRMED"  # CONFIRMED | TENTATIVE
    description: str | None = None
    categories: list[str] = field(default_factory=list)


def calendar(product_id: str, name: str, events: list[Event], now: datetime | None = None) -> str:
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{product_id}", f"NAME:{escape(name)}", f"X-WR-CALNAME:{escape(name)}"]
    for e in events:
        lines += ["BEGIN:VEVENT", f"UID:{e.uid}", f"DTSTAMP:{stamp}"]
        params, value = _when(e.start)
        lines.append(f"DTSTART{params}:{value}")
        if e.end is not None:
            params, value = _when(e.end)
            lines.append(f"DTEND{params}:{value}")
        lines += [f"STATUS:{e.status}", f"SUMMARY:{escape(e.summary)}"]
        if e.description:
            lines.append(f"DESCRIPTION:{escape(e.description)}")
        categories = [c for c in e.categories if c]
        if categories:
            lines.append("CATEGORIES:" + ",".join(escape(c) for c in categories))
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(line) for line in lines) + "\r\n"
