"""Structured logging.

Every record is passed through the Radarr-derived cleanser before it is written, both to the
console (human-readable) and to a rotating JSON-lines file that backs the System > Logs viewer.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import sys
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mastarr.core.cleanse import cleanse

LOG_FILE_NAME = "mastarr.log.jsonl"
_LEVEL_NUM = {"trace": 5, "debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}

logging.addLevelName(5, "TRACE")


def _record_message(record: logging.LogRecord) -> str:
    """The record's message, cleansed once (the console and the log file both write it)."""
    cleansed = getattr(record, "_cleansed", None)
    if cleansed is None:
        message = record.getMessage()
        if record.exc_info:
            message = f"{message}\n{logging.Formatter().formatException(record.exc_info)}"
        cleansed = cleanse(message)
        record._cleansed = cleansed  # type: ignore[attr-defined]
    return cleansed


class JsonLinesFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": _record_message(record),
        }
        extra = getattr(record, "data", None)
        if isinstance(extra, dict):
            payload["data"] = json.loads(cleanse(json.dumps(extra, default=str)))
        return json.dumps(payload, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%Y-%m-%d %H:%M:%S")
        return f"{ts} [{record.levelname:<7}] {record.name}: {_record_message(record)}"


_configured = False


def setup_logging(level: str, logs_dir: Path | None, console: bool = True) -> None:
    global _configured
    root = logging.getLogger()
    root.setLevel(_LEVEL_NUM.get(level.lower(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)

    if sys.platform == "win32":
        # Windows' Proactor loop logs a harmless ConnectionResetError whenever a browser drops an
        # SSE connection; it never happens on Linux (Docker).
        logging.getLogger("asyncio").addFilter(lambda r: "_call_connection_lost" not in r.getMessage())

    if console:
        stream = logging.StreamHandler()
        stream.setFormatter(ConsoleFormatter())
        root.addHandler(stream)

    if logs_dir is not None:
        logs_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.handlers.RotatingFileHandler(
            logs_dir / LOG_FILE_NAME, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(JsonLinesFormatter())
        root.addHandler(file_handler)

    # Route uvicorn through our handlers so its messages are cleansed too.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    _configured = True


def set_level(level: str) -> None:
    logging.getLogger().setLevel(_LEVEL_NUM.get(level.lower(), logging.INFO))


def read_logs(logs_dir: Path, min_level: str = "info", limit: int = 500, search: str | None = None) -> list[dict[str, Any]]:
    """Return the newest log entries first, filtered by minimum level and an optional substring."""
    threshold = _LEVEL_NUM.get(min_level.lower(), 20)
    needle = search.lower() if search else None
    files = [logs_dir / LOG_FILE_NAME] + [logs_dir / f"{LOG_FILE_NAME}.{i}" for i in range(1, 6)]
    results: list[dict[str, Any]] = []
    for path in files:
        if not path.exists() or len(results) >= limit:
            continue
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            lines = deque(fh, maxlen=20000)
        for line in reversed(lines):
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if _LEVEL_NUM.get(entry.get("level", "info"), 20) < threshold:
                continue
            if needle and needle not in entry.get("message", "").lower() and needle not in entry.get("logger", "").lower():
                continue
            results.append(entry)
            if len(results) >= limit:
                break
    return results
