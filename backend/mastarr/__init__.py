"""Mastarr: self-hosted media automation."""

from mastarr.desktop import build as _build

# The packaged Windows app stamps its build number (0.2.0.123), so each release of it counts as newer.
__version__ = _build().get("version") or "0.2.0"
