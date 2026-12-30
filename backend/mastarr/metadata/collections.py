"""Movie collections (Mastarr's addition, after Radarr's Collections page): the collections your movies belong to, and
the best-rated ones you haven't started, each with its movies and which of them are in the library.

The page lists your collections straight from the database (movie_metadata.collection_tmdb_id). What TMDB knows about
each one (poster, its movies) is fetched in the background and kept for 12 hours; `collections.updated` goes out over
SSE when more is known. Popular collections are those of the most-voted films and this week's trending ones. Monitored
collections (`mastarr.movies.collections`) are listed with your library's even before they've added a movie.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import Tmdb, TmdbError, TmdbNotFoundError
from mastarr.models import MovieCollectionRow, MovieMetadataRow, MovieRow
from mastarr.realtime import broker

log = logging.getLogger(__name__)

CACHE_TTL = 12 * 3600.0
RETRY_AFTER = 300.0  # after TMDB failed, ask again this much later
FETCH_CONCURRENCY = 8
# Collections worth starting: the collections of the most-voted films and the best-rated well-known ones, ranked by how
# good their films are (TMDB's ratings, weighted by votes and pulled toward the middle when few voted), the weak left out.
POPULAR_PAGES = 10  # most-voted films, 20 a page
TOP_RATED_PAGES = 5  # the best rated among films with at least TOP_RATED_VOTES votes
TOP_RATED_VOTES = 3000
POPULAR_LIMIT = 30
MIN_VOTES = 1500  # votes a collection needs before its own average outweighs the middle
MIDDLE = 6.0
GOOD = 6.8  # the weighted rating a collection needs to be suggested

_summaries: dict[int, tuple[float, dict[str, Any] | None]] = {}  # collection id -> (fetched at, summary or None: gone)
_failed: dict[int, float] = {}  # collection id -> when TMDB last failed for it
_filling: set[int] = set()
_popular: tuple[float, list[int]] | None = None  # (worked out at, collection ids, most popular first)
_popular_running = False
_error: str | None = None  # why TMDB couldn't be asked, for the page
_tasks: set[asyncio.Task[Any]] = set()


def reset() -> None:
    """Tests."""
    global _popular, _popular_running, _error
    _summaries.clear()
    _failed.clear()
    _filling.clear()
    _popular, _popular_running, _error = None, False, None


def _cached(collection_id: int) -> tuple[bool, dict[str, Any] | None]:
    entry = _summaries.get(collection_id)
    if entry is None or time.monotonic() - entry[0] > CACHE_TTL:
        return False, None
    return True, entry[1]


def _summary(data: dict[str, Any]) -> dict[str, Any]:
    parts = sorted(data.get("parts") or [], key=lambda p: p.get("release_date") or "9999")
    return {
        "tmdb_id": data["id"],
        "title": data.get("name") or "",
        "overview": data.get("overview") or None,
        "poster_path": data.get("poster_path"),
        "backdrop_path": data.get("backdrop_path"),
        "parts": [
            {
                "tmdb_id": p["id"],
                "title": p.get("title") or p.get("original_title") or "",
                "year": int(p["release_date"][:4]) if (p.get("release_date") or "")[:4].isdigit() else 0,
                "release_date": p.get("release_date") or None,
                "poster_path": p.get("poster_path"),
                "overview": p.get("overview") or None,
                "vote_average": p.get("vote_average") or 0,
                "vote_count": p.get("vote_count") or 0,
            }
            for p in parts
            if p.get("id")
        ],
    }


async def summary(tmdb: Tmdb, collection_id: int) -> dict[str, Any] | None:
    """The collection and its movies in release order, None when TMDB doesn't know it. Raises TmdbError."""
    known, value = _cached(collection_id)
    if known:
        return value
    try:
        value = _summary(await tmdb.collection(collection_id))
    except TmdbNotFoundError:
        value = None
    _summaries[collection_id] = (time.monotonic(), value)
    _failed.pop(collection_id, None)
    return value


def _spawn(coro: Any) -> None:
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def _fill(ids: list[int]) -> None:
    """Fetch what TMDB knows about these collections, then tell open pages."""
    global _error
    try:
        tmdb = await metadata_service.client()
        semaphore = asyncio.Semaphore(FETCH_CONCURRENCY)
        failures: list[str] = []

        async def one(collection_id: int) -> None:
            async with semaphore:
                try:
                    await summary(tmdb, collection_id)
                except TmdbError as e:
                    log.debug("Collection %s: %s", collection_id, e)
                    _failed[collection_id] = time.monotonic()
                    failures.append(str(e))

        await asyncio.gather(*(one(i) for i in ids))
        if ids:
            _error = failures[0] if len(failures) == len(ids) else None
    except Exception as e:  # noqa: BLE001 - a background job: the page says what went wrong
        log.warning("Couldn't load collections from TMDB: %s", e)
        _error = str(e)
        _failed.update(dict.fromkeys(ids, time.monotonic()))
    finally:
        _filling.difference_update(ids)
    broker.publish("collections.updated", {}, audience="admin")


def quality(value: dict[str, Any]) -> float | None:
    """How good a collection's films are: their TMDB ratings averaged by votes, pulled toward the middle while few have
    voted; None with fewer than two rated films out."""
    rated = [p for p in value["parts"] if released(p["release_date"]) and p.get("vote_count")]
    if len(rated) < 2:
        return None
    votes = sum(p["vote_count"] for p in rated)
    mean = sum(p["vote_average"] * p["vote_count"] for p in rated) / votes
    return (votes * mean + MIN_VOTES * MIDDLE) / (votes + MIN_VOTES)


async def _compute_popular() -> None:
    """Collections worth starting: those of the most-voted films and the best-rated well-known ones, the best first."""
    global _popular, _popular_running, _error
    try:
        tmdb = await metadata_service.client()
        pages = [tmdb.discover("movie", page, sort_by="vote_count.desc") for page in range(1, POPULAR_PAGES + 1)]
        pages += [tmdb.discover("movie", page, sort_by="vote_average.desc", **{"vote_count.gte": TOP_RATED_VOTES}) for page in range(1, TOP_RATED_PAGES + 1)]
        results = await asyncio.gather(*pages, return_exceptions=True)
        if all(isinstance(r, BaseException) for r in results):
            raise results[0]  # type: ignore[misc]
        movie_ids: list[int] = []
        for data in results:
            if not isinstance(data, BaseException):
                movie_ids += [int(r["id"]) for r in data.get("results") or [] if r.get("id") and int(r["id"]) not in movie_ids]

        def known(db: Session) -> dict[int, int | None]:
            rows = db.query(MovieMetadataRow.tmdb_id, MovieMetadataRow.collection_tmdb_id).filter(MovieMetadataRow.tmdb_id.in_(movie_ids))
            return {tmdb_id: collection for tmdb_id, collection in rows}

        stored = await db_call(known)  # stored metadata always comes from details, so it knows the collection
        country = await db_call(metadata_service.certification_country)
        semaphore = asyncio.Semaphore(FETCH_CONCURRENCY)

        async def collection_of(movie_id: int) -> int | None:
            if movie_id in stored:
                return stored[movie_id]
            async with semaphore:
                try:
                    resource, _ = await lookup.fetch(tmdb, "movie", movie_id, country)
                except TmdbError:
                    return None
            return (resource.get("collection") or {}).get("tmdb_id")

        found: list[int] = []
        for collection in await asyncio.gather(*(collection_of(m) for m in movie_ids)):
            if collection and collection not in found:
                found.append(int(collection))
        await _fill([i for i in found if not _cached(i)[0] and i not in _filling])
        scored = [(score, i) for i in found if (value := _cached(i)[1]) and (score := quality(value)) is not None and score >= GOOD]
        _popular = (time.monotonic(), [i for _, i in sorted(scored, key=lambda s: -s[0])])
        broker.publish("collections.updated", {}, audience="admin")
    except Exception as e:  # noqa: BLE001 - a background job: the page says what went wrong
        log.warning("Couldn't find popular collections: %s", e)
        _error = str(e)
        _popular = (time.monotonic() - CACHE_TTL + RETRY_AFTER, [])  # asked again after RETRY_AFTER
        broker.publish("collections.updated", {}, audience="admin")
    finally:
        _popular_running = False


def library_status(db: Session, tmdb_ids: list[int]) -> dict[int, dict[str, Any]]:
    """tmdb id -> the library movie (id, has a file, monitored) for the ones in the library."""
    rows = (
        db.query(MovieMetadataRow.tmdb_id, MovieRow.id, MovieRow.movie_file_id, MovieRow.monitored)
        .join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieMetadataRow.tmdb_id.in_(tmdb_ids))
    )
    return {tmdb_id: {"movie_id": movie_id, "has_file": file_id > 0, "monitored": monitored} for tmdb_id, movie_id, file_id, monitored in rows}


def _library_groups(db: Session) -> list[dict[str, Any]]:
    """The collections of the movies in the library, from the database: id, title, how many you have, a poster, and
    whether it's monitored; monitored collections you have none of yet come too."""
    rows = (
        db.query(MovieMetadataRow.collection_tmdb_id, MovieMetadataRow.collection_title, MovieMetadataRow.poster_path)
        .join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieMetadataRow.collection_tmdb_id.is_not(None))
        .order_by(MovieMetadataRow.year)
        .all()
    )
    groups: dict[int, dict[str, Any]] = {}
    for collection_id, title, poster in rows:
        group = groups.setdefault(collection_id, {"tmdb_id": collection_id, "title": title or "", "owned": 0, "poster_path": poster})
        group["owned"] += 1
    for row in db.query(MovieCollectionRow):
        group = groups.setdefault(row.tmdb_id, {"tmdb_id": row.tmdb_id, "title": row.title, "owned": 0, "poster_path": None})
        group["monitored"], group["excluded"] = row.monitored, set(row.excluded or [])
    return list(groups.values())


def released(release_date: str | None) -> bool:
    return bool(release_date) and release_date[:10] <= datetime.now(UTC).date().isoformat()  # type: ignore[index]


def _card(value: dict[str, Any], status: dict[int, dict[str, Any]], fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    parts = value["parts"]
    excluded = (fallback or {}).get("excluded") or set()  # removed from a monitored collection: not "to add"
    return {
        "tmdb_id": value["tmdb_id"],
        "title": value["title"] or (fallback or {}).get("title", ""),
        "poster_path": value["poster_path"] or (fallback or {}).get("poster_path"),
        "total": len(parts),
        "in_library": sum(1 for p in parts if p["tmdb_id"] in status),
        "missing": sum(1 for p in parts if p["tmdb_id"] not in status and p["tmdb_id"] not in excluded and released(p["release_date"])),  # out, not in the library
        "monitored": bool((fallback or {}).get("monitored")),
    }


async def overview() -> dict[str, Any]:
    """The Collections page: your collections and popular ones, as far as they're known; the rest is on its way."""
    global _popular_running
    groups = await db_call(_library_groups)
    library_ids = [g["tmdb_id"] for g in groups]
    now = time.monotonic()
    popular_ids = _popular[1] if _popular is not None and now - _popular[0] <= CACHE_TTL else None
    wanted = [i for i in dict.fromkeys(library_ids + (popular_ids or [])) if not _cached(i)[0] and i not in _filling and now - _failed.get(i, -RETRY_AFTER) >= RETRY_AFTER]
    if wanted:
        _filling.update(wanted)
        _spawn(_fill(wanted))
    if popular_ids is None and not _popular_running:
        _popular_running = True
        _spawn(_compute_popular())

    summaries = {i: _cached(i)[1] for i in set(library_ids + (popular_ids or []))}
    part_ids = [p["tmdb_id"] for s in summaries.values() if s for p in s["parts"]]
    status = await db_call(lambda db: library_status(db, part_ids)) if part_ids else {}

    library = []
    for group in groups:
        value = summaries.get(group["tmdb_id"])
        if value:
            library.append({**_card(value, status, group), "loading": False})
        else:  # not known yet (on its way, or TMDB couldn't say): what the library knows
            library.append(
                {
                    "tmdb_id": group["tmdb_id"],
                    "title": group["title"],
                    "poster_path": group["poster_path"],
                    "total": None,
                    "in_library": group["owned"],
                    "missing": None,
                    "monitored": bool(group.get("monitored")),
                    "loading": group["tmdb_id"] in _filling,
                }
            )
    library.sort(key=lambda c: (-(c["missing"] or 0), c["title"].casefold()))
    popular = None
    if popular_ids is not None:  # the ones you have none of; the rest are in the library list
        owned = set(library_ids)  # monitored ones are listed with the library's
        popular = [_card(v, status) for i in popular_ids if i not in owned and (v := summaries.get(i))][:POPULAR_LIMIT]
    return {"library": library, "popular": popular, "loading": bool(_filling) or _popular_running, "error": _error}


async def detail(collection_id: int) -> dict[str, Any] | None:
    """One collection: its movies in release order, whether each is out, its library movie if there is one, and what
    the collection is set to (monitored, the options its movies are added with; None when never set up)."""
    from mastarr.movies.collections import resource

    tmdb = await metadata_service.client()
    value = await summary(tmdb, collection_id)
    if value is None:
        return None

    def load(db: Session) -> tuple[dict[int, dict[str, Any]], dict[str, Any] | None]:
        row = db.query(MovieCollectionRow).filter_by(tmdb_id=collection_id).one_or_none()
        return library_status(db, [p["tmdb_id"] for p in value["parts"]]), resource(row)

    status, settings = await db_call(load)
    excluded = set(settings["excluded"]) if settings else set()
    card = _card(value, status, {"monitored": bool(settings and settings["monitored"]), "excluded": excluded})
    parts = [{**p, "released": released(p["release_date"]), "library": status.get(p["tmdb_id"]), "excluded": p["tmdb_id"] in excluded} for p in value["parts"]]
    return {**value, "parts": parts, "total": card["total"], "in_library": card["in_library"], "missing": card["missing"], "settings": settings}
