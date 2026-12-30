"""Mastarr is the server owner's: only admins sign in. Everyone else's Plex token, password and sign-in sessions go
(their requests come from their Plex watchlists, read through the owner's account).

Revision ID: 0039
Revises: 0038
Create Date: 2026-11-11 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0039'
down_revision: str | None = '0038'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMIN = 2  # Permission.ADMIN


def upgrade() -> None:
    bind = op.get_bind()
    others = [row[0] for row in bind.execute(sa.text("SELECT id FROM users")).fetchall() if not _admin(bind, row[0])]
    for user_id in others:
        bind.execute(sa.text("DELETE FROM user_sessions WHERE user_id = :id"), {"id": user_id})
        bind.execute(sa.text("UPDATE users SET plex_token = NULL, password_hash = NULL WHERE id = :id"), {"id": user_id})


def _admin(bind: sa.Connection, user_id: int) -> bool:
    permissions = bind.execute(sa.text("SELECT permissions FROM users WHERE id = :id"), {"id": user_id}).scalar() or 0
    return bool(int(permissions) & ADMIN)


def downgrade() -> None:
    pass  # the tokens and passwords are gone
