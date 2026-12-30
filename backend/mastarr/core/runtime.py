"""Process start time (Radarr IRuntimeInfo.StartTime), used for uptime and backoff grace periods."""

from __future__ import annotations

from datetime import UTC, datetime

START_TIME = datetime.now(UTC)
