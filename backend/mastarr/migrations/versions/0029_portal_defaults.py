"""The request portal's defaults become neutral (name "Requests", no other site allowed to embed it). An install that
already has users keeps what it ran with: the old name and embedding list are written to its portal settings where it
never saved its own.

Revision ID: 0029
Revises: 0028
Create Date: 2026-10-25 20:30:00.000000
"""

from __future__ import annotations

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '0029'
down_revision: str | None = '0028'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD = {"name": "Requests", "frame_ancestors": ["https://example.com", "https://*.example.com"]}


def upgrade() -> None:
    bind = op.get_bind()
    if not bind.execute(sa.text("SELECT COUNT(*) FROM users")).scalar():
        return  # a new install: the new defaults
    row = bind.execute(sa.text("SELECT value FROM settings WHERE key = 'portal'")).fetchone()
    if row is None:
        bind.execute(sa.text("INSERT INTO settings (key, value, updated_at) VALUES ('portal', :value, CURRENT_TIMESTAMP)"), {"value": json.dumps(OLD)})
        return
    value = json.loads(row[0]) if isinstance(row[0], str) else dict(row[0] or {})
    kept = {**OLD, **value}
    if kept != value:
        bind.execute(sa.text("UPDATE settings SET value = :value WHERE key = 'portal'"), {"value": json.dumps(kept)})


def downgrade() -> None:
    pass  # the kept values are the old defaults; nothing to undo
