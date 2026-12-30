"""Ported from Prowlarr src/NzbDrone.Core.Test/ParserTests/DateTimeRoutinesFixture.cs and DateTimeUtilFixture.cs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest

from mastarr.indexers.cardigann import dates

NOW = datetime.now()

ROUTINES = [
    ("Member since:  \t10-Feb-2008", datetime(2008, 2, 10, 0, 0, 0)),
    ("Last Update: 18:16 11 Feb '08 ", datetime(2008, 2, 11, 18, 16, 0)),
    ("date\tTue, Feb 10, 2008 at 11:06 AM", datetime(2008, 2, 10, 11, 6, 0)),
    ("see at 12/31/2007 14:16:32", datetime(2007, 12, 31, 14, 16, 32)),
    ("sack finish 14:16:32 November 15 2008, 1-144 app", datetime(2008, 11, 15, 14, 16, 32)),
    ("Genesis Message - Wed 04 Feb 08 - 19:40", datetime(2008, 2, 4, 19, 40, 0)),
    ("The day 07/31/07 14:16:32 is ", datetime(2007, 7, 31, 14, 16, 32)),
    ("Shipping is on us until December 24, 2008 within the U.S. ", datetime(2008, 12, 24, 0, 0, 0)),
    (" 2008 within the U.S. at 14:16:32", datetime(NOW.year, NOW.month, NOW.day, 14, 16, 32)),
    ("5th November, 1994, 8:15:30 pm", datetime(1994, 11, 5, 20, 15, 30)),
    ("7 boxes January 31 , 14:16:32.", datetime(NOW.year, 1, 31, 14, 16, 32)),
    ("the blue sky of Sept  30th  2008 14:16:32", datetime(2008, 9, 30, 14, 16, 32)),
    (" e.g. 1997-07-16T19:20:30+01:00", datetime(1997, 7, 16, 19, 20, 30)),
    ("Apr 1st, 2008 14:16:32 tufa 6767", datetime(2008, 4, 1, 14, 16, 32)),
    ("wait for 07/31/07 14:16:32", datetime(2007, 7, 31, 14, 16, 32)),
    ("later 12.31.08 and before 1.01.09", datetime(2008, 12, 31, 0, 0, 0)),
    ("Expires: Sept  30th  2008 14:16:32", datetime(2008, 9, 30, 14, 16, 32)),
    ("Offer expires Apr 1st, 2007, 14:16:32", datetime(2007, 4, 1, 14, 16, 32)),
    ("Expires  14:16:32 January 31.", datetime(NOW.year, 1, 31, 14, 16, 32)),
    ("Expires  14:16:32 January 31-st.", datetime(NOW.year, 1, 31, 14, 16, 32)),
    ("Expires 23rd January 2010.", datetime(2010, 1, 23, 0, 0, 0)),
    ("Expires January 22nd, 2010.", datetime(2010, 1, 22, 0, 0, 0)),
    ("Expires DEC 22, 2010.", datetime(2010, 12, 22, 0, 0, 0)),
    ("Version: 1.0.0.692 6/1/2010 2:28:04 AM ", datetime(2010, 6, 1, 2, 28, 4)),
    ("Version: 1.0.0.692 04/21/11 12:30am ", datetime(2011, 4, 21, 0, 30, 0)),
    ("Version: 1.0.0.692 04/21/11 12:30pm ", datetime(2011, 4, 21, 12, 30, 0)),
    ("Version: Thu Aug 06 22:32:15 MDT 2009 ", datetime(2009, 8, 6, 22, 32, 15)),
]


@pytest.mark.parametrize(("text", "expected"), ROUTINES)
def test_should_parse_date(text: str, expected: datetime) -> None:
    parsed = dates.try_parse_date_or_time(text, dates.US_DATE, NOW)
    assert parsed is not None and parsed.date_time == expected


@pytest.mark.parametrize(
    ("value", "layout", "std", "expected"),
    [
        ("2022-08-08 02:07:39 -02:00", "2006-01-02 15:04:05 -07:00", "%Y-%m-%d %H:%M:%S %z", "2022-08-08 04:07:39 +0000"),
        ("2022-08-08 02:07:39 -02:00", "yyyy-MM-dd HH:mm:ss zzz", "%Y-%m-%d %H:%M:%S %z", "2022-08-08 04:07:39 +0000"),
        ("2022-08-08 -02:00", "2006-01-02 -07:00", "%Y-%m-%d %z", "2022-08-08 +0000"),
        ("2022-08-08 -02:00", "yyyy-MM-dd zzz", "%Y-%m-%d %z", "2022-08-08 +0000"),
        ("02:07:39 -02:00", "15:04:05 -07:00", "%H:%M:%S %z", "04:07:39 +0000"),
        ("02:07:39 -02:00", "HH:mm:ss zzz", "%H:%M:%S %z", "04:07:39 +0000"),
        ("-02:00", "zzz", "%z", "+0000"),
        ("-02:00", "-07:00", "%z", "+0000"),
    ],
)
def test_parse_datetime_golang(value: str, layout: str, std: str, expected: str) -> None:
    assert dates.parse_datetime_golang(value, layout, UTC).astimezone(UTC).strftime(std) == expected


@pytest.mark.parametrize("tz", [UTC, timezone(timedelta(hours=-3))])
def test_should_format_date_invariant(tz: timezone) -> None:
    now = datetime.now(tz).replace(microsecond=0)
    parsed = dates.from_unknown(now.strftime("%Y-%m-%d %H:%M:%S"), tz)
    assert dates.format_rfc1123z(parsed) == dates.format_rfc1123z(now)
    # the date filters write Rfc1123Z and FromUnknown reads it back exactly
    assert dates.from_unknown(dates.format_rfc1123z(now), tz) == now


def test_from_unknown_shapes() -> None:
    assert dates.from_unknown("1700000000", UTC) == datetime(2023, 11, 14, 22, 13, 20, tzinfo=UTC)
    assert abs(dates.from_unknown("3 hours, 2 mins ago", UTC) - (datetime.now(UTC) - timedelta(hours=3, minutes=2))) < timedelta(seconds=5)
    today = dates.from_unknown("Today, 14:22", UTC)
    assert (today.date(), today.hour, today.minute) == (datetime.now(UTC).date(), 14, 22)
    assert dates.from_unknown("Yesterday at 2:22 pm", UTC).date() == datetime.now(UTC).date() - timedelta(days=1)
    assert dates.from_unknown("Saturday at 14:22", UTC).weekday() == 5
    assert dates.from_unknown("12-31 10:00", UTC) == datetime(datetime.now(UTC).year, 12, 31, 10, 0, tzinfo=UTC)
    with pytest.raises(dates.InvalidDateException):
        dates.from_unknown("not a date", UTC)
