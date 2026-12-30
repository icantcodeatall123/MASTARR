"""Mastarr as a Windows app (Mastarr's addition): how the server talks to the app that runs it.

`Mastarr.exe` (desktop/) is a small window and tray icon; it starts this server as a child process with
MASTARR_DESKTOP=true and keeps its stdin open. The server stops cleanly once stdin closes (the app quit, crashed or
wants a restart), takes the line "install" there (restart into the downloaded update), and tells the app things as lines on stdout: "@mastarr " and one JSON object.

    {"event": "ready", "port": 5656}            the server is starting on this port
    {"event": "port_in_use", "port": 5656}      something else has the port; the server exits
    {"event": "update", "version": "1.2.3.4"}   an update is downloaded and checked: show the notification
    {"event": "restart"}                        stop the server and start it again (a restored backup)
    {"event": "install", "path": "...exe"}      stop, run this installer quietly, and quit

The packaged app carries `build.json` next to its code: the version and the repository its releases come from,
stamped by the build (packaging/windows/build.ps1). From a source checkout and in Docker there is none.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

PREFIX = "@mastarr "
_lock = threading.Lock()


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path | None:
    """The packaged app's own files (PyInstaller's folder), or None when running from source."""
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) if frozen() else None


@lru_cache(maxsize=1)
def build() -> dict[str, str]:
    """What the build stamped: {"version": ..., "repository": ...}; empty from source."""
    folder = bundle_dir()
    if folder is None:
        return {}
    try:
        data = json.loads((folder / "build.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: str(v) for k, v in data.items()} if isinstance(data, dict) else {}


def enabled() -> bool:
    """Whether the Windows app runs this server."""
    from mastarr.core.config import get_env

    return get_env().desktop


def send(event: str, **data: Any) -> None:
    """Tell the app something. Never raises: without the app nobody listens."""
    line = PREFIX + json.dumps({"event": event, **data}) + "\n"
    try:
        with _lock:
            sys.stdout.write(line)
            sys.stdout.flush()
    except (OSError, ValueError, AttributeError):
        pass


def default_data_dir() -> Path:
    """Where a packaged Mastarr keeps its database when the app didn't say: the same folder the app uses."""
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "Mastarr" / "data"


def tool(name: str) -> str | None:
    """A program shipped with the app (tools/7z.exe), or None."""
    folder = bundle_dir()
    if folder is None:
        return None
    path = folder / "tools" / name
    return str(path) if path.is_file() else None
