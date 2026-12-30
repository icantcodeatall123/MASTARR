"""Dates that dress Mastarr up (Mastarr's addition, Settings > Extras): Halloween week and Friday the 13th put horror on
Discover's marquee with flickering bulbs, December brings red and green bulbs with snow on the marquee, May the 4th
bills the Star Wars saga, and so on. The UI picks the look from the occasion's id; this module decides the day and
what the marquee bills. Days are the server's local days (the desktop app runs on the user's PC; Docker follows TZ).
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.settings.sections import ExtrasSettings

# TMDB movie genres
HORROR = 27
ROMANCE = 10749
FAMILY = 10751

# TMDB collections
STAR_WARS = 10
BACK_TO_THE_FUTURE = 264


@dataclass(frozen=True)
class Occasion:
    id: str
    name: str
    title: str | None = None  # the marquee's name instead of the row's own
    subtitle: str | None = None
    genre: int | None = None  # the marquee bills this TMDB movie genre (well reviewed) instead of what's in cinemas
    collection: int | None = None  # ... or this collection

    @property
    def bills(self) -> bool:
        """Whether the marquee bills something other than what's in cinemas."""
        return self.genre is not None or self.collection is not None

    def resource(self) -> dict[str, Any]:
        return {**asdict(self), "bills": self.bills}


HALLOWEEN = Occasion("halloween", "Halloween", "Halloween", "Horror for the season, with great reviews", genre=HORROR)
FRIDAY_13TH = Occasion("friday13", "Friday the 13th", "Friday the 13th", "Horror, if you dare", genre=HORROR)
NEW_YEAR = Occasion("newyear", "New Year")
DECEMBER = Occasion("december", "December")
VALENTINES = Occasion("valentines", "Valentine's Day", "Date Night", "Romance, with great reviews", genre=ROMANCE)
ST_PATRICKS = Occasion("stpatricks", "St Patrick's Day")
APRIL_FOOLS = Occasion("aprilfools", "April Fools' Day")
MAY_THE_4TH = Occasion("maythe4th", "May the 4th", "May the 4th", "The Star Wars saga", collection=STAR_WARS)
CANADA_DAY = Occasion("canadaday", "Canada Day")
JULY_4TH = Occasion("july4th", "Independence Day")
BTTF_DAY = Occasion("bttfday", "Back to the Future Day", "Back to the Future Day", "The day Marty and Doc arrive in 2015", collection=BACK_TO_THE_FUTURE)
THANKSGIVING = Occasion("thanksgiving", "Thanksgiving", "Family Feast", "Family films, with great reviews", genre=FAMILY)

HALLOWEEN_FROM = 24  # Halloween week: October 24 to 31


def occasion_on(day: date, country: str) -> Occasion | None:
    """The occasion on a day in a metadata country (Settings > Metadata decides the national holidays)."""
    month, dom, weekday = day.month, day.day, day.weekday()
    country = country.upper()
    if (month, dom) == (10, 21):
        return BTTF_DAY
    if month == 10 and dom >= HALLOWEEN_FROM:
        return HALLOWEEN
    if dom == 13 and weekday == 4:
        return FRIDAY_13TH
    if (month, dom) in ((12, 31), (1, 1)):
        return NEW_YEAR
    if month == 12:
        return DECEMBER
    if (month, dom) == (2, 14):
        return VALENTINES
    if (month, dom) == (3, 17):
        return ST_PATRICKS
    if (month, dom) == (4, 1):
        return APRIL_FOOLS
    if (month, dom) == (5, 4):
        return MAY_THE_4TH
    if country == "CA" and (month, dom) == (7, 1):
        return CANADA_DAY
    if country == "US" and (month, dom) == (7, 4):
        return JULY_4TH
    if country == "US" and month == 11 and weekday == 3 and 22 <= dom <= 28:  # the fourth Thursday
        return THANKSGIVING
    if country == "CA" and month == 10 and weekday == 0 and 8 <= dom <= 14:  # the second Monday
        return THANKSGIVING
    return None


def today() -> date:
    """The local day. MASTARR_TODAY (YYYY-MM-DD) pretends it's another day, to see an occasion out of season."""
    override = os.environ.get("MASTARR_TODAY")
    if override:
        try:
            return date.fromisoformat(override)
        except ValueError:
            pass
    return datetime.now().date()


def extras(db: Session) -> ExtrasSettings:
    return settings.get(db, ExtrasSettings)


def current(db: Session) -> Occasion | None:
    """Today's occasion, None when there's none or Settings > Extras turns them off."""
    if not extras(db).occasions:
        return None
    from mastarr.metadata import service as metadata_service

    return occasion_on(today(), metadata_service.certification_country(db))
