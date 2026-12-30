"""Oscars week on Discover (Mastarr's addition, Settings > Extras > Holidays and occasions): from a week before the
Academy Awards to the day after, a gold row of that year's Best Picture nominees, the winner marked once it's known.

Wikidata knows the ceremonies (instances of "Academy Awards ceremony" with their dates) and the nominations (films
"nominated for" or "award received" Academy Award for Best Picture, for that ceremony or in its year); TMDB finds each
film by its IMDb id. Wikidata's nominations can be incomplete, so the row shows the ones it has. Nothing here raises:
when Wikidata can't be reached the row just doesn't appear.
"""

from __future__ import annotations

import logging
import time
from datetime import date, timedelta
from typing import Any

import httpx

from mastarr.core.tls import ssl_context
from mastarr.metadata import service
from mastarr.metadata.tmdb import TmdbError

log = logging.getLogger(__name__)

ENDPOINT = "https://query.wikidata.org/sparql"
USER_AGENT = "Mastarr/1.0 (self-hosted media manager; Discover's Oscars row)"
CEREMONY = "Q16913666"  # Academy Awards ceremony
BEST_PICTURE = "Q102427"
DAYS_BEFORE = 7  # the row appears this many days before the ceremony
DAYS_AFTER = 1  # and stays until this many days after
CACHE_SECONDS = 6 * 3600
FAILURE_SECONDS = 15 * 60  # after a failure, wait this long before asking Wikidata again
TIMEOUT = 30.0

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None

_cache: dict[str, tuple[float, Any]] = {}


def reset() -> None:
    """Tests."""
    _cache.clear()


def _cached(key: str) -> tuple[bool, Any]:
    hit = _cache.get(key)
    if hit is None or time.monotonic() > hit[0]:
        return False, None
    return True, hit[1]


def _keep(key: str, value: Any, seconds: float = CACHE_SECONDS) -> Any:
    _cache[key] = (time.monotonic() + seconds, value)
    return value


async def _sparql(query: str) -> list[dict[str, Any]]:
    client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
    headers = {"User-Agent": USER_AGENT, "Accept": "application/sparql-results+json"}
    async with httpx.AsyncClient(timeout=TIMEOUT, headers=headers, **client_args) as client:
        response = await client.get(ENDPOINT, params={"query": query})
    response.raise_for_status()
    return response.json()["results"]["bindings"]


def _value(binding: dict[str, Any], name: str) -> str:
    return str((binding.get(name) or {}).get("value") or "")


async def ceremonies() -> list[dict[str, Any]] | None:
    """Every Academy Awards ceremony Wikidata knows, with its date, newest first; None when Wikidata can't be read."""
    known, value = _cached("ceremonies")
    if known:
        return value
    query = f"""SELECT ?c ?cLabel ?date WHERE {{
  ?c wdt:P31 wd:{CEREMONY}; wdt:P585 ?date .
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}} ORDER BY DESC(?date) LIMIT 12"""
    try:
        bindings = await _sparql(query)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.debug("Couldn't read the Academy Awards ceremonies from Wikidata: %s", e)
        return _keep("ceremonies", None, FAILURE_SECONDS)
    out = []
    for b in bindings:
        try:
            day = date.fromisoformat(_value(b, "date")[:10])
        except ValueError:
            continue
        out.append({"id": _value(b, "c").rsplit("/", 1)[-1], "name": _value(b, "cLabel"), "date": day})
    return _keep("ceremonies", out)


async def ceremony_near(day: date) -> dict[str, Any] | None:
    """The ceremony whose Oscars week this is: from DAYS_BEFORE days before it to DAYS_AFTER days after."""
    for ceremony in await ceremonies() or []:
        if ceremony["date"] - timedelta(days=DAYS_BEFORE) <= day <= ceremony["date"] + timedelta(days=DAYS_AFTER):
            return ceremony
    return None


async def nominees(ceremony: dict[str, Any]) -> list[dict[str, Any]] | None:
    """The ceremony's Best Picture nominees: [{imdb_id, won}], None when Wikidata can't be read."""
    key = f"nominees:{ceremony['id']}"
    known, value = _cached(key)
    if known:
        return value
    c = ceremony["id"]
    query = f"""SELECT DISTINCT ?imdb ?won WHERE {{
  {{ ?film p:P1411 ?s . ?s ps:P1411 wd:{BEST_PICTURE} . BIND(false AS ?won) }}
  UNION {{ ?film p:P166 ?s . ?s ps:P166 wd:{BEST_PICTURE} . BIND(true AS ?won) }}
  OPTIONAL {{ ?s pq:P805 ?c }}
  OPTIONAL {{ ?s pq:P585 ?d }}
  FILTER(?c = wd:{c} || (BOUND(?d) && YEAR(?d) = {ceremony["date"].year}))
  ?film wdt:P345 ?imdb .
  FILTER(STRSTARTS(?imdb, "tt"))
}}"""
    try:
        bindings = await _sparql(query)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        log.debug("Couldn't read the Best Picture nominees from Wikidata: %s", e)
        return _keep(key, None, FAILURE_SECONDS)
    won: dict[str, bool] = {}
    for b in bindings:
        imdb_id = _value(b, "imdb")
        won[imdb_id] = won.get(imdb_id, False) or _value(b, "won") == "true"
    return _keep(key, [{"imdb_id": i, "won": w} for i, w in won.items()])


async def row(day: date) -> dict[str, Any] | None:
    """Discover's gold row for Oscars week: the ceremony and its nominees as cards (winner first), None outside the
    week or when nothing is known."""
    ceremony = await ceremony_near(day)
    if ceremony is None:
        return None
    key = f"row:{ceremony['id']}"
    known, value = _cached(key)
    if known:
        return value
    films = await nominees(ceremony)
    if not films:
        return None
    from mastarr.metadata import discover

    try:
        tmdb = await service.client()
    except TmdbError as e:
        log.debug("Oscars row: %s", e)
        return None
    results: list[dict[str, Any]] = []
    winners: set[int] = set()
    for film in films:
        try:
            found = await tmdb.find(film["imdb_id"], "imdb_id")
        except TmdbError as e:
            log.debug("TMDB couldn't find %s: %s", film["imdb_id"], e)
            continue
        movie = next(iter(found.get("movie_results") or []), None)
        if movie and movie.get("id"):
            results.append(movie)
            if film["won"]:
                winners.add(int(movie["id"]))
    cards = await discover.enrich(results, "movie")
    for card in cards:
        card["won"] = card["tmdb_id"] in winners
    cards.sort(key=lambda c: (not c["won"], c["title"].casefold()))
    out = {"ceremony": ceremony["name"], "date": ceremony["date"].isoformat(), "results": cards}
    return _keep(key, out, FAILURE_SECONDS if not cards else CACHE_SECONDS)
