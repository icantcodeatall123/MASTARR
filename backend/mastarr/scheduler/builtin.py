"""Built-in tasks (housekeeping, backups); features register theirs from their own packages."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta

from mastarr import health
from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.db.migrate import copy_database
from mastarr.models import Notification, ReleaseEvaluationRow, UserSession
from mastarr.scheduler import scheduler

log = logging.getLogger(__name__)

BACKUPS_TO_KEEP = 7
NOTIFICATION_RETENTION = timedelta(days=60)
EVALUATION_RETENTION = timedelta(days=30)


def housekeeping() -> None:
    now = datetime.now(UTC)
    with session_scope() as db:
        expired = db.query(UserSession).filter(UserSession.expires_at < now).delete()
        old = (
            db.query(Notification)
            .filter(Notification.read_at.is_not(None), Notification.created_at < now - NOTIFICATION_RETENTION)
            .delete()
        )
        evaluations = db.query(ReleaseEvaluationRow).filter(ReleaseEvaluationRow.created_at < now - EVALUATION_RETENTION).delete()
    with closing(sqlite3.connect(get_env().db_path)) as conn:
        conn.execute("PRAGMA optimize")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    log.info("Housekeeping removed %d expired sessions, %d old notifications and %d old release evaluations", expired, old, evaluations)


def backup_database() -> None:
    env = get_env()
    env.backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y.%m.%d_%H.%M.%S")
    target = env.backups_dir / f"mastarr_backup_{stamp}.db"
    copy_database(env.db_path, target)
    backups = sorted(env.backups_dir.glob("mastarr_backup_*.db"), reverse=True)
    for stale in backups[BACKUPS_TO_KEEP:]:
        stale.unlink(missing_ok=True)
    log.info("Database backed up to %s", target.name)


def register_builtin_tasks() -> None:
    scheduler.register("housekeeping", "Housekeeping", timedelta(hours=24), housekeeping, live="Tidying up the database")
    from mastarr.downloadclients import speedschedule

    scheduler.register(speedschedule.TASK, "Speed schedule", timedelta(minutes=1), speedschedule.check, persist=False, run_on_start=True, live=False)
    from mastarr import dashboardlink

    scheduler.register(dashboardlink.TASK, "Dashboard link", timedelta(seconds=60), dashboardlink.run, persist=False, run_on_start=True, live=False)
    from mastarr import schedules

    scheduler.register("backup", "Backup database", schedules.interval("backups"), backup_database, live="Backing up the database")
    scheduler.register("check_health", "Check health", schedules.interval("health_checks"), health.run_checks, persist=False, run_on_start=True, live=False)
