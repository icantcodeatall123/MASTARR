"""Each Plex play remembers the stream Mastarr recorded for it (Viewers > History: direct play or transcode).

Revision ID: 0036
Revises: 0035
Create Date: 2026-11-02 11:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0036'
down_revision: str | None = '0035'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('plex_plays', schema=None) as batch_op:
        batch_op.add_column(sa.Column('stream_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_plex_plays_stream_id'), ['stream_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('plex_plays', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_plex_plays_stream_id'))
        batch_op.drop_column('stream_id')
