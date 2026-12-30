"""Provider failure backoff shared by indexers and download clients.

Ported from Radarr src/NzbDrone.Core/ThingiProvider/Status/{ProviderStatusServiceBase,EscalationBackOff}.cs.
The escalation logic works on any object with the ProviderStatusBase fields, so it can be tested
without a database; each provider type keeps its own status table and service functions.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Protocol

from mastarr.db import utcnow

# EscalationBackOff.Periods (seconds)
PERIODS: tuple[int, ...] = (0, 60, 5 * 60, 15 * 60, 30 * 60, 60 * 60, 3 * 60 * 60, 6 * 60 * 60, 12 * 60 * 60, 24 * 60 * 60)
MAXIMUM_ESCALATION_LEVEL = len(PERIODS) - 1
MINIMUM_TIME_SINCE_INITIAL_FAILURE = timedelta(0)
MINIMUM_TIME_SINCE_STARTUP = timedelta(minutes=15)


class ProviderStatus(Protocol):
    initial_failure: datetime | None
    most_recent_failure: datetime | None
    escalation_level: int
    disabled_till: datetime | None


def calculate_backoff_period(status: ProviderStatus) -> timedelta:
    level = min(MAXIMUM_ESCALATION_LEVEL, status.escalation_level)
    return timedelta(seconds=PERIODS[level])


def apply_success(status: ProviderStatus) -> bool:
    """RecordSuccess. Returns False when nothing changed (no write needed)."""
    if status.escalation_level == 0:
        return False
    status.escalation_level -= 1
    status.disabled_till = None
    return True


def apply_failure(
    status: ProviderStatus,
    now: datetime,
    start_time: datetime,
    minimum_backoff: timedelta = timedelta(0),
    escalate: bool = True,
) -> None:
    """RecordFailure(providerId, minimumBackOff, escalate)."""
    status.most_recent_failure = now

    if status.escalation_level == 0:
        status.initial_failure = now
        status.escalation_level = 1
        escalate = False

    in_startup_grace_period = (start_time + MINIMUM_TIME_SINCE_STARTUP) > now
    in_grace_period = (status.initial_failure + MINIMUM_TIME_SINCE_INITIAL_FAILURE) > now  # type: ignore[operator]

    if escalate and not in_grace_period and not in_startup_grace_period:
        status.escalation_level = min(MAXIMUM_ESCALATION_LEVEL, status.escalation_level + 1)

    if minimum_backoff != timedelta(0):
        while status.escalation_level < MAXIMUM_ESCALATION_LEVEL and calculate_backoff_period(status) < minimum_backoff:
            status.escalation_level += 1

    if not in_grace_period or minimum_backoff != timedelta(0):
        status.disabled_till = now + calculate_backoff_period(status)

    if in_startup_grace_period and minimum_backoff == timedelta(0) and status.disabled_till is not None:
        maximum_disabled_till = now + timedelta(seconds=PERIODS[2])
        if maximum_disabled_till < status.disabled_till:
            status.disabled_till = maximum_disabled_till


def is_disabled(status: ProviderStatus, now: datetime | None = None) -> bool:
    return status.disabled_till is not None and status.disabled_till > (now or utcnow())
