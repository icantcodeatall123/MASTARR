"""Requests (Seerr MediaRequest and SeasonRequest) and watchlist sync bookkeeping.

Revision ID: 0012
Revises: 0011
Create Date: 2026-10-22 23:03:22.257153
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0012'
down_revision: str | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('watchlist_syncs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner', sa.String(length=64), nullable=False),
    sa.Column('synced_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('detail', sa.JSON(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_watchlist_syncs')),
    sa.UniqueConstraint('owner', name=op.f('uq_watchlist_syncs_owner'))
    )
    op.create_table('media_requests',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('media_id', sa.Integer(), nullable=False),
    sa.Column('media_type', sa.String(length=8), nullable=False),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('requested_by_id', sa.Integer(), nullable=False),
    sa.Column('modified_by_id', sa.Integer(), nullable=True),
    sa.Column('source', sa.String(length=16), nullable=False),
    sa.Column('profile_id', sa.Integer(), nullable=True),
    sa.Column('root_folder', sa.String(length=1024), nullable=True),
    sa.Column('minimum_availability', sa.String(length=16), nullable=True),
    sa.Column('series_type', sa.String(length=16), nullable=True),
    sa.Column('tags', sa.JSON(), nullable=True),
    sa.Column('ignore_quota', sa.Boolean(), nullable=False),
    sa.Column('failure', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['media_id'], ['media.id'], name=op.f('fk_media_requests_media_id_media'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['modified_by_id'], ['users.id'], name=op.f('fk_media_requests_modified_by_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['requested_by_id'], ['users.id'], name=op.f('fk_media_requests_requested_by_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_media_requests'))
    )
    with op.batch_alter_table('media_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_media_requests_created_at'), ['created_at'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_requests_media_id'), ['media_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_requests_modified_by_id'), ['modified_by_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_requests_requested_by_id'), ['requested_by_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_requests_status'), ['status'], unique=False)

    op.create_table('season_requests',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('request_id', sa.Integer(), nullable=False),
    sa.Column('season_number', sa.Integer(), nullable=False),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['request_id'], ['media_requests.id'], name=op.f('fk_season_requests_request_id_media_requests'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_season_requests'))
    )
    with op.batch_alter_table('season_requests', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_season_requests_request_id'), ['request_id'], unique=False)

    op.create_table('watchlist_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('owner', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.Integer(), nullable=True),
    sa.Column('media_type', sa.String(length=8), nullable=False),
    sa.Column('tmdb_id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=512), nullable=False),
    sa.Column('result', sa.String(length=16), nullable=False),
    sa.Column('reason', sa.String(length=64), nullable=True),
    sa.Column('request_id', sa.Integer(), nullable=True),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['request_id'], ['media_requests.id'], name=op.f('fk_watchlist_items_request_id_media_requests'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_watchlist_items_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_watchlist_items')),
    sa.UniqueConstraint('owner', 'media_type', 'tmdb_id', name=op.f('uq_watchlist_items_owner'))
    )
    with op.batch_alter_table('watchlist_items', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_watchlist_items_owner'), ['owner'], unique=False)
        batch_op.create_index(batch_op.f('ix_watchlist_items_user_id'), ['user_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('watchlist_items', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_watchlist_items_user_id'))
        batch_op.drop_index(batch_op.f('ix_watchlist_items_owner'))

    op.drop_table('watchlist_items')
    with op.batch_alter_table('season_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_season_requests_request_id'))

    op.drop_table('season_requests')
    with op.batch_alter_table('media_requests', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_media_requests_status'))
        batch_op.drop_index(batch_op.f('ix_media_requests_requested_by_id'))
        batch_op.drop_index(batch_op.f('ix_media_requests_modified_by_id'))
        batch_op.drop_index(batch_op.f('ix_media_requests_media_id'))
        batch_op.drop_index(batch_op.f('ix_media_requests_created_at'))

    op.drop_table('media_requests')
    op.drop_table('watchlist_syncs')
