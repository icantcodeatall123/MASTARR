"""Folder moves can wait for a late-night slot (Settings > Media Management > Late-night folder moves), and moves that
failed because a file was in use try again then.

Revision ID: 0038
Revises: 0037
Create Date: 2026-11-02 23:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0038'
down_revision: str | None = '0037'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'scheduled_moves',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('media_type', sa.String(length=8), nullable=False),
        sa.Column('title_id', sa.Integer(), nullable=False),
        sa.Column('source', sa.String(length=2048), nullable=False),
        sa.Column('destination', sa.String(length=2048), nullable=False),
        sa.Column('run_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False),
        sa.Column('created', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('scheduled_moves', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_scheduled_moves_run_at'), ['run_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_scheduled_moves_title_id'), ['title_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('scheduled_moves', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_scheduled_moves_title_id'))
        batch_op.drop_index(batch_op.f('ix_scheduled_moves_run_at'))
    op.drop_table('scheduled_moves')
