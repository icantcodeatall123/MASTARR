"""Updating Mastarr keeps your data: the database is upgraded in place, and copied first so an update can be undone."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from alembic import command
from alembic.script import ScriptDirectory

from mastarr.db import migrate


def labels(db: Path) -> list[str]:
    with closing(sqlite3.connect(db)) as conn:
        return [label for (label,) in conn.execute("SELECT label FROM tags ORDER BY label")]


def revision(db: Path) -> str:
    return migrate.current_revision(db) or ""


def test_an_update_keeps_the_data_and_copies_the_database_first(tmp_path: Path) -> None:
    db, backups = tmp_path / "mastarr.db", tmp_path / "backups"
    head = ScriptDirectory.from_config(migrate.alembic_config(db)).get_current_head()

    # A database from an older Mastarr, with something in it.
    command.upgrade(migrate.alembic_config(db), "0011")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("INSERT INTO tags (label) VALUES ('kids')")
        conn.commit()

    migrate.upgrade_to_head(db, backups)
    assert revision(db) == head and labels(db) == ["kids"]
    [copy] = backups.glob("mastarr_before_upgrade_*_from_0011.db")
    assert revision(copy) == "0011" and labels(copy) == ["kids"]

    # Starting the same version again changes nothing, so no new copy.
    migrate.upgrade_to_head(db, backups)
    assert len(list(backups.glob("mastarr_before_upgrade_*.db"))) == 1


def test_a_new_database_needs_no_copy(tmp_path: Path) -> None:
    migrate.upgrade_to_head(tmp_path / "mastarr.db", tmp_path / "backups")
    assert not (tmp_path / "backups").exists()


def test_old_copies_are_trimmed(tmp_path: Path) -> None:
    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "head")
    backups = tmp_path / "backups"
    backups.mkdir()
    for day in range(1, 8):
        (backups / f"mastarr_before_upgrade_2026.01.0{day}_00.00.00_from_0001.db").write_bytes(b"")
    migrate.backup_before_upgrade(db, backups, "0012")
    kept = sorted(p.name for p in backups.glob("mastarr_before_upgrade_*.db"))
    assert len(kept) == migrate.PRE_UPGRADE_BACKUPS_TO_KEEP and "2026.01.01" not in kept[0]


def test_copies_leave_out_the_imdb_ratings(tmp_path: Path) -> None:
    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "head")
    with closing(sqlite3.connect(db)) as conn:
        conn.executemany("INSERT INTO imdb_ratings (tconst, rating, votes) VALUES (?, 7.5, 100)", [(f"tt{i:07d}",) for i in range(5000)])
        conn.execute("INSERT INTO tags (label) VALUES ('kept')")
        conn.commit()
    copy = tmp_path / "copy.db"
    migrate.copy_database(db, copy)
    with closing(sqlite3.connect(copy)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM imdb_ratings").fetchone() == (0,)
        assert conn.execute("SELECT label FROM tags").fetchall() == [("kept",)]
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM imdb_ratings").fetchone() == (5000,)


def _insert(conn: sqlite3.Connection, table: str, **values: object) -> int:
    """A row with every required column filled in (enough for a migration to carry it over)."""
    dummy = {"INTEGER": 1, "BIGINT": 1, "FLOAT": 0.0, "BOOLEAN": 0, "JSON": "[]", "DATETIME": "2020-01-01 00:00:00.000000"}
    row = dict(values)
    for _, name, kind, notnull, default, pk in conn.execute(f"PRAGMA table_info({table})"):
        if notnull and default is None and not pk and name not in row:
            row[name] = dummy.get(kind.split("(")[0].upper(), "x")
    cursor = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
    return int(cursor.lastrowid or 0)


def test_rebuilding_a_table_keeps_the_rows_that_point_at_it(tmp_path: Path) -> None:
    """0017 rebuilds `series` and `movies` (SQLite can't change a column in place). With foreign keys on, dropping the
    old table would delete every episode with it."""
    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "0016")
    with closing(sqlite3.connect(db)) as conn:
        profile = _insert(conn, "quality_profiles", name="Any", media_type="tv")
        meta = _insert(conn, "series_metadata", tmdb_id=1396, title="Breaking Bad")
        series = _insert(conn, "series", series_metadata_id=meta, quality_profile_id=profile, path="/tv/Breaking Bad")
        for n in range(1, 4):
            _insert(conn, "episodes", series_id=series, season_number=1, episode_number=n)
        conn.commit()
    migrate.upgrade_to_head(db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM episodes").fetchone()[0] == 3
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_rows_that_already_pointed_nowhere_dont_stop_an_update(tmp_path: Path) -> None:
    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "0016")
    with closing(sqlite3.connect(db)) as conn:  # foreign keys are off on a plain connection
        _insert(conn, "episodes", series_id=999, season_number=1, episode_number=1)
        conn.commit()
    migrate.upgrade_to_head(db)
    assert revision(db) == ScriptDirectory.from_config(migrate.alembic_config(db)).get_current_head()


def test_an_existing_install_keeps_its_portal_defaults_and_a_new_one_gets_neutral_ones(tmp_path: Path) -> None:
    import json

    old, new = tmp_path / "old.db", tmp_path / "new.db"
    command.upgrade(migrate.alembic_config(old), "0028")
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("INSERT INTO users (user_type, username, permissions, content_rules_apply_manual, created_at, updated_at) VALUES ('local', 'admin', 2, 0, '2026-01-01', '2026-01-01')")
        conn.commit()
    command.upgrade(migrate.alembic_config(old), "head")
    command.upgrade(migrate.alembic_config(new), "head")
    with closing(sqlite3.connect(old)) as conn:
        kept = json.loads(conn.execute("SELECT value FROM settings WHERE key = 'portal'").fetchone()[0])
    assert kept == {"name": "Requests", "frame_ancestors": ["https://example.com", "https://*.example.com"]}
    with closing(sqlite3.connect(new)) as conn:
        assert conn.execute("SELECT value FROM settings WHERE key = 'portal'").fetchone() is None


def test_rar_releases_stop_being_deleted_where_the_old_default_kept_it_on(tmp_path: Path) -> None:
    import json

    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "0030")
    with closing(sqlite3.connect(db)) as conn:
        tools = {"rar_guard": True, "auto_remove_stalled": True, "stalled_minutes": 45}
        conn.execute("INSERT INTO settings (key, value, updated_at) VALUES ('torrent_tools', ?, '2026-01-01')", (json.dumps(tools),))
        conn.commit()
    command.upgrade(migrate.alembic_config(db), "head")
    with closing(sqlite3.connect(db)) as conn:
        kept = json.loads(conn.execute("SELECT value FROM settings WHERE key = 'torrent_tools'").fetchone()[0])
    assert kept == {"rar_guard": False, "auto_remove_stalled": True, "stalled_minutes": 45}  # the rest as it was


def test_library_movies_without_a_premiere_year_are_refreshed_next(tmp_path: Path) -> None:
    """0033: the secondary year is read on a refresh, so library movies without one are marked as never refreshed."""
    db = tmp_path / "mastarr.db"
    command.upgrade(migrate.alembic_config(db), "0032")
    synced = "2026-10-30 09:00:00.000000"
    with closing(sqlite3.connect(db)) as conn:
        profile = _insert(conn, "quality_profiles", name="Any", media_type="movie")
        starve = _insert(conn, "movie_metadata", tmdb_id=1, title="Starve Acre", year=2024, last_info_sync=synced)
        freaks = _insert(conn, "movie_metadata", tmdb_id=2, title="Freaks", year=2019, secondary_year=2018, last_info_sync=synced)
        _insert(conn, "movie_metadata", tmdb_id=3, title="Not in the library", year=2020, last_info_sync=synced)
        for n, meta in enumerate((starve, freaks)):
            _insert(conn, "movies", movie_metadata_id=meta, quality_profile_id=profile, path=f"/movies/{n}")
        conn.commit()
    command.upgrade(migrate.alembic_config(db), "head")
    with closing(sqlite3.connect(db)) as conn:
        synced_at = dict(conn.execute("SELECT title, last_info_sync FROM movie_metadata").fetchall())
    assert synced_at == {"Starve Acre": None, "Freaks": synced, "Not in the library": synced}
