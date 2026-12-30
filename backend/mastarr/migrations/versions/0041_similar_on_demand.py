"""Similar is worked out when its button is pressed, from TMDB's lists fetched then: titles no longer keep TMDB's
recommendations (`movie_metadata.recommendations`, `series_metadata.recommendations`).

Revision ID: 0041
Revises: 0040
Create Date: 2026-11-12 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0041'
down_revision: str | None = '0040'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table in ('movie_metadata', 'series_metadata'):
        with op.batch_alter_table(table) as batch_op:
            batch_op.drop_column('recommendations')


def downgrade() -> None:
    for table in ('movie_metadata', 'series_metadata'):
        with op.batch_alter_table(table) as batch_op:
            batch_op.add_column(sa.Column('recommendations', sa.JSON(), nullable=False, server_default='[]'))
