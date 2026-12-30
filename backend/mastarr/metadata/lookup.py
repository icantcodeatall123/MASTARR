"""Add-new search ("lookup") and title details.

Term parsing is Radarr SkyHookProxy.SearchForNewMovie for movies (imdb.com / themoviedb.org links, the release
parser for "Title (Year)" or ids inside a folder name, imdb:/imdbid:, tmdb:/tmdbid:, a trailing ", The" stripped)
and Sonarr SkyHookProxy.SearchForNewSeries for series (tvdb:/tvdbid:), plus Seerr's search providers for
imdb: and tmdb: on series (server/lib/search.ts). Spec: "Search accepts plain titles, tmdb:123, and
imdb:tt1234567 (via TMDB /find)".

Each TMDB search result is enriched with its details (external ids, certification, release dates) so IMDb
ratings and certifications can be shown, sorted and filtered; details are kept in movie_metadata/series_metadata
and reused for a day.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Literal

import regex
from sqlalchemy.orm import Session

from mastarr.db import session_scope, utcnow
from mastarr.indexers.base import db_call
from mastarr.metadata import mapping, quotes, service
from mastarr.metadata.tmdb import MOVIE_LOOKUP_APPEND, TV_LOOKUP_APPEND, Tmdb, TmdbError, TmdbNotFoundError
from mastarr.models import AlternativeTitleRow, ImdbRatingRow, MovieMetadataRow, SeriesMetadataRow
from mastarr.parser.movie.parser import clean_movie_title, normalize_imdb_id, parse_movie_title
from mastarr.parser.tv.parser import clean_series_title

log = logging.getLogger(__name__)

FRESH = timedelta(hours=24)
MAX_RESULTS = 20
DETAIL_CONCURRENCY = 8

MediaType = Literal["movie", "tv"]

_IMDB_URL = regex.compile(r"\bimdb\.com/title/(tt\d{7,})\b", regex.IGNORECASE)
_TMDB_MOVIE_URL = regex.compile(r"\bthemoviedb\.org/movie/(\d+)\b", regex.IGNORECASE)
_TMDB_TV_URL = regex.compile(r"\bthemoviedb\.org/tv/(\d+)\b", regex.IGNORECASE)
_TITLE_YEAR = regex.compile(r"^(?<title>.+?)[\s._]*\((?<year>(?:19|20)\d{2})\)\s*$")
_BARE_IMDB = regex.compile(r"^tt\d{7,}$", regex.IGNORECASE)
# Ids in a folder name, as Sonarr/Radarr name folders ({imdb-tt0903747}, [tvdb-81189], {tmdbid-1396}, ...).
_FOLDER_ID = regex.compile(r"\b(?<kind>imdb|tvdb|tmdb)(?:id)?[-=](?<id>tt\d{7,}|\d+)\b", regex.IGNORECASE)
_FOLDER_TAGS = regex.compile(r"\s*(?:\[[^\]]*\]|\{[^}]*\})")
_FOLDER_YEARS = regex.compile(r"(?:[\s._]*\((?<year>(?:19|20)\d{2})\))+\s*$")
INT32_MAX = 2**31 - 1


def _id(slug: str) -> int | None:
    """int.TryParse plus "an id is positive"."""
    return int(slug) if slug.isdigit() and 0 < int(slug) <= INT32_MAX else None


@dataclass(frozen=True)
class Term:
    kind: Literal["title", "imdb", "tmdb", "tvdb", "none"]
    query: str = ""
    year: int | None = None
    id: str | int | None = None


def _prefixed(lower: str, *prefixes: str) -> str | None:
    for prefix in prefixes:
        if lower.startswith(prefix):
            return lower.split(":", 1)[1].strip()
    return None


def _strip_trailing_the(title: str) -> str:
    if title.endswith(",the"):
        return title[:-4]
    if title.endswith(", the"):
        return title[:-5]
    return title


def parse_movie_term(term: str) -> Term:
    """SkyHookProxy.SearchForNewMovie, up to the search request."""
    title = term.strip()
    if m := _IMDB_URL.search(title):
        title = "imdb:" + m.group(1)
    elif m := _TMDB_MOVIE_URL.search(title):
        title = "tmdb:" + m.group(1)

    lower = title.lower().replace(".", "")
    parser_title = lower
    year: int | None = None
    parsed = parse_movie_title(title, True)
    if parsed is not None and parsed.primary_movie_title != title:
        # Parser found something interesting!
        parser_title = (parsed.primary_movie_title or "").lower().replace(".", " ")
        if parsed.year > 1800:
            year = parsed.year
        # Mastarr: the title and year come along, for when TMDB doesn't know the id.
        if parsed.imdb_id:
            return Term("imdb", _strip_trailing_the(parser_title).strip(), year, parsed.imdb_id)
        if parsed.tmdb_id > 0:
            return Term("tmdb", id=parsed.tmdb_id)
    parser_title = _strip_trailing_the(parser_title)

    if (slug := _prefixed(lower, "imdb:", "imdbid:")) is not None:
        if not slug or any(c.isspace() for c in slug):
            return Term("none")
        return Term("imdb", id=slug)
    if (slug := _prefixed(lower, "tmdb:", "tmdbid:")) is not None:
        return Term("tmdb", id=tmdb_id) if (tmdb_id := _id(slug)) else Term("none")
    if _BARE_IMDB.match(title):
        # Mastarr: a bare IMDb id, as Sonarr's search accepts it
        return Term("imdb", id=title.lower())
    query = parser_title.replace("_", " ").replace("+", " ").strip()
    return Term("title", query=query, year=year) if query else Term("none")


def parse_series_term(term: str) -> Term:
    """SkyHookProxy.SearchForNewSeries (tvdb:), Seerr's imdb:/tmdb: providers, and "Title (Year)" folder names."""
    title = term.strip()
    if m := _IMDB_URL.search(title):
        title = "imdb:" + m.group(1)
    elif m := _TMDB_TV_URL.search(title):
        title = "tmdb:" + m.group(1)
    lower = title.lower()
    if (slug := _prefixed(lower, "tvdb:", "tvdbid:")) is not None:
        return Term("tvdb", id=tvdb_id) if (tvdb_id := _id(slug)) else Term("none")
    if (slug := _prefixed(lower, "imdb:", "imdbid:")) is not None:
        imdb_id = normalize_imdb_id(slug)
        return Term("imdb", id=imdb_id) if imdb_id else Term("none")
    if (slug := _prefixed(lower, "tmdb:", "tmdbid:")) is not None:
        return Term("tmdb", id=tmdb_id) if (tmdb_id := _id(slug)) else Term("none")
    if _BARE_IMDB.match(title):
        return Term("imdb", id=title.lower())
    return _series_folder(title)


def _series_folder(name: str) -> Term:
    """A series folder name (Mastarr: Sonarr leaves this to its metadata server). An id in it is an exact match,
    with the title and year kept for when TMDB doesn't know the id; otherwise the title without tags and the
    (sometimes repeated) year, e.g. "Alice in Borderland (2020) (2020) [imdb-tt10795658]"."""
    title = _FOLDER_TAGS.sub("", name).strip()
    year = None
    if m := _FOLDER_YEARS.search(title):
        year = int(m.captures("year")[0])
        title = title[: m.start()].strip()
    title = title.replace(".", " ").strip() if year else title
    if m := _FOLDER_ID.search(name):
        kind, value = m.group("kind").lower(), m.group("id")
        if kind == "imdb" and (imdb_id := normalize_imdb_id(value)):
            return Term("imdb", title, year, imdb_id)
        if kind in ("tvdb", "tmdb") and (number := _id(value)):
            return Term(kind, title, year, number)  # type: ignore[arg-type]
    return Term("title", query=title, year=year) if title else Term("none")


# -- storage -------------------------------------------------------------------------------------------


def _model(media_type: MediaType) -> type[MovieMetadataRow] | type[SeriesMetadataRow]:
    return MovieMetadataRow if media_type == "movie" else SeriesMetadataRow


# Lookups enrich up to 20 titles at once. SQLite has one writer, and a session that read before writing can't
# wait for the lock once someone else committed (it fails at once with "database is locked"), so stores are
# serialized here, each in its own short session.
_store_lock = threading.Lock()


def upsert(db: Session, media_type: MediaType, values: dict[str, Any]) -> dict[str, Any]:
    """Store mapped details, join the IMDb rating and return the resource."""
    model = _model(media_type)
    values = dict(values)
    alternative_titles: list[str] | None = values.pop("alternative_titles", None)
    row = db.query(model).filter_by(tmdb_id=values["tmdb_id"]).one_or_none()
    if row is None:
        row = model(tmdb_id=values["tmdb_id"], title=values["title"], status=values["status"])
        db.add(row)
    for key, value in values.items():
        setattr(row, key, value)
    if alternative_titles is not None:
        db.flush()
        owner = "movie_metadata_id" if media_type == "movie" else "series_metadata_id"
        db.query(AlternativeTitleRow).filter_by(**{owner: row.id}).delete()
        for title in alternative_titles:
            clean = clean_movie_title(title) if media_type == "movie" else clean_series_title(title)
            if clean:
                db.add(AlternativeTitleRow(title=title, clean_title=clean, **{owner: row.id}))
    rating = db.get(ImdbRatingRow, row.imdb_id) if row.imdb_id else None
    row.imdb_rating, row.imdb_votes = (rating.rating, rating.votes) if rating else (None, None)
    row.last_info_sync = utcnow()
    db.flush()
    return mapping.to_resource(row)


def store(media_type: MediaType, values: dict[str, Any]) -> dict[str, Any]:
    with _store_lock, session_scope() as db:
        return upsert(db, media_type, values)


def _fresh(db: Session, media_type: MediaType, tmdb_ids: list[int], country: str) -> dict[int, dict[str, Any]]:
    cutoff = utcnow() - FRESH
    model = _model(media_type)
    rows = db.query(model).filter(model.tmdb_id.in_(tmdb_ids)).all()
    return {
        r.tmdb_id: mapping.to_resource(r)
        for r in rows
        if r.last_info_sync is not None and r.last_info_sync > cutoff and r.certification_country == country
    }


async def fetch(tmdb: Tmdb, media_type: MediaType, tmdb_id: int, country: str, full: bool = False) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fetch details from TMDB and store them. Returns (resource, raw details)."""
    if media_type == "movie":
        details = await (tmdb.movie(tmdb_id) if full else tmdb.movie(tmdb_id, MOVIE_LOOKUP_APPEND))
        values = mapping.movie_values(details, country)
    else:
        details = await (tmdb.tv(tmdb_id) if full else tmdb.tv(tmdb_id, TV_LOOKUP_APPEND))
        values = mapping.series_values(details, country)
    resource = await asyncio.to_thread(store, media_type, values)
    return resource, details


def _basic(media_type: MediaType, result: dict[str, Any]) -> dict[str, Any]:
    """A resource from the search result alone (when its details couldn't be fetched)."""
    date_value = result.get("release_date" if media_type == "movie" else "first_air_date") or ""
    return {
        "media_type": media_type,
        "tmdb_id": result["id"],
        "imdb_id": None,
        "title": result.get("title") or result.get("name") or "",
        "original_title": result.get("original_title") or result.get("original_name"),
        "year": int(date_value[:4]) if date_value[:4].isdigit() else 0,
        "overview": result.get("overview") or None,
        "status": None,
        "runtime": 0,
        "genres": [],
        "certification": None,
        "ratings": {"imdb": None, "tmdb": {"value": result.get("vote_average"), "votes": result.get("vote_count")} if result.get("vote_count") else None},
        "popularity": result.get("popularity"),
        "poster_path": result.get("poster_path"),
        "backdrop_path": result.get("backdrop_path"),
    }


async def _search(tmdb: Tmdb, media_type: MediaType, term: Term) -> list[dict[str, Any]]:
    if term.kind == "none":
        return []
    if term.kind == "tmdb":
        return [{"id": int(term.id)}]  # type: ignore[arg-type]
    if term.kind in ("imdb", "tvdb"):
        found = await tmdb.find(str(term.id), "imdb_id" if term.kind == "imdb" else "tvdb_id")
        results = found.get("movie_results" if media_type == "movie" else "tv_results", [])
        if results or not term.query:
            return results
        # An id from a folder name that TMDB doesn't know: search by the folder's title instead.
    search = tmdb.search_movies if media_type == "movie" else tmdb.search_tv
    results = (await search(term.query, year=term.year)).get("results", [])
    if not results and term.year:
        results = (await search(term.query)).get("results", [])
    return results


async def lookup(media_type: MediaType, raw_term: str) -> list[dict[str, Any]]:
    term = parse_movie_term(raw_term) if media_type == "movie" else parse_series_term(raw_term)
    tmdb = await service.client()
    country = await db_call(service.certification_country)
    try:
        results = (await _search(tmdb, media_type, term))[:MAX_RESULTS]
    except TmdbNotFoundError:
        return []
    except TmdbError as e:
        service.note_failure(e)
        raise
    service.note_success()
    ids = [r["id"] for r in results]
    cached = await db_call(_fresh, media_type, ids, country)
    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def enrich(result: dict[str, Any]) -> dict[str, Any] | None:
        if result["id"] in cached:
            return cached[result["id"]]
        async with semaphore:
            try:
                return (await fetch(tmdb, media_type, result["id"], country))[0]
            except TmdbNotFoundError:
                return None if term.kind == "tmdb" else _basic(media_type, result)
            except TmdbError as e:
                log.warning("TMDB details for %s %s failed: %s", media_type, result["id"], e)
                return _basic(media_type, result) if "title" in result or "name" in result else None

    enriched = await asyncio.gather(*(enrich(r) for r in results))
    return [r for r in enriched if r is not None]


def _people(details: dict[str, Any]) -> list[dict[str, Any]]:
    cast = (details.get("credits") or {}).get("cast") or []
    return [{"id": c.get("id"), "name": c.get("name"), "character": c.get("character"), "profile_path": c.get("profile_path")} for c in cast[:20]]


def _named(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"id": c.get("id"), "name": c.get("name")} for c in items if c.get("id") and c.get("name")]


# TMDB keywords worth a mention on a title page, in this order (Mastarr's): what it's based on, how it was made, what
# waits after the credits
HIGHLIGHTS = {
    "based on novel or book": "Based on a book",
    "based on true story": "Based on a true story",
    "based on comic": "Based on a comic",
    "based on play or musical": "Based on a play",
    "based on short story": "Based on a short story",
    "based on video game": "Based on a video game",
    "biography": "Biopic",
    "remake": "Remake",
    "directorial debut": "Directorial debut",
    "woman director": "Directed by a woman",
    "independent film": "Independent",
    "black and white": "Black and white",
    "silent film": "Silent film",
    "found footage": "Found footage",
    "stop motion": "Stop motion",
    "single location": "Single location",
    "non-linear timeline": "Non-linear",
    "neo-noir": "Neo-noir",
    "cult film": "Cult film",
    "anthology": "Anthology",
    "miniseries": "Miniseries",
    "duringcreditsstinger": "Mid-credits scene",
    "aftercreditsstinger": "Post-credits scene",
}


def _jobs(crew: list[dict[str, Any]], *jobs: str) -> list[dict[str, Any]]:
    """The crew in these jobs, each person once, at most three."""
    seen, out = set(), []
    for c in crew:
        if c.get("job") in jobs and c.get("id") not in seen:
            seen.add(c.get("id"))
            out.append(c)
    return out[:3]


def _premiere(raw: dict[str, Any]) -> dict[str, Any] | None:
    """A movie's first premiere (TMDB release type 1), with the festival TMDB names for it."""
    premieres = [
        {"date": (r.get("release_date") or "")[:10], "country": c.get("iso_3166_1"), "note": (r.get("note") or "").strip() or None}
        for c in (raw.get("release_dates") or {}).get("results") or []
        for r in c.get("release_dates") or []
        if r.get("type") == 1 and r.get("release_date")
    ]
    return min(premieres, key=lambda p: p["date"]) if premieres else None


def film_facts(media_type: MediaType, raw: dict[str, Any]) -> dict[str, Any]:
    """What a cinephile looks for, from the details TMDB already sent: languages, countries, the cinematographer,
    composer and editor, budget and box office, the premiere, a few telling keywords; a series' episodes and kind."""
    crew = (raw.get("credits") or {}).get("crew") or []
    keywords = (raw.get("keywords") or {}).get("keywords" if media_type == "movie" else "results") or []
    names = {(k.get("name") or "").lower() for k in keywords}
    countries = list(raw.get("origin_country") or []) or [c["iso_3166_1"] for c in raw.get("production_countries") or [] if c.get("iso_3166_1")]
    facts: dict[str, Any] = {
        "original_language": raw.get("original_language") if raw.get("original_language") not in (None, "", "xx") else None,
        "spoken_languages": [lang["iso_639_1"] for lang in raw.get("spoken_languages") or [] if lang.get("iso_639_1") and lang["iso_639_1"] != "xx"],
        "countries": countries,
        "cinematographer_people": _named(_jobs(crew, "Director of Photography")),
        "composer_people": _named(_jobs(crew, "Original Music Composer", "Music")),
        "editor_people": _named(_jobs(crew, "Editor")),
        "highlights": [label for keyword, label in HIGHLIGHTS.items() if keyword in names],
    }
    if media_type == "movie":
        facts["budget"] = raw.get("budget") or None
        facts["revenue"] = raw.get("revenue") or None
        facts["premiere"] = _premiere(raw)
    else:
        runtimes = raw.get("episode_run_time") or []
        facts["episode_count"] = raw.get("number_of_episodes") or None
        facts["series_kind"] = raw.get("type") or None
        facts["episode_runtime"] = runtimes[0] if runtimes else None
    return facts


async def details(media_type: MediaType, tmdb_id: int) -> dict[str, Any]:
    """Full details for the detail view: the stored resource plus cast and crew highlights (related titles are
    `metadata.similar`)."""
    tmdb = await service.client()
    country = await db_call(service.certification_country)
    try:
        resource, raw = await fetch(tmdb, media_type, tmdb_id, country, full=True)
    except TmdbNotFoundError:
        raise
    except TmdbError as e:
        service.note_failure(e)
        raise
    service.note_success()
    crew = (raw.get("credits") or {}).get("crew") or []
    resource["cast"] = _people(raw)
    resource["directors"] = [c["name"] for c in crew if c.get("job") == "Director"][:3]
    resource["creators"] = [c.get("name") for c in raw.get("created_by") or []][:3]
    # the same with TMDB ids, for links to their pages (Mastarr's people pages)
    resource["director_people"] = _named([c for c in crew if c.get("job") == "Director"][:3])
    resource["creator_people"] = _named((raw.get("created_by") or [])[:3])
    resource["writer_people"] = _named([c for c in crew if c.get("department") == "Writing"][:3])
    resource["companies"] = _named((raw.get("production_companies") or [])[:4])
    resource["networks"] = _named((raw.get("networks") or [])[:3])
    resource["tagline"] = raw.get("tagline") or None
    resource.update(film_facts(media_type, raw))
    # Mastarr: the title page's subtitle is its famous line, when it has one (metadata/quotes.py)
    resource["quote"] = quotes.famous_line(media_type, [resource.get("title"), resource.get("original_title")], resource.get("year") or 0)
    return resource


def stored(media_type: MediaType, tmdb_id: int) -> dict[str, Any] | None:
    with session_scope() as db:
        row = db.query(_model(media_type)).filter_by(tmdb_id=tmdb_id).one_or_none()
        return mapping.to_resource(row) if row is not None else None
