"""Monitored people and studios (after Radarr's TMDb Person and TMDb Company import lists): whose titles are added
as they come out, what with, and what you removed that monitoring leaves out.

Revision ID: 0020
Revises: 0019
Create Date: 2026-10-24 23:57:30.782374
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0020'
down_revision: str | None = '0019'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('monitored_people',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('tmdb_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=512), nullable=False),
    sa.Column('image_path', sa.String(length=256), nullable=True),
    sa.Column('monitored', sa.Boolean(), nullable=False),
    sa.Column('departments', sa.JSON(), nullable=False),
    sa.Column('movies', sa.Boolean(), nullable=False),
    sa.Column('series', sa.Boolean(), nullable=False),
    sa.Column('movie_quality_profile_id', sa.Integer(), nullable=True),
    sa.Column('movie_root_folder_path', sa.String(length=1024), nullable=False),
    sa.Column('minimum_availability', sa.String(length=16), nullable=False),
    sa.Column('tv_quality_profile_id', sa.Integer(), nullable=True),
    sa.Column('tv_root_folder_path', sa.String(length=1024), nullable=False),
    sa.Column('search_on_add', sa.Boolean(), nullable=False),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('min_year', sa.Integer(), nullable=True),
    sa.Column('min_rating', sa.Float(), nullable=True),
    sa.Column('appearances', sa.Boolean(), nullable=False),
    sa.Column('added_titles', sa.JSON(), nullable=False),
    sa.Column('excluded', sa.JSON(), nullable=False),
    sa.Column('added', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_sync', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_monitored_people')),
    sa.UniqueConstraint('kind', 'tmdb_id', name=op.f('uq_monitored_people_kind'))
    )


def downgrade() -> None:
    op.drop_table('monitored_people')
