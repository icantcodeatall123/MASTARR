"""Drop VPN management: the torrents leak protection paused, and Settings > VPN.

Mastarr runs alone in its container and leaves the VPN to the user's own app. Torrents still listed as paused by leak
protection stay paused in the client; resume them there.

Revision ID: 0022
Revises: 0021
Create Date: 2026-10-25 08:10:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0022'
down_revision: str | None = '0021'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table('vpn_paused_torrents')
    op.execute("DELETE FROM settings WHERE key = 'vpn'")


def downgrade() -> None:
    op.create_table('vpn_paused_torrents',
    sa.Column('hash', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=1024), nullable=False),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('hash', name=op.f('pk_vpn_paused_torrents'))
    )
