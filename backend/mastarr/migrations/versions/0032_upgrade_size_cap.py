"""A movie or episode whose every better release is over a size limit counts as at its cutoff (`upgrades.capped`):
when that was found, and the size limits it was found under.

Revision ID: 0032
Revises: 0031
Create Date: 2026-10-26 18:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0032'
down_revision: str | None = '0031'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('upgrade_searches', schema=None) as batch_op:
        batch_op.add_column(sa.Column('capped_at', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('capped_key', sa.String(length=64), nullable=False, server_default=''))


def downgrade() -> None:
    with op.batch_alter_table('upgrade_searches', schema=None) as batch_op:
        batch_op.drop_column('capped_key')
        batch_op.drop_column('capped_at')
