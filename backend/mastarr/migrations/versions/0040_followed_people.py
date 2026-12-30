"""People and studios can be followed without being monitored: Mastarr tells you what they have newly out instead of
adding it (`monitored_people.notified_titles`, what you've been told about; NULL until the first check).

Revision ID: 0040
Revises: 0039
Create Date: 2026-11-11 13:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0040'
down_revision: str | None = '0039'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('monitored_people') as batch_op:
        batch_op.add_column(sa.Column('notified_titles', sa.JSON(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('monitored_people') as batch_op:
        batch_op.drop_column('notified_titles')
