"""A missing movie counts the searches that found nothing for it (`movies.missing_searches`), so one released before
this year can be removed after Settings > Indexers' "Remove missing movies after (searches)" (`mastarr.missing`).

Revision ID: 0042
Revises: 0041
Create Date: 2026-12-05 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0042'
down_revision: str | None = '0041'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('movies') as batch_op:
        batch_op.add_column(sa.Column('missing_searches', sa.Integer(), nullable=False, server_default='0'))


def downgrade() -> None:
    with op.batch_alter_table('movies') as batch_op:
        batch_op.drop_column('missing_searches')
