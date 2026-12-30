"""Import from Radarr and Sonarr (spec addendum). common.py has the shared parts, radarr.py movies, sonarr.py series."""

from __future__ import annotations

from typing import Any

from mastarr.arrimport import common, radarr, sonarr
from mastarr.commands import commands

COMMAND = "arr_import"


async def _run(body: dict[str, Any]) -> str:
    token = str(body.get("token") or "")
    session = common.get_session(token)
    if session is None:
        raise RuntimeError("The import session expired; preview again")
    try:
        return await (sonarr if session.app == "sonarr" else radarr).run(token, session)
    finally:
        common.close_session(token)


def register() -> None:
    commands.register(COMMAND, "Import from Radarr/Sonarr", _run, live="Importing from Radarr or Sonarr")
