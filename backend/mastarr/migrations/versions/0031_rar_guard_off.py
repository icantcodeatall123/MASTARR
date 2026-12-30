"""RAR releases are unpacked and imported now (Settings > Media Management > Unpack archives, on by default), so the
torrent tools' "Delete RAR releases" is off by default: installs that kept it on from the old default have it
turned off.

Revision ID: 0031
Revises: 0030
Create Date: 2026-10-26 01:10:00.000000
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0031'
down_revision: str | None = '0030'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    row = bind.execute(sa.text("SELECT value FROM settings WHERE key = 'torrent_tools'")).fetchone()
    if row is None:
        return  # never saved: the new default applies
    value = json.loads(row[0]) if isinstance(row[0], str) else dict(row[0] or {})
    if value.get("rar_guard", True):
        value["rar_guard"] = False
        bind.execute(sa.text("UPDATE settings SET value = :value WHERE key = 'torrent_tools'"), {"value": json.dumps(value)})


def downgrade() -> None:
    pass  # whether it was on before can't be told apart from the old default
