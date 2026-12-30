"""Where a title was made (TMDB origin_country), for Discover's domestic filter.

Revision ID: 0013
Revises: 0012
Create Date: 2026-10-23 20:06:27.120657
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0013'
down_revision: str | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('movie_metadata', schema=None) as batch_op:
        batch_op.add_column(sa.Column('origin_countries', sa.JSON(), nullable=True))

    with op.batch_alter_table('series_metadata', schema=None) as batch_op:
        batch_op.add_column(sa.Column('origin_countries', sa.JSON(), nullable=True))



def downgrade() -> None:
    with op.batch_alter_table('series_metadata', schema=None) as batch_op:
        batch_op.drop_column('origin_countries')

    with op.batch_alter_table('movie_metadata', schema=None) as batch_op:
        batch_op.drop_column('origin_countries')

