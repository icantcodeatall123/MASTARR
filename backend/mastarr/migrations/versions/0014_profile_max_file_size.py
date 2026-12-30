"""A quality profile's maximum file size (Mastarr), so a profile can cap what it grabs whatever the quality.

Revision ID: 0014
Revises: 0013
Create Date: 2026-10-23 23:40:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0014'
down_revision: str | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('quality_profiles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('max_file_size', sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('quality_profiles', schema=None) as batch_op:
        batch_op.drop_column('max_file_size')
