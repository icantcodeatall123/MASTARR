"""Poster assets that carry the title (Mastarr drew it, or the image came as it is): the Movies and TV pages can leave
the title out under them.

Revision ID: 0030
Revises: 0029
Create Date: 2026-10-26 00:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0030'
down_revision: str | None = '0029'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('poster_assets', schema=None) as batch_op:
        batch_op.add_column(sa.Column('titled', sa.Boolean(), server_default=sa.true(), nullable=False))


def downgrade() -> None:
    with op.batch_alter_table('poster_assets', schema=None) as batch_op:
        batch_op.drop_column('titled')
