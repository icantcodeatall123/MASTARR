"""Subtitle searches: when each file was last searched for a subtitle language and what was found, so the
scheduled search backs off after misses.

Revision ID: 0021
Revises: 0020
Create Date: 2026-10-25 00:21:08.658053
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0021'
down_revision: str | None = '0020'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('subtitle_searches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('file_id', sa.Integer(), nullable=False),
    sa.Column('language', sa.String(length=8), nullable=False),
    sa.Column('searches', sa.Integer(), nullable=False),
    sa.Column('last_search', sa.DateTime(timezone=True), nullable=True),
    sa.Column('result', sa.String(length=512), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subtitle_searches')),
    sa.UniqueConstraint('kind', 'file_id', 'language', name=op.f('uq_subtitle_searches_kind'))
    )
    with op.batch_alter_table('subtitle_searches', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_subtitle_searches_file_id'), ['file_id'], unique=False)



def downgrade() -> None:
    with op.batch_alter_table('subtitle_searches', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_subtitle_searches_file_id'))

    op.drop_table('subtitle_searches')
