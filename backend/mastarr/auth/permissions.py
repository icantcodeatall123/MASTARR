"""Permission bitmask.

Ported from Seerr: server/lib/permissions.ts. Bit values are kept identical to Seerr so the
remaining permissions (4K, issues, blocklist...) can be added later without renumbering.
The spec's simplified set is the `ASSIGNABLE` list below; VIEW_CALENDAR is Mastarr-only.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import IntFlag
from typing import Literal


class Permission(IntFlag):
    NONE = 0
    ADMIN = 2
    MANAGE_SETTINGS = 4
    MANAGE_USERS = 8
    MANAGE_REQUESTS = 16
    REQUEST = 32
    VOTE = 64
    AUTO_APPROVE = 128
    AUTO_APPROVE_MOVIE = 256
    AUTO_APPROVE_TV = 512
    REQUEST_4K = 1024
    REQUEST_4K_MOVIE = 2048
    REQUEST_4K_TV = 4096
    REQUEST_ADVANCED = 8192
    REQUEST_VIEW = 16384
    AUTO_APPROVE_4K = 32768
    AUTO_APPROVE_4K_MOVIE = 65536
    AUTO_APPROVE_4K_TV = 131072
    REQUEST_MOVIE = 262144
    REQUEST_TV = 524288
    MANAGE_ISSUES = 1048576
    VIEW_ISSUES = 2097152
    CREATE_ISSUES = 4194304
    AUTO_REQUEST = 8388608
    AUTO_REQUEST_MOVIE = 16777216
    AUTO_REQUEST_TV = 33554432
    RECENT_VIEW = 67108864
    WATCHLIST_VIEW = 134217728
    MANAGE_BLOCKLIST = 268435456
    VIEW_BLOCKLIST = 1073741824
    # Mastarr-only; placed above Seerr's highest bit so the two never collide.
    VIEW_CALENDAR = 1 << 32


# The permissions the spec exposes in the UI, in display order.
ASSIGNABLE: list[tuple[Permission, str, str]] = [
    (Permission.ADMIN, "Admin", "Full access to everything, including settings and other users."),
    (Permission.MANAGE_REQUESTS, "Manage requests", "Approve, decline and edit requests from all users."),
    (Permission.REQUEST_MOVIE, "Request movies", "Submit movie requests."),
    (Permission.REQUEST_TV, "Request TV", "Submit series requests."),
    (Permission.AUTO_APPROVE_MOVIE, "Auto-approve movies", "Movie requests skip approval."),
    (Permission.AUTO_APPROVE_TV, "Auto-approve TV", "Series requests skip approval."),
    (Permission.AUTO_REQUEST_MOVIE, "Auto-request movies from watchlist", "Movies on the user's Plex watchlist become requests."),
    (Permission.AUTO_REQUEST_TV, "Auto-request TV from watchlist", "Series on the user's Plex watchlist become requests."),
    (Permission.VIEW_CALENDAR, "View calendar", "See the release calendar."),
]

DEFAULT_USER_PERMISSIONS = int(Permission.REQUEST_MOVIE | Permission.REQUEST_TV)


def has_permission(
    permissions: Permission | int | Iterable[Permission | int],
    value: int,
    type: Literal["and", "or"] = "and",  # noqa: A002 (mirrors Seerr's option name)
) -> bool:
    """Seerr's hasPermission: admin always passes; arrays are checked with and/or."""
    if not isinstance(permissions, (int, Permission)):
        perms = [int(p) for p in permissions]
        if value & Permission.ADMIN:
            return True
        if type == "and":
            return all(value & p for p in perms)
        return any(value & p for p in perms)

    total = int(permissions)
    # If we are not checking any permissions, bail out and return true
    if total == 0:
        return True
    return bool(value & Permission.ADMIN) or bool(value & total)


def is_admin(value: int) -> bool:
    return bool(value & Permission.ADMIN)
