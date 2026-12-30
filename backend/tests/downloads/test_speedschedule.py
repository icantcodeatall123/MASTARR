"""The speed schedule's hours (downloadclients/speedschedule.py)."""

from datetime import datetime

from mastarr.downloadclients.speedschedule import in_window
from mastarr.settings.sections import DownloadClientsConfig


def config(start: str, end: str, days: list[int] | None = None) -> DownloadClientsConfig:
    return DownloadClientsConfig(speed_schedule=True, speed_schedule_start=start, speed_schedule_end=end, speed_schedule_days=days if days is not None else list(range(7)))


def test_daytime_window() -> None:
    day = config("08:00", "23:00")
    assert in_window(datetime(2026, 10, 26, 8, 0), day)  # a Monday
    assert in_window(datetime(2026, 10, 26, 22, 59), day)
    assert not in_window(datetime(2026, 10, 26, 23, 0), day)
    assert not in_window(datetime(2026, 10, 26, 7, 59), day)


def test_overnight_window_belongs_to_the_day_it_starts() -> None:
    weekdays = config("23:00", "07:00", [0, 1, 2, 3, 4])  # Monday to Friday nights
    assert in_window(datetime(2026, 10, 30, 23, 30), weekdays)  # Friday night
    assert in_window(datetime(2026, 10, 31, 6, 0), weekdays)  # early Saturday: still Friday's night
    assert not in_window(datetime(2026, 10, 31, 23, 30), weekdays)  # Saturday night
    assert not in_window(datetime(2026, 10, 27, 7, 0), weekdays)  # it ends at seven


def test_same_start_and_end_is_all_day() -> None:
    weekend = config("00:00", "00:00", [5, 6])
    assert in_window(datetime(2026, 10, 31, 12, 0), weekend)
    assert not in_window(datetime(2026, 10, 30, 12, 0), weekend)
