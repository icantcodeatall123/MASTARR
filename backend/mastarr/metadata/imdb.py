"""IMDb ratings from the non-commercial dataset title.ratings.tsv.gz (spec: Metadata).

A daily task downloads the file (about 8 MB, 1.5 million titles) to the cache folder, replaces the imdb_ratings
table in one transaction with the ratings worth keeping (`import_file`), and copies the ratings onto stored
movie/series metadata through imdb_id. The file is tab-separated with a header: tconst, averageRating, numVotes
(https://developer.imdb.com/non-commercial-datasets/).
"""

from __future__ import annotations

import asyncio
import gzip
import logging
import time
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from itertools import chain
from pathlib import Path
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.config import get_env
from mastarr.core.tls import ssl_context
from mastarr.db import get_engine, utcnow

log = logging.getLogger(__name__)

DATASET_URL = "https://datasets.imdbws.com/title.ratings.tsv.gz"
HEADER = ["tconst", "averageRating", "numVotes"]
KEEP_VOTES = 1000  # ratings kept for titles at least this popular, and for every title with stored metadata
SHRINK_OVER = 32 * 1024 * 1024  # free space in the database file worth a VACUUM after an import
TIMEOUT = 120.0

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


@dataclass
class DatasetState:
    count: int | None = None
    imported_at: datetime | None = None
    duration_s: float | None = None
    running: bool = False
    last_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "count": self.count,
            "imported_at": self.imported_at.isoformat() if self.imported_at else None,
            "duration_s": self.duration_s,
            "running": self.running,
            "last_error": self.last_error,
            "source": DATASET_URL,
        }


state = DatasetState()


class ImdbDatasetError(Exception):
    pass


def _rows(path: Path) -> Iterator[tuple[str, float, int]]:
    with gzip.open(path, "rt", encoding="utf-8", newline="\n") as f:
        header = f.readline().rstrip("\r\n").split("\t")
        if header != HEADER:
            raise ImdbDatasetError(f"Unexpected header in title.ratings.tsv.gz: {header}")
        for line in f:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) != 3:
                continue
            try:
                yield parts[0], float(parts[1]), int(parts[2])
            except ValueError:
                continue


def _number(tconst: str) -> int | None:
    """tt0113277 -> 113277, when "tt" and seven digits (or more) give the same id back."""
    digits = tconst[2:]
    if tconst.startswith("tt") and digits.isdigit():
        number = int(digits)
        if f"tt{number:07d}" == tconst:
            return number
    return None


def import_file(path: Path) -> int:
    """Replace imdb_ratings with the file's ratings worth keeping and refresh the ratings on stored metadata. Returns
    how many were kept.

    Kept: titles with at least KEEP_VOTES votes (so a popular title opened for the first time has its rating), and
    every title Mastarr has metadata for. The rest of the 1.5 million, mostly episodes and titles with a handful of
    votes, made up two thirds of the database and were rewritten every day for titles nobody opens. The kept ones,
    about a tenth, are gathered compactly while the file is read, so the database is locked only for the final write.
    """
    raw = get_engine().raw_connection()
    try:
        cursor = raw.cursor()
        known = {
            imdb_id
            for (imdb_id,) in cursor.execute(
                "SELECT imdb_id FROM movie_metadata WHERE imdb_id IS NOT NULL UNION SELECT imdb_id FROM series_metadata WHERE imdb_id IS NOT NULL"
            )
        }
        numbers, ratings, votes = array("L"), array("d"), array("L")  # 24 bytes a title, not a Python tuple's ~150
        odd: list[tuple[str, float, int]] = []  # ids not in the usual form (none so far)
        read = 0
        for tconst, rating, count in _rows(path):
            read += 1
            if count < KEEP_VOTES and tconst not in known:
                continue
            number = _number(tconst)
            if number is None:
                odd.append((tconst, rating, count))
            else:
                numbers.append(number)
                ratings.append(rating)
                votes.append(count)
        if read == 0:
            raise ImdbDatasetError("title.ratings.tsv.gz had no rows")
        rows = chain(((f"tt{n:07d}", r, v) for n, r, v in zip(numbers, ratings, votes, strict=True)), odd)
        cursor.execute("BEGIN IMMEDIATE")
        try:
            cursor.execute("DELETE FROM imdb_ratings")
            cursor.executemany("INSERT INTO imdb_ratings (tconst, rating, votes) VALUES (?, ?, ?)", rows)
            for table in ("movie_metadata", "series_metadata"):
                # Joined to titles via imdb_id (spec).
                cursor.execute(
                    f"UPDATE {table} SET "  # noqa: S608 - fixed table names
                    "imdb_rating = (SELECT rating FROM imdb_ratings r WHERE r.tconst = imdb_id), "
                    "imdb_votes = (SELECT votes FROM imdb_ratings r WHERE r.tconst = imdb_id)"
                )
            cursor.execute("COMMIT")
        except BaseException:
            cursor.execute("ROLLBACK")
            raise
        _shrink(cursor)
        return len(numbers) + len(odd)
    finally:
        raw.close()


def _shrink(cursor: Any) -> None:
    """Give the database file back the space the dropped ratings left (the first import after keeping fewer frees
    about 130 MB; later ones free next to nothing and skip this). The copy VACUUM makes goes to a temporary file,
    not memory."""
    free = cursor.execute("PRAGMA freelist_count").fetchone()[0] * cursor.execute("PRAGMA page_size").fetchone()[0]
    if free < SHRINK_OVER:
        return
    cursor.execute("PRAGMA temp_store=FILE")
    try:
        cursor.execute("VACUUM")
        log.info("Gave back %d MB of database space", free // 1_000_000)
    finally:
        cursor.execute("PRAGMA temp_store=MEMORY")


def count_rows() -> int:
    raw = get_engine().raw_connection()
    try:
        return int(raw.cursor().execute("SELECT COUNT(*) FROM imdb_ratings").fetchone()[0])
    finally:
        raw.close()


async def download(url: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    client_args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": f"Mastarr/{__version__}"}, **client_args) as client:
            async with client.stream("GET", url) as response:
                if response.status_code >= 400:
                    raise ImdbDatasetError(f"Downloading the IMDb dataset returned HTTP {response.status_code}")
                with partial.open("wb") as f:
                    async for chunk in response.aiter_bytes(1 << 16):
                        f.write(chunk)
    except httpx.HTTPError as e:
        partial.unlink(missing_ok=True)
        raise ImdbDatasetError(f"Couldn't download the IMDb dataset ({type(e).__name__})") from e
    partial.replace(target)


async def refresh(url: str = DATASET_URL) -> int:
    """The "Refresh IMDb ratings" task."""
    if state.running:
        raise ImdbDatasetError("A refresh is already running")
    state.running = True
    started = time.perf_counter()
    target = get_env().cache_dir / "imdb" / "title.ratings.tsv.gz"
    try:
        await download(url, target)
        count = await asyncio.to_thread(import_file, target)
    except Exception as e:
        state.last_error = str(e) or type(e).__name__
        log.error("IMDb ratings refresh failed: %s", state.last_error)
        raise
    finally:
        state.running = False
        target.unlink(missing_ok=True)
    state.count, state.imported_at, state.duration_s, state.last_error = count, utcnow(), round(time.perf_counter() - started, 1), None
    log.info("Imported %d IMDb ratings in %.1fs", count, state.duration_s)
    return count


async def status() -> dict[str, Any]:
    if state.count is None and not state.running:
        state.count = await asyncio.to_thread(count_rows)
    return state.to_dict()


def reset() -> None:
    global state
    state = DatasetState()
