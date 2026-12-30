"""Titles keep the languages spoken in them (TMDB's), for the import's audio check (Settings > Media Management >
Foreign titles' audio), filled in for the library by the "complete_details" task. Releases blocklisted by the old
check, which only knew TMDB's original language (often wrong: The Zone of Interest is "en"), come off the blocklist.

Revision ID: 0034
Revises: 0033
Create Date: 2026-11-01 14:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0034'
down_revision: str | None = '0033'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ('movie_metadata', 'series_metadata'):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.add_column(sa.Column('spoken_languages', sa.JSON(), nullable=True))
    op.get_bind().execute(sa.text("DELETE FROM blocklist WHERE message LIKE '%No % audio (it has %'"))


def downgrade() -> None:
    for table in ('series_metadata', 'movie_metadata'):
        with op.batch_alter_table(table, schema=None) as batch_op:
            batch_op.drop_column('spoken_languages')
