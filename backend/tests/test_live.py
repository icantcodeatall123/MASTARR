"""The sidebar's live line (mastarr.live): what's running, nested titles, batches, and what finished last."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator

import pytest

from mastarr import live
from mastarr.commands import CommandQueue


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    live.reset()
    yield
    live.reset()


def test_a_headline_title_stands_for_a_job_of_one() -> None:
    with live.doing("Searching for movies", root=True):
        with live.doing("Searching for Heat (1995)", headline=True):
            live.step("Checking 57 releases")
            [running] = live.snapshot()["running"]
            assert (running["title"], running["item"], running["detail"]) == ("Searching for Heat (1995)", None, "Checking 57 releases")
            live.step("Grabbed Heat.1995.1080p.BluRay.x264-GRP")
        live.outcome("1 searched, 1 grabbed")
    snapshot = live.snapshot()
    assert snapshot["running"] == []
    [done] = snapshot["recent"]
    assert (done["title"], done["detail"], done["failed"]) == ("Searching for Heat (1995)", "Grabbed Heat.1995.1080p.BluRay.x264-GRP", False)


def test_a_batch_counts_and_names_each_title() -> None:
    with live.doing("Searching for missing movies", root=True):
        live.progress(2, 300)
        with live.doing("Heat (1995)"), live.doing("Season 2"):
            live.step("2 of 3 indexers answered, 40 releases")
            [running] = live.snapshot()["running"]
            assert running["title"] == "Searching for missing movies"
            assert (running["at"], running["total"]) == (2, 300)
            assert running["item"] == "Heat (1995) · Season 2"
            assert running["detail"] == "2 of 3 indexers answered, 40 releases"
        live.outcome("300 searched, 12 grabbed")
    [done] = live.snapshot()["recent"]
    assert (done["title"], done["detail"]) == ("Searching for missing movies", "300 searched, 12 grabbed")


def test_root_activities_stand_alone_and_the_newest_comes_first() -> None:
    with live.doing("Refreshing movies and series", root=True):
        with live.doing("Searching for movies", root=True):
            titles = [r["title"] for r in live.snapshot()["running"]]
            assert titles == ["Searching for movies", "Refreshing movies and series"]


def test_steps_outside_an_activity_and_forgotten_ones_leave_nothing() -> None:
    live.step("nothing to say")
    live.progress(1, 2)
    with live.doing("Importing Heat.1995.1080p") as activity:
        activity.forget = True
    assert live.snapshot() == {"running": [], "recent": []}


def test_a_failure_and_a_note() -> None:
    with pytest.raises(RuntimeError), live.doing("Moving files", root=True):
        raise RuntimeError("disk full")
    live.note("Added Heat (1995)")
    added, moved = live.snapshot()["recent"]
    assert added["title"] == "Added Heat (1995)" and not added["failed"]
    assert moved["title"] == "Moving files" and moved["failed"]


def test_commands_are_worded_and_pollers_stay_off() -> None:
    queue = CommandQueue()
    seen: dict[str, list[str]] = {}
    parents: list[object] = []

    def handler(name: str):  # noqa: ANN202
        def run(body: dict) -> str:
            seen[name] = [r["title"] for r in live.snapshot()["running"]]
            current = live.current()
            parents.append(current.parent if current is not None else "none")
            return "done"

        return run

    queue.register("job", "Job", handler("job"), live="Doing the job")
    queue.register("poll", "Poll", handler("poll"), live=False)

    async def run() -> None:
        queue.bind_loop(asyncio.get_running_loop())
        with live.doing("Outside", root=True):
            first = queue.push("job")
        await first.future  # type: ignore[misc]
        await queue.push("poll").future  # type: ignore[misc]

    asyncio.run(run())
    assert seen == {"job": ["Doing the job"], "poll": []}
    # a command pushed from inside an activity is its own line, not part of it; a poller has none
    assert parents == [None, "none"]
    # "Outside" had nothing to say and was quick: off the recent list
    assert [r["title"] for r in live.snapshot()["recent"]] == ["Doing the job"]
    assert live.snapshot()["recent"][0]["detail"] == "done"


def test_a_quick_run_with_nothing_to_say_stays_off_the_recent_list() -> None:
    with live.doing("Syncing Plex watchlists", root=True):
        pass
    with live.doing("Syncing Plex watchlists", root=True):
        live.outcome("1 new request")
    assert [(f["title"], f["detail"]) for f in live.snapshot()["recent"]] == [("Syncing Plex watchlists", "1 new request")]


def test_each_title_of_a_batch_is_a_line_of_its_own() -> None:
    with live.doing("Searching for better quality movies", root=True):
        live.progress(1, 2)
        with live.doing("Searching for Heat (1995)", line=True):
            live.step("Checking 30 releases")
            [running] = live.snapshot()["running"]
            assert (running["title"], running["detail"], running["at"], running["total"]) == ("Searching for Heat (1995)", "Checking 30 releases", 1, 2)
            live.step("30 releases · none suitable")
        live.progress(2, 2)
        with live.doing("Searching for Alien (1979)", line=True):
            live.step("No releases found")
        live.outcome("2 searched, 0 grabbed")
    assert [(f["title"], f["detail"]) for f in live.snapshot()["recent"]] == [
        ("Searching for better quality movies", "2 searched, 0 grabbed"),
        ("Searching for Alien (1979)", "No releases found"),
        ("Searching for Heat (1995)", "30 releases · none suitable"),
    ]
