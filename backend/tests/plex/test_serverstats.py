"""Server Stats (after Tautulli): Plex's watch history imported for every account and kind of media, the stats read
from it, what's playing now (decisions, resolutions, bandwidth), and the streams recorded once they stop."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.serverstats import activity

from .fakes import FakePlexServer, FakePlexTv
from .test_plex import configured, fakes, linked  # noqa: F401 - fixtures

NOW = int(time.time())
MIN = 60_000


def play(history_id: int, account: int, device: int, kind: str, title: str, key: str, days_ago: float, **extra: Any) -> dict[str, Any]:
    return {"historyKey": f"/status/sessions/history/{history_id}", "ratingKey": key, "type": kind, "title": title, "accountID": account, "deviceID": device, "viewedAt": NOW - int(days_ago * 86400), **extra}


@pytest.fixture
def plex(fakes: tuple[FakePlexTv, FakePlexServer]) -> Iterator[FakePlexServer]:  # noqa: F811
    _, pms = fakes
    activity.reset()
    pms.accounts = [{"id": 1, "name": "owner", "thumb": "https://plex.tv/users/1/avatar"}, {"id": 22, "name": "friend"}]
    pms.devices = [{"id": 5, "name": "Living Room", "platform": "Android"}, {"id": 6, "name": "Phone", "platform": "iOS"}]
    pms.items = {
        "101": {"ratingKey": "101", "duration": 170 * MIN, "Media": [{"videoResolution": "1080", "Part": [{"Stream": [{"streamType": 1, "width": 1920}]}]}]},
        "401": {"ratingKey": "401", "duration": 47 * MIN},
        "501": {"ratingKey": "501", "duration": 4 * MIN},
    }
    pms.history = [  # newest first, as Plex sorts it
        play(14, 22, 6, "track", "Song", "501", 0.5, grandparentTitle="An Artist", parentTitle="An Album", parentThumb="/library/metadata/500/thumb/1", librarySectionID="4"),
        play(13, 22, 5, "episode", "Pilot", "401", 1, grandparentTitle="Breaking Bad", parentIndex=1, index=1, grandparentThumb="/library/metadata/201/thumb/1", librarySectionID="2"),
        play(12, 1, 5, "movie", "Heat", "101", 2, thumb="/library/metadata/101/thumb/1", librarySectionID="1"),
        play(11, 1, 5, "photo", "Beach", "601", 3, librarySectionID="5"),
        play(10, 1, 5, "movie", "Heat", "101", 40, thumb="/library/metadata/101/thumb/1", librarySectionID="1"),
    ]
    yield pms
    activity.reset()


def import_history(client: TestClient) -> None:
    assert client.post("/api/v1/serverstats/import").status_code == 200
    deadline = time.monotonic() + 15
    while any(c["status"] in ("queued", "started") for c in client.get("/api/v1/command").json()):
        assert time.monotonic() < deadline
        time.sleep(0.05)


def test_history_import_and_stats(configured: TestClient, plex: FakePlexServer) -> None:  # noqa: F811
    import_history(configured)
    status = configured.get("/api/v1/serverstats/status").json()
    assert status["plays"] == 5 and {a["name"] for a in status["accounts"]} == {"admin", "friend"}  # the owner goes by their Mastarr name

    week = configured.get("/api/v1/serverstats/overview", params={"days": 7}).json()
    assert {c: t["plays"] for c, t in week["totals"].items()} == {"movies": 1, "tv": 1, "music": 1, "live": 0, "other": 1}
    assert week["totals"]["movies"]["watch_ms"] == 170 * MIN and week["watch_ms"] == (170 + 47 + 4) * MIN
    assert (week["plays"], week["users_active"]) == (4, 2)
    assert [t["title"] for t in week["top_movies"]] == ["Heat"] and week["top_movies"][0]["thumb"] == "/library/metadata/101/thumb/1"
    assert [t["title"] for t in week["top_shows"]] == ["Breaking Bad"]
    assert [t["title"] for t in week["top_artists"]] == ["An Artist"]
    assert [t["title"] for t in week["top_other"]] == ["Beach"]
    assert {u["name"]: u["plays"] for u in week["top_users"]} == {"admin": 2, "friend": 2}
    assert {p["name"]: p["plays"] for p in week["platforms"]} == {"Android": 3, "iOS": 1}
    assert {lib["name"]: lib["plays"] for lib in week["libraries"]} == {"Movies": 1, "TV Shows": 1, "Music": 1, "Unknown library": 1}
    assert week["timeline"]["unit"] == "day" and len(week["timeline"]["buckets"]) == 7
    assert sum(b["movies"] + b["tv"] + b["music"] + b["other"] for b in week["timeline"]["buckets"]) == 4
    assert sum(week["weekdays"]) == sum(week["hours"]) == 4

    everything = configured.get("/api/v1/serverstats/overview", params={"days": 0}).json()
    assert everything["timeline"]["unit"] == "month" and everything["totals"]["movies"]["plays"] == 2

    users = configured.get("/api/v1/serverstats/users", params={"days": 7}).json()
    friend = next(u for u in users if u["name"] == "friend")
    assert (friend["plays"], friend["categories"]["music"], friend["platform"], friend["last"]["title"]) == (2, 1, "Android", "Song")
    # the Mastarr user behind an account (their requests): the owner's account 1 is the admin Plex is linked to
    admin = next(u for u in users if u["id"] == 1)
    assert friend["user_id"] is None and (admin["user_id"] is None or isinstance(admin["user_id"], int))

    music = configured.get("/api/v1/serverstats/history", params={"category": "music"}).json()
    assert music["total"] == 1 and music["records"][0]["grandparent_title"] == "An Artist" and music["records"][0]["platform"] == "iOS"
    assert configured.get("/api/v1/serverstats/history", params={"search": "heat"}).json()["total"] == 2

    # the next import adds only what's new
    plex.history.insert(0, play(15, 1, 6, "movie", "Heat", "101", 0.1, librarySectionID="1"))
    import_history(configured)
    assert configured.get("/api/v1/serverstats/status").json()["plays"] == 6


TRANSCODE = {
    "type": "movie", "ratingKey": "101", "sessionKey": "7", "title": "Heat", "year": 1995, "thumb": "/library/metadata/101/thumb/1",
    "duration": 170 * MIN, "viewOffset": 85 * MIN, "librarySectionID": "1", "librarySectionTitle": "Movies",
    "User": {"id": "22", "title": "friend"},
    "Player": {"title": "Living Room", "product": "Plex for Android (TV)", "platform": "Android", "device": "SHIELD", "state": "playing", "local": True, "address": "192.168.1.20"},
    "Session": {"id": "abc", "bandwidth": 12000, "location": "lan"},
    "TranscodeSession": {"videoDecision": "transcode", "audioDecision": "copy", "speed": "2.5", "progress": "40", "transcodeHwFullPipeline": True, "container": "mpegts", "videoCodec": "h264", "audioCodec": "aac"},
    "Media": [{"videoResolution": "720", "bitrate": 4000, "container": "mpegts", "Part": [{"decision": "transcode", "Stream": [
        {"streamType": 1, "decision": "transcode", "codec": "h264", "width": 1280, "scanType": "progressive"},
        {"streamType": 2, "decision": "copy", "codec": "aac", "selected": True},
    ]}]}],
}  # fmt: skip
TRACK = {
    "type": "track", "ratingKey": "501", "sessionKey": "8", "title": "Song", "grandparentTitle": "An Artist", "parentThumb": "/library/metadata/500/thumb/1",
    "duration": 4 * MIN, "viewOffset": MIN,
    "User": {"id": "1", "title": "owner"}, "Player": {"title": "Phone", "product": "Plexamp", "platform": "iOS", "state": "paused", "local": False},
    "Session": {"bandwidth": 320, "location": "wan"},
    "Media": [{"Part": [{"Stream": [{"streamType": 2, "codec": "flac"}]}]}],
}  # fmt: skip


def test_now_playing_and_recorded_streams(configured: TestClient, plex: FakePlexServer) -> None:  # noqa: F811
    plex.sessions = [TRANSCODE, TRACK]
    data = configured.get("/api/v1/serverstats/activity").json()
    assert data["configured"] and data["error"] is None
    movie, track = data["sessions"]
    assert (movie["decision"], movie["video_decision"], movie["audio_decision"]) == ("transcode", "transcode", "copy")
    assert (movie["source"]["resolution"], movie["stream"]["resolution"], movie["progress"]) == ("1080p", "720p", 50)
    assert movie["user"]["name"] == "friend" and movie["player"]["platform"] == "Android" and movie["player"]["location"] == "lan"
    assert movie["transcode"]["hardware"] is True and movie["category"] == "movies"
    assert (track["decision"], track["category"], track["state"], track["player"]["location"], track["thumb"]) == ("direct play", "music", "paused", "wan", "/library/metadata/500/thumb/1")
    assert activity.parse({**TRACK, "Media": [{"Part": [{"Stream": [{"streamType": 2, "decision": "directplay"}]}]}]}, {})["audio_decision"] == "direct play"
    assert data["summary"] == {"streams": 2, "direct_plays": 1, "direct_streams": 0, "transcodes": 1, "bandwidth": 12320, "lan_bandwidth": 12000, "wan_bandwidth": 320}

    # both stop; the movie played long enough to be history, the paused track didn't play at all
    for playing in activity._playing.values():  # started ten minutes ago
        playing.started -= timedelta(minutes=10)
        playing.last_poll -= timedelta(minutes=10)
        if playing.last_paused is not None:  # the track has been paused all along
            playing.last_paused -= timedelta(minutes=10)
    plex.sessions = []
    configured.get("/api/v1/serverstats/activity")
    overview = configured.get("/api/v1/serverstats/overview", params={"days": 7}).json()
    assert overview["stream_types"] == {"direct play": 0, "copy": 0, "transcode": 1} and overview["streams_recorded"] == 1


def test_stop_a_stream(configured: TestClient, plex: FakePlexServer) -> None:  # noqa: F811
    """terminate_session: Plex stops the session and shows the viewer the message (or Tautulli's default)."""
    plex.sessions = [TRANSCODE]
    [movie] = configured.get("/api/v1/serverstats/activity").json()["sessions"]
    assert movie["session_id"] == "abc"
    assert configured.post("/api/v1/serverstats/activity/abc/stop", json={"message": "Bedtime"}).status_code == 204
    assert configured.post("/api/v1/serverstats/activity/abc/stop", json={}).status_code == 204
    assert plex.terminated == [("abc", "Bedtime"), ("abc", "The server owner has ended the stream.")]
    plex.plex_pass = False
    r = configured.post("/api/v1/serverstats/activity/abc/stop", json={})
    assert r.status_code == 502 and "Plex Pass" in r.json()["detail"]


def test_recorder_rules() -> None:
    """activity_processor: short movie plays and skipped tracks aren't history; paused time doesn't count."""
    activity.reset()
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    movie = activity.parse(TRANSCODE, {})
    assert activity.track([movie], t0) == []
    paused = {**movie, "state": "paused"}
    activity.track([paused], t0 + timedelta(seconds=60))
    activity.track([paused], t0 + timedelta(seconds=200))
    activity.track([movie], t0 + timedelta(seconds=260))  # paused from 60 s to 260 s
    [row] = activity.track([], t0 + timedelta(seconds=500))
    assert (row.paused_seconds, row.decision, row.platform) == (200, "transcode", "Android")
    activity.track([movie], t0)
    assert activity.track([], t0 + timedelta(seconds=100)) == []  # under two minutes: not logged
    activity.reset()


def test_images_only_from_the_library(configured: TestClient, plex: FakePlexServer) -> None:  # noqa: F811
    r = configured.get("/api/v1/serverstats/image", params={"path": "/library/metadata/101/thumb/1", "width": 100, "height": 150})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content.endswith(b"poster")
    assert configured.get("/api/v1/serverstats/image", params={"path": "/accounts"}).status_code == 404
    assert configured.get("/api/v1/serverstats/image", params={"path": "/library/../accounts"}).status_code == 404


def test_not_linked(admin_client: TestClient) -> None:
    data = admin_client.get("/api/v1/serverstats/activity").json()
    assert data["configured"] is False and data["sessions"] == []
    assert admin_client.get("/api/v1/serverstats/overview").json()["plays"] == 0


def test_names_from_settings_users_win_everywhere(admin_client: TestClient) -> None:
    """A Mastarr user's name (Settings > Users) is the name of their Plex account in Now Playing and Server Stats, and
    renaming someone in Server Stats renames the user; accounts that aren't users keep a nickname of their own."""
    from mastarr.db import session_scope
    from mastarr.models import User
    from mastarr.serverstats import history

    with session_scope() as db:
        db.add(User(user_type="plex", plex_id=2002, plex_username="movie_fan", display_name="Alex", permissions=0))
    with session_scope() as db:
        assert history.nicknames(db) == {"2002": "Alex"}
        history.set_nickname(db, 2002, "Sam")
        history.set_nickname(db, 3003, "Neighbour")
    with session_scope() as db:
        assert db.query(User).filter_by(plex_id=2002).one().display_name == "Sam"
        assert history.nicknames(db) == {"2002": "Sam", "3003": "Neighbour"}
        history.set_nickname(db, 2002, "")
    with session_scope() as db:
        assert db.query(User).filter_by(plex_id=2002).one().display_name is None and history.nicknames(db) == {"3003": "Neighbour"}


async def test_now_playing_reuses_a_recent_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every open dashboard asks for Now Playing: a poll from the last few seconds answers them all."""
    activity.reset()
    polls: list[int] = []

    async def poll() -> list[dict]:
        polls.append(1)
        activity.current[:] = [{"session_key": str(len(polls))}]
        activity._polled = time.monotonic()
        return list(activity.current)

    monkeypatch.setattr(activity, "poll", poll)
    monkeypatch.setattr(activity, "RECENT", 10.0)
    assert await activity.recent() == [{"session_key": "1"}]
    assert await activity.recent() == [{"session_key": "1"}]
    assert len(polls) == 1
    monkeypatch.setattr(activity, "_polled", time.monotonic() - 11)
    assert await activity.recent() == [{"session_key": "2"}]
    activity.reset()


def test_plays_take_the_streams_recorded_for_them(admin_client: TestClient) -> None:
    """Viewers > History says how each play streamed: the streams Mastarr recorded of the same item by the same account
    since its play of it before, the one that changed the most standing for it; none recorded, none to say."""
    from mastarr.db import session_scope
    from mastarr.models import PlexPlayRow, PlexStreamRow
    from mastarr.serverstats import history

    now = datetime.now(UTC)

    def ago(minutes: int) -> datetime:
        return now - timedelta(minutes=minutes)

    def stream(key: str, started: int, stopped: int, decision: str, account: int = 22) -> PlexStreamRow:
        return PlexStreamRow(
            session_key="1", started=ago(started), stopped=ago(stopped), account_id=account, media_type="movie", rating_key=key, title=key, decision=decision,
            video_decision=decision, audio_decision="copy", source_resolution="4K", stream_resolution="1080p" if decision == "transcode" else "4K", player="TV",
        )

    with session_scope() as db:
        db.add_all([
            PlexPlayRow(id=1, viewed_at=ago(300), account_id=22, media_type="movie", rating_key="1", title="Before recording"),
            PlexPlayRow(id=2, viewed_at=ago(65), account_id=22, media_type="movie", rating_key="10", title="Two sittings"),
            PlexPlayRow(id=3, viewed_at=ago(50), account_id=22, media_type="movie", rating_key="20", title="Not recorded"),
            PlexPlayRow(id=5, viewed_at=ago(100), account_id=22, media_type="movie", rating_key="40", title="Logged twice"),
            PlexPlayRow(id=6, viewed_at=ago(92), account_id=22, media_type="movie", rating_key="40", title="Logged twice"),
            stream("40", 150, 90, "copy"),  # Plex logged it watched, then again near the end
            stream("10", 200, 190, "transcode"),  # stopped partway ...
            stream("10", 120, 60, "direct play"),  # ... and finished another day
            stream("10", 30, 5, "copy"),  # watching it again: the next play's
            stream("20", 80, 40, "transcode", account=33),  # someone else's
        ])
    with session_scope() as db:
        history.match_streams(db)
    with session_scope() as db:
        db.add(PlexPlayRow(id=4, viewed_at=ago(10), account_id=22, media_type="movie", rating_key="30", title="Recorded after"))
        history.match_streams(db)  # imported before its stream was recorded: matched again when it is
        db.add(stream("30", 40, 8, "direct play"))
        db.flush()
        history.match_streams(db)

    records = {r["title"]: r["stream"] for r in admin_client.get("/api/v1/serverstats/history").json()["records"]}
    assert records["Before recording"] is None and records["Not recorded"] is None
    assert records["Two sittings"] is not None and (records["Two sittings"]["decision"], records["Two sittings"]["stream_resolution"]) == ("transcode", "1080p")
    assert records["Recorded after"] is not None and records["Recorded after"]["decision"] == "direct play"
    twice = [r for r in admin_client.get("/api/v1/serverstats/history", params={"stream": "copy"}).json()["records"] if r["title"] == "Logged twice"]
    assert len(twice) == 2
    transcoded = admin_client.get("/api/v1/serverstats/history", params={"stream": "transcode"}).json()
    assert [r["title"] for r in transcoded["records"]] == ["Two sittings"]
    [user] = [u for u in admin_client.get("/api/v1/serverstats/users", params={"days": 0}).json() if u["id"] == 22]
    assert user["streams"] == {"direct play": 1, "copy": 2, "transcode": 1}


def test_why_a_stream_is_transcoded() -> None:
    """Mastarr: the reasons Now Playing shows for a transcode, read off the file and what's sent."""
    from mastarr.serverstats.activity import why

    source = {"resolution": "4k", "container": "mkv", "video_codec": "hevc", "audio_codec": "truehd"}
    stream = {"resolution": "1080p", "container": "mpegts", "video_codec": "h264", "audio_codec": "aac"}
    t = {"sourceVideoCodec": "hevc", "videoCodec": "h264", "sourceAudioCodec": "truehd", "audioCodec": "aac", "audioChannels": "2"}
    reasons = why("transcode", "transcode", {"codec": "pgs", "decision": "burn"}, t, source, stream, {"channels": 8}, "wan", True)
    assert reasons == [
        "PGS subtitles are burned into the picture: the player can't show them itself",
        "The player can't play HEVC video, so it's converted to H264",
        "Lowered from 4k to 1080p by Plex's relay, which caps the speed",
        "The player can't play TRUEHD audio (8 channels, sent as 2), so it's converted to AAC",
    ]
    same = {**stream, "container": "mkv"}
    assert why("copy", "direct play", None, {"container": "mpegts"}, same, stream, None, "lan", False) == ["Only the container changes (MKV to MPEGTS): the picture and sound are sent as they are"]
    assert why("transcode", "copy", None, {}, stream, stream, None, "lan", False) == ["The video's bitrate is more than the player's quality setting allows"]
