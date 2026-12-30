"""The Movies and TV pages' lists, built once and kept until the library changes (Mastarr's addition).

A library of 3,000 movies and 300 series took about a second each to build, and turning the movies into 8 MB of JSON,
showing their paths as the UI does and compressing it half as long again, on every visit and after every realtime
event. Each list is now kept as the compressed JSON the UI gets, with an ETag: the browser asks whether
it still has the current one, and an unchanged list is a 304 with nothing built or sent.

A commit that wrote to a table the lists read (any table but IGNORED) starts a new generation, and the next request
builds that list again. Writes are seen through the session events (flushed objects, and bulk inserts, updates and
deletes), counted once the commit is done: a request that reads the generation after it also reads what it wrote.

A browser that has a list asks for what changed since (`changes`, `?since=<its ETag>`): the rows that differ from
the version it has, by each row's fingerprint, and the ids gone, instead of the whole list again after every change.

The lists are built ahead of time too (`start_warming`): once after Mastarr starts, and again a few seconds after the
library changes, for a list someone opened in the last half hour (at most once a minute each), so a visit seldom waits
for one.
"""

from __future__ import annotations

import gzip
import hashlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import Request, Response
from sqlalchemy import event
from sqlalchemy.orm import ORMExecuteState, Session, UOWTransaction

from mastarr.core import fastjson

Kind = Literal["movie", "tv"]

# Tables nothing in the lists comes from: writing to them (the queue, history, sessions, schedules, Plex's plays...)
# keeps the lists. Every other table, including ones added later, starts a new generation.
IGNORED = frozenset(
    {
        "achievements",
        "blocklist",
        "download_client_status",
        "download_clients",
        "grabs",
        "history",
        "imdb_ratings",
        "indexer_status",
        "indexers",
        "media_requests",
        "monitored_people",
        "nas_shares",
        "notifications",
        "plex_plays",
        "plex_streams",
        "recycle_bin",
        "release_evaluations",
        "remote_path_mappings",
        "scheduled_tasks",
        "season_requests",
        "subtitle_searches",
        "user_sessions",
        "users",
        "watchlist_items",
        "watchlist_syncs",
    }
)

TOUCHED = "mastarr_touched"  # Session.info: the tables this transaction wrote to


@dataclass(frozen=True)
class _Kept:
    day: date  # what's out at home (a movie's status) depends on the date: built again the next day
    generation: int
    etag: str
    gzipped: bytes  # what browsers get; the plain body is joined from `rows` for the rare client without gzip
    rows: dict[int, bytes]  # each row's JSON by id, in the list's order
    prints: dict[int, bytes]  # each row's fingerprint, to tell which changed since an earlier version

    @property
    def body(self) -> bytes:
        return b"[" + b",".join(self.rows.values()) + b"]"


VERSIONS = 10  # earlier versions of each list whose fingerprints are kept, to answer `changes` from
_generation = 0
_lock = threading.Lock()
_building: dict[str, threading.Lock] = {"movie": threading.Lock(), "tv": threading.Lock()}
_kept: dict[str, _Kept] = {}
_versions: dict[str, dict[str, dict[int, bytes]]] = {"movie": {}, "tv": {}}  # kind -> ETag -> fingerprints (oldest first)
_asked: dict[str, float] = {}  # when each list was last asked for (time.monotonic)
_wake = threading.Event()  # the library changed: the warmer looks again


def generation() -> int:
    return _generation


def changed() -> None:
    """Start a new generation: each list is built again the next time it's asked for."""
    global _generation
    with _lock:
        _generation += 1
    _wake.set()


def reset() -> None:
    """Tests: nothing kept (each test has a database of its own)."""
    _kept.clear()
    _asked.clear()
    for versions in _versions.values():
        versions.clear()
    for _tables, forget in _watchers:
        forget()
    changed()


def respond(kind: Kind, db: Session, request: Request, build: Callable[[Session], list[dict[str, Any]]]) -> Response:
    """The list as JSON: a 304 when the browser has it already, else the kept one (built first when the library
    changed since). One request builds a list at a time; others asking meanwhile wait for it."""
    _asked[kind] = time.monotonic()
    kept = _ensure(kind, db, build)
    headers = {"ETag": kept.etag, "Cache-Control": "no-cache"}
    if _etags(request.headers.get("if-none-match", "")) & {kept.etag}:
        return Response(status_code=304, headers=headers)
    if "gzip" in request.headers.get("accept-encoding", ""):
        return Response(kept.gzipped, media_type="application/json", headers={**headers, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
    return Response(kept.body, media_type="application/json", headers={**headers, "Vary": "Accept-Encoding"})


def changes(kind: Kind, db: Session, request: Request, build: Callable[[Session], list[dict[str, Any]]], since: str) -> Response:
    """What changed in the list since the version with ETag `since`: {"etag", "full": false, "rows": [the rows that
    are new or differ], "removed": [ids]}. {"etag", "full": true} when that version is too old to compare with (or
    from before a restart): the browser asks for the whole list."""
    _asked[kind] = time.monotonic()
    kept = _ensure(kind, db, build)
    then = _versions[kind].get(since)
    if since == kept.etag:
        rows, removed = [], []
    elif then is None:
        return Response(b'{"etag":' + fastjson.dumps(kept.etag) + b',"full":true}', media_type="application/json")
    else:
        rows = [kept.rows[i] for i, mark in kept.prints.items() if then.get(i) != mark]
        removed = [i for i in then if i not in kept.prints]
    body = b'{"etag":' + fastjson.dumps(kept.etag) + b',"full":false,"rows":[' + b",".join(rows) + b'],"removed":' + fastjson.dumps(removed) + b"}"
    return Response(body, media_type="application/json", headers={"Cache-Control": "no-store"})


def _ensure(kind: str, db: Session, build: Callable[[Session], list[dict[str, Any]]]) -> _Kept:
    kept = _current(kind)
    if kept is None:
        with _building[kind]:
            kept = _current(kind)
            if kept is None:
                # end the read transaction first: the build reads everything committed up to this generation
                db.commit()
                at = _generation
                kept = _make(at, build(db))
                _kept[kind] = kept
                versions = _versions[kind]
                versions.pop(kept.etag, None)
                versions[kept.etag] = kept.prints
                while len(versions) > VERSIONS:
                    versions.pop(next(iter(versions)))
    return kept


def _current(kind: str) -> _Kept | None:
    kept = _kept.get(kind)
    return kept if kept is not None and kept.generation == _generation and kept.day == _today() else None


def _today() -> date:
    return datetime.now(UTC).date()


def _make(at: int, rows: list[dict[str, Any]]) -> _Kept:
    from mastarr import pathview

    # paths as the UI shows them now, so pathview's middleware finds nothing left to rewrite. The rows are plain JSON
    # values already (a few dates aside): written as they are, far faster than through jsonable_encoder.
    parts = {row["id"]: fastjson.dumps(row, default=_plain) for row in pathview.outgoing(rows)}
    body = b"[" + b",".join(parts.values()) + b"]"
    etag = '"' + hashlib.blake2b(body, digest_size=16).hexdigest() + '"'
    prints = {i: hashlib.blake2b(part, digest_size=12).digest() for i, part in parts.items()}
    # level 3: half the time of 6 for an eighth more bytes (8 MB of movies: 1.7 MB instead of 1.5)
    return _Kept(_today(), at, etag, gzip.compress(body, compresslevel=3), parts, prints)


def _plain(value: Any) -> Any:
    """What json.dumps can't write itself, as jsonable_encoder writes it."""
    from enum import Enum

    from pydantic import BaseModel

    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, set | frozenset):
        return list(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(f"{type(value).__name__} isn't JSON")


def _etags(header: str) -> set[str]:
    return {tag.strip().removeprefix("W/") for tag in header.split(",") if tag.strip()}


# -- which commits change the lists ---------------------------------------------------------------------------------


def _touched(session: Session) -> set[str]:
    return session.info.setdefault(TOUCHED, set())


@event.listens_for(Session, "after_flush")
def _flushed(session: Session, _context: UOWTransaction) -> None:
    # still the flush's new, changed and deleted objects at this point
    for obj in (*session.new, *session.dirty, *session.deleted):
        table = getattr(obj, "__tablename__", None)
        if table:
            _touched(session).add(table)


@event.listens_for(Session, "do_orm_execute")
def _bulk(state: ORMExecuteState) -> None:
    if not (state.is_insert or state.is_update or state.is_delete):
        return
    tables = {m.local_table.name for m in state.all_mappers}
    table = getattr(state.statement, "table", None)
    if table is not None and hasattr(table, "name"):
        tables.add(table.name)
    _touched(state.session).update(tables or {"?"})


_watchers: list[tuple[frozenset[str], Callable[[], None]]] = []


def watch(tables: frozenset[str], forget: Callable[[], None]) -> None:
    """Call `forget` after any commit that wrote to one of `tables`, and on `reset` (what another module keeps built
    from them, such as the compiled custom formats, is built again on next use)."""
    _watchers.append((tables, forget))


@event.listens_for(Session, "after_commit")
def _committed(session: Session) -> None:
    touched = session.info.pop(TOUCHED, None)
    if touched:
        for tables, forget in _watchers:
            if touched & tables:
                forget()
    if touched and not touched <= IGNORED:
        changed()


@event.listens_for(Session, "after_rollback")
def _rolled_back(session: Session) -> None:
    session.info.pop(TOUCHED, None)


# -- building ahead -------------------------------------------------------------------------------------------------

WARM_START = 5.0  # seconds after Mastarr starts
WARM_QUIET = 3.0  # seconds without another change before building again (an import writes several times)
WARM_EVERY = 60.0  # each list at most this often
WARM_FOR = 1800.0  # only lists someone asked for this recently
_stop = threading.Event()


def start_warming(builders: dict[Kind, Callable[[Session], list[dict[str, Any]]]]) -> None:
    """Build the lists in the background: right after starting, then after the library changes (see the module's
    docstring)."""
    _stop.clear()
    threading.Thread(target=_warm, args=(builders,), name="library-cache", daemon=True).start()


def stop_warming() -> None:
    _stop.set()
    _wake.set()


def _warm(builders: dict[Kind, Callable[[Session], list[dict[str, Any]]]]) -> None:
    import logging

    from mastarr.db import session_scope

    log = logging.getLogger(__name__)
    built: dict[str, float] = {}

    def build(kinds: list[Kind]) -> None:
        for kind in kinds:
            if _stop.is_set():
                return
            try:
                with session_scope() as db:
                    _ensure(kind, db, builders[kind])
                built[kind] = time.monotonic()
            except Exception:  # the next visit builds it as before
                log.exception("Couldn't build the %s list ahead", kind)

    if _stop.wait(WARM_START):
        return
    _wake.clear()
    build(list(builders))
    while not _stop.is_set():
        _wake.wait()
        while _wake.is_set() and not _stop.is_set():  # wait for the changes to settle
            _wake.clear()
            _stop.wait(WARM_QUIET)
        now = time.monotonic()
        # an out-of-date list nobody has opened lately isn't built again; let it go rather than hold it until then
        for k in builders:
            if _current(k) is None and now - _asked.get(k, -WARM_FOR) >= WARM_FOR:
                _kept.pop(k, None)
        due = [k for k in builders if _current(k) is None and now - _asked.get(k, -WARM_FOR) < WARM_FOR]
        late = [k for k in due if now - built.get(k, -WARM_EVERY) < WARM_EVERY]
        if late:  # built a moment ago: look again once the minute is up
            _stop.wait(WARM_EVERY - min(now - built[k] for k in late))
            _wake.set()
            continue
        build(due)
