"""The bell's download alerts get kinds of their own (the download client, manual imports, stalled downloads, the RAR
guard), so each can be turned off by itself (the bell's settings).

Revision ID: 0035
Revises: 0034
Create Date: 2026-11-01 16:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0035'
down_revision: str | None = '0034'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    ('manual_import', "title = 'Manual import required'"),
    ('rar_guard', "title = 'Deleted a RAR release'"),
    ('stalled', "title LIKE 'Removed %'"),
    ('download_client', "title LIKE '% answering%'"),
)


def upgrade() -> None:
    bind = op.get_bind()
    for kind, where in KINDS:
        bind.execute(sa.text(f"UPDATE notifications SET kind = :kind WHERE kind = 'downloads' AND {where}"), {'kind': kind})


def downgrade() -> None:
    kinds = ', '.join(f"'{kind}'" for kind, _ in KINDS)
    op.get_bind().execute(sa.text(f"UPDATE notifications SET kind = 'downloads' WHERE kind IN ({kinds})"))
