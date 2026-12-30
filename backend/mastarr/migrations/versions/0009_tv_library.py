"""tv library

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-22 21:31:10.494359
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('series',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('series_metadata_id', sa.Integer(), nullable=False),
    sa.Column('monitored', sa.Boolean(), nullable=False),
    sa.Column('monitor_new_items', sa.String(length=8), nullable=False),
    sa.Column('quality_profile_id', sa.Integer(), nullable=False),
    sa.Column('series_type', sa.String(length=8), nullable=False),
    sa.Column('season_folder', sa.Boolean(), nullable=False),
    sa.Column('path', sa.String(length=1024), nullable=False),
    sa.Column('root_folder_path', sa.String(length=1024), nullable=False),
    sa.Column('added', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('seasons', sa.JSON(), nullable=False),
    sa.Column('add_options', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['quality_profile_id'], ['quality_profiles.id'], name=op.f('fk_series_quality_profile_id_quality_profiles'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['series_metadata_id'], ['series_metadata.id'], name=op.f('fk_series_series_metadata_id_series_metadata'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_series')),
    sa.UniqueConstraint('path', name=op.f('uq_series_path')),
    sa.UniqueConstraint('series_metadata_id', name=op.f('uq_series_series_metadata_id'))
    )
    with op.batch_alter_table('series', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_series_quality_profile_id'), ['quality_profile_id'], unique=False)

    op.create_table('episode_files',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('series_id', sa.Integer(), nullable=False),
    sa.Column('season_number', sa.Integer(), nullable=False),
    sa.Column('relative_path', sa.String(length=1024), nullable=False),
    sa.Column('size', sa.BigInteger(), nullable=False),
    sa.Column('date_added', sa.DateTime(timezone=True), nullable=False),
    sa.Column('original_file_path', sa.String(length=2048), nullable=True),
    sa.Column('scene_name', sa.String(length=1024), nullable=True),
    sa.Column('release_group', sa.String(length=256), nullable=True),
    sa.Column('quality', sa.JSON(), nullable=False),
    sa.Column('indexer_flags', sa.Integer(), nullable=False),
    sa.Column('languages', sa.JSON(), nullable=False),
    sa.Column('media_info', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['series_id'], ['series.id'], name=op.f('fk_episode_files_series_id_series'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_episode_files'))
    )
    with op.batch_alter_table('episode_files', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_episode_files_series_id'), ['series_id'], unique=False)

    op.create_table('episodes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('series_id', sa.Integer(), nullable=False),
    sa.Column('tmdb_id', sa.Integer(), nullable=True),
    sa.Column('season_number', sa.Integer(), nullable=False),
    sa.Column('episode_number', sa.Integer(), nullable=False),
    sa.Column('absolute_episode_number', sa.Integer(), nullable=True),
    sa.Column('title', sa.String(length=512), nullable=True),
    sa.Column('overview', sa.Text(), nullable=True),
    sa.Column('air_date', sa.Date(), nullable=True),
    sa.Column('runtime', sa.Integer(), nullable=False),
    sa.Column('monitored', sa.Boolean(), nullable=False),
    sa.Column('episode_file_id', sa.Integer(), nullable=False),
    sa.Column('last_search_time', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['series_id'], ['series.id'], name=op.f('fk_episodes_series_id_series'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_episodes')),
    sa.UniqueConstraint('series_id', 'season_number', 'episode_number', name=op.f('uq_episodes_series_id'))
    )
    with op.batch_alter_table('episodes', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_episodes_air_date'), ['air_date'], unique=False)
        batch_op.create_index(batch_op.f('ix_episodes_episode_file_id'), ['episode_file_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_episodes_series_id'), ['series_id'], unique=False)

    with op.batch_alter_table('alternative_titles', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_metadata_id', sa.Integer(), nullable=True))
        batch_op.alter_column('movie_metadata_id',
               existing_type=sa.INTEGER(),
               nullable=True)
        batch_op.create_index(batch_op.f('ix_alternative_titles_series_metadata_id'), ['series_metadata_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_alternative_titles_series_metadata_id_series_metadata'), 'series_metadata', ['series_metadata_id'], ['id'], ondelete='CASCADE')

    with op.batch_alter_table('blocklist', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('episode_ids', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
        batch_op.create_index(batch_op.f('ix_blocklist_series_id'), ['series_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_blocklist_series_id_series'), 'series', ['series_id'], ['id'], ondelete='CASCADE')

    with op.batch_alter_table('grabs', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('episode_ids', sa.JSON(), nullable=False, server_default=sa.text("'[]'")))
        batch_op.create_index(batch_op.f('ix_grabs_series_id'), ['series_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_grabs_series_id_series'), 'series', ['series_id'], ['id'], ondelete='SET NULL')

    with op.batch_alter_table('history', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('episode_id', sa.Integer(), nullable=True))
        batch_op.create_index(batch_op.f('ix_history_episode_id'), ['episode_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_history_series_id'), ['series_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_history_episode_id_episodes'), 'episodes', ['episode_id'], ['id'], ondelete='CASCADE')
        batch_op.create_foreign_key(batch_op.f('fk_history_series_id_series'), 'series', ['series_id'], ['id'], ondelete='CASCADE')

    with op.batch_alter_table('subtitle_files', schema=None) as batch_op:
        batch_op.add_column(sa.Column('series_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('episode_file_id', sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column('season_number', sa.Integer(), nullable=True))
        batch_op.alter_column('movie_id',
               existing_type=sa.INTEGER(),
               nullable=True)
        batch_op.alter_column('movie_file_id',
               existing_type=sa.INTEGER(),
               nullable=True)
        batch_op.create_index(batch_op.f('ix_subtitle_files_episode_file_id'), ['episode_file_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_subtitle_files_series_id'), ['series_id'], unique=False)
        batch_op.create_foreign_key(batch_op.f('fk_subtitle_files_episode_file_id_episode_files'), 'episode_files', ['episode_file_id'], ['id'], ondelete='CASCADE')
        batch_op.create_foreign_key(batch_op.f('fk_subtitle_files_series_id_series'), 'series', ['series_id'], ['id'], ondelete='CASCADE')



def downgrade() -> None:
    with op.batch_alter_table('subtitle_files', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_subtitle_files_series_id_series'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('fk_subtitle_files_episode_file_id_episode_files'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_subtitle_files_series_id'))
        batch_op.drop_index(batch_op.f('ix_subtitle_files_episode_file_id'))
        batch_op.alter_column('movie_file_id',
               existing_type=sa.INTEGER(),
               nullable=False)
        batch_op.alter_column('movie_id',
               existing_type=sa.INTEGER(),
               nullable=False)
        batch_op.drop_column('season_number')
        batch_op.drop_column('episode_file_id')
        batch_op.drop_column('series_id')

    with op.batch_alter_table('history', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_history_series_id_series'), type_='foreignkey')
        batch_op.drop_constraint(batch_op.f('fk_history_episode_id_episodes'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_history_series_id'))
        batch_op.drop_index(batch_op.f('ix_history_episode_id'))
        batch_op.drop_column('episode_id')
        batch_op.drop_column('series_id')

    with op.batch_alter_table('grabs', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_grabs_series_id_series'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_grabs_series_id'))
        batch_op.drop_column('episode_ids')
        batch_op.drop_column('series_id')

    with op.batch_alter_table('blocklist', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_blocklist_series_id_series'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_blocklist_series_id'))
        batch_op.drop_column('episode_ids')
        batch_op.drop_column('series_id')

    with op.batch_alter_table('alternative_titles', schema=None) as batch_op:
        batch_op.drop_constraint(batch_op.f('fk_alternative_titles_series_metadata_id_series_metadata'), type_='foreignkey')
        batch_op.drop_index(batch_op.f('ix_alternative_titles_series_metadata_id'))
        batch_op.alter_column('movie_metadata_id',
               existing_type=sa.INTEGER(),
               nullable=False)
        batch_op.drop_column('series_metadata_id')

    with op.batch_alter_table('episodes', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_episodes_series_id'))
        batch_op.drop_index(batch_op.f('ix_episodes_episode_file_id'))
        batch_op.drop_index(batch_op.f('ix_episodes_air_date'))

    op.drop_table('episodes')
    with op.batch_alter_table('episode_files', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_episode_files_series_id'))

    op.drop_table('episode_files')
    with op.batch_alter_table('series', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_series_quality_profile_id'))

    op.drop_table('series')
