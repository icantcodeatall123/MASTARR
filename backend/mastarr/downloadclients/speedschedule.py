"""The speed schedule (Mastarr's, after Mediarium): the download client's slow mode (its alternative speed limits) on
during the hours and days set in Settings > Download Clients, off outside them.

Checked every minute. Mastarr only acts when the schedule changes from in to out or back, so turning slow mode on or
off by hand on the queue page holds until the next change. qBittorrent and Transmission have slow modes; Deluge has
none, so the schedule doesn't apply to it.
"""

from __future__ import annotations

import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from mastarr import settings
from mastarr.downloadclients import service
from mastarr.downloadclients.exceptions import DownloadClientException
from mastarr.indexers.base import db_call
from mastarr.settings.sections import DownloadClientsConfig, GeneralSettings

log = logging.getLogger(__name__)

TASK = "speed_schedule"

_applied: bool | None = None  # what the schedule last set: True slow, False normal, None nothing yet


def reset() -> None:
    global _applied
    _applied = None


def _clock(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def in_window(now: datetime, config: DownloadClientsConfig) -> bool:
    """Whether `now` (local) is in the slow hours. A window past midnight (23:00 to 07:00) belongs to the day it
    starts on."""
    start, end, clock = _clock(config.speed_schedule_start), _clock(config.speed_schedule_end), now.time()
    days = set(config.speed_schedule_days)
    if start == end:
        return now.weekday() in days  # all day
    if start < end:
        return now.weekday() in days and start <= clock < end
    if clock >= start:
        return now.weekday() in days
    return clock < end and (now.weekday() - 1) % 7 in days


async def check() -> None:
    global _applied

    config, zone = await db_call(lambda db: (settings.get(db, DownloadClientsConfig), settings.get(db, GeneralSettings).timezone))
    if not config.speed_schedule:
        if _applied:  # the schedule was turned off while it had slowed things down
            await _set(False, config)
        _applied = None
        return
    try:
        now = datetime.now(ZoneInfo(zone))
    except Exception:  # noqa: BLE001 - a bad zone: the server's
        now = datetime.now()
    want = in_window(now, config)
    if want != _applied:
        await _set(want, config)


async def _set(on: bool, config: DownloadClientsConfig) -> None:
    global _applied
    if await service.client_or_none() is None:
        return
    try:
        await service.set_slow_mode(on, config.slow_download_kbps * 1000 if on else None, config.slow_upload_kbps * 1000 if on else None)
    except DownloadClientException as e:
        log.warning("Couldn't turn slow mode %s: %s", "on" if on else "off", e)
        return
    log.info("Speed schedule: slow mode %s", "on" if on else "off")
    _applied = on
