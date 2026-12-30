"""Movies keep the year of their earliest release (the secondary year) since this version, read on a refresh: library
movies without one are marked as never refreshed, so the next scheduled refresh reads it for all of them instead of
waiting months for each one's turn.

Revision ID: 0033
Revises: 0032
Create Date: 2026-10-31 17:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0033'
down_revision: str | None = '0032'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE movie_metadata SET last_info_sync = NULL"
            " WHERE secondary_year IS NULL AND id IN (SELECT movie_metadata_id FROM movies)"
        )
    )


def downgrade() -> None:
    pass  # the next refresh sets it again
