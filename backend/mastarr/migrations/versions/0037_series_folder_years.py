"""Series folders carry the year and TMDB's id by default ("Battlestar Galactica (2004) {tmdb-1972}"), so series of the
same name get folders of their own: installs still on the old default ("{Series Title}") move to the new one. Folders
already on disk keep their names until they're moved (the TV page's Edit, with Move files).

Revision ID: 0037
Revises: 0036
Create Date: 2026-11-02 22:30:00.000000
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0037'
down_revision: str | None = '0036'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = "{Series Title}"
NEW = "{Series TitleYear} {tmdb-{TmdbId}}"


def upgrade() -> None:
    bind = op.get_bind()
    row = bind.execute(sa.text("SELECT value FROM settings WHERE key = 'tv_naming'")).fetchone()
    if row is None:
        return  # never saved: the new default applies
    value = json.loads(row[0]) if isinstance(row[0], str) else dict(row[0] or {})
    if value.get("series_folder_format", OLD) == OLD:
        value["series_folder_format"] = NEW
        bind.execute(sa.text("UPDATE settings SET value = :value WHERE key = 'tv_naming'"), {"value": json.dumps(value)})


def downgrade() -> None:
    pass  # whether it was the old default by choice can't be told apart
