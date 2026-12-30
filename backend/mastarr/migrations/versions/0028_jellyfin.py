"""Jellyfin: users' Jellyfin accounts (sign-in with Jellyfin) and titles' Jellyfin item ids (availability scans,
Watch on Jellyfin).

Revision ID: 0028
Revises: 0027
Create Date: 2026-10-25 19:30:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0028'
down_revision: str | None = '0027'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.add_column(sa.Column('jellyfin_user_id', sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column('jellyfin_username', sa.String(length=255), nullable=True))
        batch_op.create_unique_constraint(batch_op.f('uq_users_jellyfin_user_id'), ['jellyfin_user_id'])

    with op.batch_alter_table('media', schema=None) as batch_op:
        batch_op.add_column(sa.Column('jellyfin_id', sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table('media', schema=None) as batch_op:
        batch_op.drop_column('jellyfin_id')

    with op.batch_alter_table('users', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('uq_users_jellyfin_user_id'), type_='unique')
        batch_op.drop_column('jellyfin_username')
        batch_op.drop_column('jellyfin_user_id')
