"""Similar titles (Mastarr's addition): the one row of related titles on title pages and library pages.

TMDB's own similar list matches on genres and keywords alone and is often unrelated (a 1942 western for Gattaca), so
Mastarr scores each candidate from stored metadata: TMDB recommending one for the other (either way, by rank), shared
keywords (rarer ones count more: weighted by how few library titles carry them) and shared genres, which scale the
rest so a match on genres alone hardly counts. A movie in the same collection is as similar as it gets.

Candidates are TMDB's recommendations and similar titles for this one (and the rest of a movie's collection) that you
don't have, in the library or on Plex: the row is for finding more, each with a button to get it. The library's titles
only weigh the keywords. The very similar ones come first, then the rest, most similar first.

Nothing is worked out or kept ahead: a page asks only when its Find similar button is pressed, and TMDB's lists for it
are fetched then (`TmdbClient.related`, never cached) instead of with every refresh.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from mastarr.indexers.base import db_call
from mastarr.metadata import discover, service
from mastarr.metadata.lookup import MediaType
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow

VERY_SIMILAR = 0.5  # and up: first in the row
SIMILAR = 0.1  # below this it isn't similar enough to show
MOST_VERY = 12
MOST_OTHERS = 20
RANKS = 40  # a recommendation's weight falls from 1 at the top of TMDB's list by 1/40 a place (0.525 for the 20th)


@dataclass(frozen=True)
class Features:
    tmdb_id: int
    genres: frozenset[str]
    keywords: frozenset[str]
    recommendations: tuple[int, ...]
    collection: int | None = None


def _row_features(row: MovieMetadataRow | SeriesMetadataRow) -> Features:
    return Features(row.tmdb_id, frozenset(row.genres or []), frozenset(row.keywords or []), (), getattr(row, "collection_tmdb_id", None))


def _details_features(media_type: MediaType, details: dict[str, Any]) -> Features:
    """From TMDB's full details, as `mapping` stores them."""
    keywords = (details.get("keywords") or {}).get("keywords" if media_type == "movie" else "results") or []
    return Features(
        details["id"],
        frozenset(g["name"] for g in details.get("genres") or [] if g.get("name")),
        frozenset(k["name"] for k in keywords if k.get("name")),
        tuple(r["id"] for r in (details.get("recommendations") or {}).get("results") or []),
        (details.get("belongs_to_collection") or {}).get("id"),
    )


def _recommended(a: Features, b: Features) -> float:
    """How high TMDB recommends b for a (only this title's recommendations are fetched)."""
    return 1 - a.recommendations.index(b.tmdb_id) / RANKS if b.tmdb_id in a.recommendations else 0.0


def _keywords(a: Features, b: Features, idf: dict[str, float], rarest: float) -> float:
    """Cosine of the keyword sets, each keyword weighted by its rarity."""
    if not a.keywords or not b.keywords:
        return 0.0
    weight = lambda words: sum(idf.get(k, rarest) for k in words)  # noqa: E731
    return weight(a.keywords & b.keywords) / math.sqrt(weight(a.keywords) * weight(b.keywords))


def score(a: Features, b: Features, idf: dict[str, float], rarest: float) -> float:
    """0 to 1: how similar b is to a."""
    if a.collection and a.collection == b.collection:
        return 1.0
    genres = len(a.genres & b.genres) / len(a.genres | b.genres) if a.genres and b.genres else 0.0
    return round((0.6 * _recommended(a, b) + 0.4 * min(1.0, 2.5 * _keywords(a, b, idf, rarest))) * (0.5 + 0.5 * genres), 3)


def _rarity(library: dict[int, list[str]]) -> tuple[dict[str, float], float]:
    """Inverse document frequency of each keyword in the library, and the weight of one it doesn't have."""
    counts: dict[str, int] = {}
    for keywords in library.values():
        for k in set(keywords):
            counts[k] = counts.get(k, 0) + 1
    n = len(library) + 1
    return {k: math.log(n / (c + 1)) + 1 for k, c in counts.items()}, math.log(n) + 1


def _rows(media_type: MediaType) -> tuple[type[MovieMetadataRow] | type[SeriesMetadataRow], type[MovieRow] | type[SeriesRow], Any]:
    if media_type == "movie":
        return MovieMetadataRow, MovieRow, MovieRow.movie_metadata_id
    return SeriesMetadataRow, SeriesRow, SeriesRow.series_metadata_id


def library(db: Session, media_type: MediaType) -> dict[int, list[str]]:
    """Every library title's keywords by TMDB id."""
    meta, title, link = _rows(media_type)
    return {tmdb_id: keywords or [] for tmdb_id, keywords in db.query(meta.tmdb_id, meta.keywords).join(title, link == meta.id)}


def _stored(db: Session, media_type: MediaType, tmdb_ids: list[int]) -> dict[int, Features]:
    meta = _rows(media_type)[0]
    return {r.tmdb_id: _row_features(r) for r in db.query(meta).filter(meta.tmdb_id.in_(tmdb_ids))}


async def similar(media_type: MediaType, tmdb_id: int) -> list[dict[str, Any]]:
    """The Similar row for a title: cards with `similarity` (0 to 1) and `very_similar`, in the row's order."""
    owned = await db_call(library, media_type)
    tmdb = await service.client()
    try:
        details = await tmdb.related(media_type, tmdb_id)
    except TmdbNotFoundError:
        raise
    except TmdbError as e:
        service.note_failure(e)
        raise
    this = _details_features(media_type, details)
    results = [*((details.get("recommendations") or {}).get("results") or []), *((details.get("similar") or {}).get("results") or [])]
    if this.collection:
        try:
            results += (await tmdb.collection(this.collection)).get("parts") or []
        except TmdbError:
            pass
    unique = {r["id"]: r for r in results if r.get("id") and r["id"] != tmdb_id and r["id"] not in owned}
    cards = {c["tmdb_id"]: c for c in await discover.enrich(list(unique.values()), media_type) if not c["in_library"]}
    stored = await db_call(_stored, media_type, list(cards))
    idf, rarest = _rarity(owned)

    scored: list[tuple[float, int]] = []  # (similarity, tmdb id)
    for other in cards:
        if (s := score(this, stored.get(other) or Features(other, frozenset(), frozenset(), ()), idf, rarest)) >= SIMILAR:
            scored.append((s, other))
    scored.sort(key=lambda x: -x[0])  # stable: TMDB's order breaks ties
    very = [x for x in scored if x[0] >= VERY_SIMILAR][:MOST_VERY]
    rest = [x for x in scored if x[0] < VERY_SIMILAR][:MOST_OTHERS]
    return [{**cards[i], "similarity": s, "very_similar": s >= VERY_SIMILAR} for s, i in very + rest]
