"""Behaviour of Seerr's hasPermission (server/lib/permissions.ts), ported to Python."""

from __future__ import annotations

from mastarr.auth.permissions import Permission as P
from mastarr.auth.permissions import has_permission


def test_no_permission_required_always_passes() -> None:
    assert has_permission(P.NONE, 0)


def test_admin_passes_everything() -> None:
    assert has_permission(P.MANAGE_REQUESTS, int(P.ADMIN))
    assert has_permission([P.REQUEST_MOVIE, P.REQUEST_TV], int(P.ADMIN))
    assert has_permission(P.VIEW_CALENDAR, int(P.ADMIN))


def test_single_permission() -> None:
    value = int(P.REQUEST_MOVIE)
    assert has_permission(P.REQUEST_MOVIE, value)
    assert not has_permission(P.REQUEST_TV, value)


def test_array_and() -> None:
    value = int(P.REQUEST_MOVIE | P.REQUEST_TV)
    assert has_permission([P.REQUEST_MOVIE, P.REQUEST_TV], value, "and")
    assert not has_permission([P.REQUEST_MOVIE, P.MANAGE_REQUESTS], value, "and")


def test_array_or() -> None:
    value = int(P.REQUEST_TV)
    assert has_permission([P.REQUEST_MOVIE, P.REQUEST_TV], value, "or")
    assert not has_permission([P.REQUEST_MOVIE, P.MANAGE_REQUESTS], value, "or")


def test_seerr_bit_values_unchanged() -> None:
    assert P.ADMIN == 2
    assert P.MANAGE_REQUESTS == 16
    assert P.AUTO_APPROVE_MOVIE == 256
    assert P.AUTO_APPROVE_TV == 512
    assert P.REQUEST_MOVIE == 262144
    assert P.REQUEST_TV == 524288
    assert P.AUTO_REQUEST_MOVIE == 16777216
    assert P.AUTO_REQUEST_TV == 33554432


def test_view_calendar_does_not_collide_with_seerr_bits() -> None:
    seerr_bits = [p for p in P if p not in (P.VIEW_CALENDAR, P.NONE)]
    for p in seerr_bits:
        assert not (int(p) & int(P.VIEW_CALENDAR))
