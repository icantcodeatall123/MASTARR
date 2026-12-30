"""Poster assets put back to Plex's own artwork (Library > Posters' reset): later runs leave them alone.

Revision ID: 0027
Revises: 0026
Create Date: 2026-10-25 18:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0027'
down_revision: str | None = '0026'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('poster_assets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('plex_own', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('poster_assets', schema=None) as batch_op:
        batch_op.drop_column('plex_own')
