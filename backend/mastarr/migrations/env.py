from __future__ import annotations

from logging.config import fileConfig

from alembic import context

import mastarr.models  # noqa: F401  (registers tables)
from mastarr.core.config import get_env
from mastarr.db import Base, UTCDateTime, make_engine

config = context.config
if config.config_file_name is not None and config.attributes.get("configure_logger", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def _db_path() -> str:
    return config.attributes.get("db_path") or str(get_env().db_path)


def run_migrations_offline() -> None:
    context.configure(
        url=f"sqlite:///{_db_path()}",
        target_metadata=target_metadata,
        literal_binds=True,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        _run(connection)
        return
    engine = make_engine(_db_path())
    with engine.connect() as conn:
        _run(conn)
    engine.dispose()


def _render_item(type_, obj, autogen_context):  # noqa: ANN001, ANN202
    # UTCDateTime is a TypeDecorator; migrations should only see the plain column type.
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime(timezone=True)"
    return False


def _run(connection) -> None:  # noqa: ANN001
    # A batch migration rebuilds a table (copy, drop, rename). With foreign keys on, dropping the old table deletes
    # every row that cascades from it (rebuilding `series` would empty `episodes`), so they're off while migrating,
    # as SQLite's ALTER TABLE instructions say, and checked once it's done.
    sqlite = connection.dialect.name == "sqlite"
    before: set[tuple] = set()
    if sqlite:
        before = {tuple(r) for r in connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()}
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        connection.commit()
    try:
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True, render_item=_render_item
        )
        with context.begin_transaction():
            context.run_migrations()
        if sqlite:
            # only what the migration broke: a database that already had dangling rows still starts
            broken = [r for r in connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall() if tuple(r) not in before]
            if broken:
                raise RuntimeError(f"The migration left rows pointing at missing rows: {broken[:5]}")
    finally:
        if sqlite:
            connection.commit()
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
