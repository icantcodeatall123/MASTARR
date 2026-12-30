"""Episode air times (TVmaze) for the calendar.

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-22 22:23:03.534024
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('episodes', schema=None) as batch_op:
        batch_op.add_column(sa.Column('air_date_utc', sa.DateTime(timezone=True), nullable=True))
        batch_op.create_index(batch_op.f('ix_episodes_air_date_utc'), ['air_date_utc'], unique=False)

    with op.batch_alter_table('series_metadata', schema=None) as batch_op:
        batch_op.add_column(sa.Column('tvmaze_id', sa.Integer(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('series_metadata', schema=None) as batch_op:
        batch_op.drop_column('tvmaze_id')

    with op.batch_alter_table('episodes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_episodes_air_date_utc'))
        batch_op.drop_column('air_date_utc')
