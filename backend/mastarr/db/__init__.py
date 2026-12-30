"""Database engine and session handling (SQLite in WAL mode)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import DateTime, MetaData, TypeDecorator, create_engine, event
from sqlalchemy.engine import Dialect, Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from mastarr.core import fastjson

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores UTC; SQLite drops tzinfo, so values are re-tagged as UTC on load."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _set_sqlite_pragmas(dbapi_connection, _record) -> None:  # noqa: ANN001
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")
    cursor.execute("PRAGMA foreign_keys=ON")
    # A writer waits this long for another one to commit. Bulk jobs keep their transactions short (disk and network
    # work happens outside them), so this is only reached when something is badly stuck.
    cursor.execute("PRAGMA busy_timeout=30000")
    # Reads come from the file mapped into memory (the operating system shares those pages between every connection),
    # so each connection's own page cache stays small: 4 MB (SQLite's default is 2). It was 32 MB, which the ten pooled
    # connections filled over days, each keeping its own copy of the same pages. Temporary sorts stay in memory.
    cursor.execute("PRAGMA cache_size=-4096")
    cursor.execute("PRAGMA mmap_size=536870912")
    cursor.execute("PRAGMA temp_store=MEMORY")
    # After a checkpoint the write-ahead log shrinks back to 16 MB instead of keeping its largest size (67 MB seen)
    cursor.execute("PRAGMA journal_size_limit=16777216")
    cursor.close()


def make_engine(db_path: Path | str) -> Engine:
    if str(db_path) == ":memory:":
        url = "sqlite://"
    else:
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{Path(db_path).as_posix()}"
    # hide_parameters: a failed statement's values (encrypted secrets, cookies) never reach the log
    # 10 pooled connections and 20 more when busy (5 and 10 by default): Discover asks for ten rows at once, and routes
    # waiting on TMDB hold theirs meanwhile
    pool = {} if url == "sqlite://" else {"pool_size": 10, "max_overflow": 20}
    # JSON columns are read through orjson (a Movies list reads tens of thousands); they're still written by json.dumps
    engine = create_engine(
        url, connect_args={"check_same_thread": False, "timeout": 30}, hide_parameters=True, json_deserializer=fastjson.loads, **pool
    )
    event.listen(engine, "connect", _set_sqlite_pragmas)
    return engine


def init_engine(db_path: Path | str) -> Engine:
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = make_engine(db_path)
    _SessionLocal = sessionmaker(bind=_engine, expire_on_commit=False)
    return _engine


def get_engine() -> Engine:
    if _engine is None:
        raise RuntimeError("Database engine not initialized")
    return _engine


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for background jobs: commits on success, rolls back on error."""
    if _SessionLocal is None:
        raise RuntimeError("Database engine not initialized")
    session = _SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency, always used as `Depends(get_db, scope="function")`: the session commits once the route has
    returned and its response is built, before the response is sent. FastAPI's default ("request") closes it after the
    response went out, so a client acting on a 2xx (the UI refetching, a fresh login's first request) could miss it."""
    with session_scope() as session:
        yield session
