"""System: status, health, scheduled tasks, logs, and errors the UI ran into."""

from __future__ import annotations

import logging
import platform
import sys
import time
from collections import deque
from pathlib import Path
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from mastarr import __version__, health
from mastarr.api.v1.schemas import Message
from mastarr.auth.deps import Principal, current_principal, current_user, require_admin
from mastarr.core import logging as app_logging
from mastarr.core.config import get_env
from mastarr.core.runtime import START_TIME
from mastarr.realtime import broker
from mastarr.scheduler import scheduler

router = APIRouter(prefix="/system", tags=["system"])

log = logging.getLogger(__name__)

class SystemStatus(BaseModel):
    app_name: str
    version: str
    python_version: str
    os: str
    is_docker: bool
    is_desktop: bool
    started_at: datetime
    config_dir: str
    database: str
    realtime_clients: int


class TaskOut(BaseModel):
    name: str
    title: str
    interval_seconds: int | None
    running: bool
    last_execution: datetime | None
    last_duration_ms: int | None
    last_status: str | None
    last_error: str | None
    next_run: datetime | None


@router.get("/status", response_model=SystemStatus)
def system_status(_: Principal = Depends(require_admin)) -> SystemStatus:
    env = get_env()
    return SystemStatus(
        app_name="Mastarr",
        version=__version__,
        python_version=sys.version.split()[0],
        os=f"{platform.system()} {platform.release()}",
        is_docker=Path("/.dockerenv").exists(),
        is_desktop=env.desktop,
        started_at=START_TIME,
        config_dir=str(env.config_dir),
        database=str(env.db_path),
        realtime_clients=broker.subscriber_count,
    )


@router.get("/health", response_model=list[dict[str, Any]])
def get_health(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return health.current()


@router.post("/health/check", response_model=list[dict[str, Any]])
def recheck_health(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return health.run_checks()


@router.get("/tasks", response_model=list[TaskOut])
def list_tasks(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return scheduler.status()


@router.post("/tasks/{name}/run", response_model=Message, status_code=status.HTTP_202_ACCEPTED)
def run_task(name: str, _: Principal = Depends(require_admin)) -> Message:
    task = scheduler.get(name)
    if task is None or not scheduler.run_now(name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown task")
    return Message(message=f"{task.title} queued")


@router.get("/logs", response_model=list[dict[str, Any]])
def get_logs(
    level: str = Query("info", pattern="^(trace|debug|info|warning|error|critical)$"),
    limit: int = Query(500, ge=1, le=5000),
    search: str | None = Query(None, max_length=200),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    return app_logging.read_logs(get_env().logs_dir, level, limit, search)


class UiErrorIn(BaseModel):
    message: str
    stack: str | None = None
    path: str = ""


# the last reports' times: at most UI_ERRORS_PER_MINUTE reach the log
UI_ERRORS_PER_MINUTE = 30
_ui_errors: deque[float] = deque(maxlen=UI_ERRORS_PER_MINUTE)


@router.post("/ui-error", status_code=status.HTTP_204_NO_CONTENT)
def ui_error(body: UiErrorIn, _: object = Depends(current_user)) -> None:
    """Mastarr: the UI's error page sends what broke, so it shows up in the log (cleansed like every log line)."""
    now = time.monotonic()
    if len(_ui_errors) == UI_ERRORS_PER_MINUTE and now - _ui_errors[0] < 60:
        return
    _ui_errors.append(now)
    log.warning("UI error on %s: %s\n%s", body.path[:300], body.message[:1000], (body.stack or "")[:4000])


@router.get("/ping", response_model=Message)
def ping(_: Principal = Depends(current_principal)) -> Message:
    return Message(message="pong")
