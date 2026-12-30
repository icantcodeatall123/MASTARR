"""Media availability (Seerr Media and Season) for Plex scans and requests.

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-22 22:41:21.161988
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0011'
down_revision: str | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('media',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('media_type', sa.String(length=8), nullable=False),
    sa.Column('tmdb_id', sa.Integer(), nullable=False),
    sa.Column('tvdb_id', sa.Integer(), nullable=True),
    sa.Column('imdb_id', sa.String(length=16), nullable=True),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('rating_key', sa.String(length=32), nullable=True),
    sa.Column('media_added_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_season_change', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_media')),
    sa.UniqueConstraint('tmdb_id', 'media_type', name=op.f('uq_media_tmdb_id'))
    )
    with op.batch_alter_table('media', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_media_imdb_id'), ['imdb_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_status'), ['status'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_tmdb_id'), ['tmdb_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_media_tvdb_id'), ['tvdb_id'], unique=False)

    op.create_table('media_seasons',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('media_id', sa.Integer(), nullable=False),
    sa.Column('season_number', sa.Integer(), nullable=False),
    sa.Column('status', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['media_id'], ['media.id'], name=op.f('fk_media_seasons_media_id_media'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_media_seasons')),
    sa.UniqueConstraint('media_id', 'season_number', name=op.f('uq_media_seasons_media_id'))
    )
    with op.batch_alter_table('media_seasons', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_media_seasons_media_id'), ['media_id'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('media_seasons', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_media_seasons_media_id'))

    op.drop_table('media_seasons')
    with op.batch_alter_table('media', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_media_tvdb_id'))
        batch_op.drop_index(batch_op.f('ix_media_tmdb_id'))
        batch_op.drop_index(batch_op.f('ix_media_status'))
        batch_op.drop_index(batch_op.f('ix_media_imdb_id'))

    op.drop_table('media')
