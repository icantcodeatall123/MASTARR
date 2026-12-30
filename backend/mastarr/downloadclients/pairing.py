"""Pair a download (Mastarr's addition, the queue page): a torrent added to qBittorrent by hand, outside Mastarr's
categories, paired with a library movie before it finishes, so it's imported into that movie when it's done. Movies
only: a series' episodes are too easy to pair wrongly.

A pairing has to look right: the download's title reads as the movie (its title, original title or an alternative
title, the year no more than one off), or it carries the movie's year (give or take one) and shares a word of its title.
Anything else is refused, so a download can't be paired with a movie at random. Pairing moves the torrent into
Mastarr's movie category and records a grab for the movie (`paired`), so the queue tracks it like Mastarr's own and the
paired movie wins over whatever its title maps to.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from mastarr import history
from mastarr.decisions.movie.models import Movie
from mastarr.models import HistoryEventType
from mastarr.movies.library import MovieLibrary
from mastarr.movies.parsing import ParsingService
from mastarr.parser.common import net_regex
from mastarr.parser.movie import parser as movie_parser

log = logging.getLogger(__name__)

INDEXER = "Paired by hand"  # what the grab's history says it came from

# words too common to say two titles are the same film
_COMMON = frozenset({"the", "and", "les", "los", "las", "der", "die", "das", "del", "des", "una", "uno", "for", "with", "from", "part", "movie", "film"})
_WORD = net_regex(r"[\p{L}\p{N}]{3,}")


class PairingError(ValueError):
    pass


def _words(text: str | None) -> set[str]:
    return {w.lower() for w in _WORD.findall(text or "")} - _COMMON


def _years(movie: Movie) -> set[int]:
    years = {movie.year, movie.metadata.secondary_year or 0} - {0}
    return {y + d for y in years for d in (-1, 0, 1)}


def refusal(movie: Movie, title: str) -> str | None:
    """Why `title` (a download's name) can't be paired with `movie`, or None when it reads as that movie."""
    parsed = movie_parser.parse_movie_title(title)
    if parsed is None or not parsed.primary_movie_title:
        return "Mastarr can't read a movie title from this download"
    years = _years(movie)
    if parsed.year and years and parsed.year not in years:
        return f"This download is from {parsed.year}, and {movie.title} is from {movie.year}"
    clean = movie_parser.clean_movie_title(parsed.primary_movie_title)
    known = {movie.metadata.clean_title, movie.metadata.clean_original_title, *movie.metadata.alternative_titles} - {None, ""}
    if clean in known:
        return None
    if parsed.year and _words(parsed.primary_movie_title) & (_words(movie.title) | _words(movie.metadata.original_title)):
        return None
    return f"This download doesn't look like {movie.title} ({movie.year})"


def suggestion(db: Session, title: str) -> dict[str, Any] | None:
    """The library movie a download's title maps to, if any (what the pair dialog offers first)."""
    parsed = movie_parser.parse_movie_title(title)
    if parsed is None:
        return None
    try:
        movie, _ = ParsingService(MovieLibrary(db)).map(parsed, "", 0)
    except Exception:  # noqa: BLE001 - several movies match: nothing to suggest
        return None
    return {"id": movie.id, "title": movie.title, "year": movie.year} if movie is not None else None


def outside(db: Session, torrents: list[Any], ours: set[str]) -> list[dict[str, Any]]:
    """The client's torrents in none of Mastarr's categories and still downloading, with what their titles read as."""
    out = []
    for t in torrents:
        category = (t.category or "").strip()
        if category in ours or t.progress >= 1:
            continue
        parsed = movie_parser.parse_movie_title(t.name)
        out.append(
            {
                "download_id": t.hash.upper(),
                "title": t.name,
                "category": category or None,
                "size": t.size,
                "progress": t.progress,
                "state": t.state,
                "eta": t.eta,
                "parsed": {"title": parsed.primary_movie_title, "year": parsed.year or None} if parsed is not None else None,
                "suggestion": suggestion(db, t.name),
            }
        )
    return out


def check(db: Session, movie_id: int, title: str) -> Movie:
    """The movie to pair with, or PairingError with the reason it can't be."""
    movie = MovieLibrary(db).get(movie_id)
    if movie is None:
        raise PairingError(f"Movie {movie_id} isn't in the library")
    reason = refusal(movie, title)
    if reason is not None:
        raise PairingError(reason)
    return movie


def record(db: Session, movie: Movie, download_id: str, title: str, client: str) -> None:
    """The grab that ties the download to the movie (TrackedDownloadService reads it)."""
    history.record(
        db,
        HistoryEventType.GRABBED,
        title,
        media_type="movie",
        download_id=download_id.upper(),
        movie_id=movie.id,
        data={"indexer": INDEXER, "download_client": client, "paired": True},
    )
    log.info("Paired %s with %s (%s)", title, movie.title, movie.year)
