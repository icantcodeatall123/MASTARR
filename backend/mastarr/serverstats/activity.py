"""Server Stats > Now Playing and the stream recorder.

Ported from Tautulli plexpy/pmsconnect.py (get_current_activity, get_session_each: the user, player, session and
transcode details, the video and audio decisions, the combined transcode decision, the stream resolution) and
plexpy/activity_pinger.py + activity_processor.py (a stream is history once it stops; paused time doesn't count; movie
and episode plays under LOGGING_IGNORE_INTERVAL aren't logged, nor skipped tracks), trimmed to what Mastarr shows.
TODO(ref): Tautulli keeps streams in progress in its database and groups resumed plays; Mastarr keeps them in memory,
so a restart mid-stream loses that stream, and every resume is its own row. Tautulli's websocket, notifications,
buffer warnings and stream termination aren't ported.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from mastarr.indexers.base import db_call
from mastarr.models import PlexStreamRow
from mastarr.plex import service as plex_service
from mastarr.realtime import broker
from mastarr.serverstats import history

log = logging.getLogger(__name__)

# common.py
PLATFORM_NAME_OVERRIDES = {
    "Konvergo": "Plex Media Player",
    "Mystery 3": "Playstation 3",
    "Mystery 4": "Playstation 4",
    "Mystery 5": "Xbox 360",
    "WebMAF": "Playstation 4",
    "windows": "Windows",
    "osx": "macOS",
    "macos": "macOS",
}
VIDEO_RESOLUTION_OVERRIDES = {"sd": "SD", "2k": "2K", "4k": "4K"}
LOGGING_IGNORE_INTERVAL = 120  # config.py: movie and episode plays shorter than this (seconds) aren't history
TRACK_SKIPPED = 15  # activity_processor: a track played under this many seconds (of one 30 s or longer) was skipped
SOURCE_CACHE = 500  # source media looked up per rating key, kept for the streams that follow

CATEGORIES = ("movies", "tv", "music", "live", "other")


def category(media_type: str, live: bool = False) -> str:
    """The stats' categories: Tautulli's TV, Movies, Music and Live TV, plus everything else (photos, clips, ...)."""
    if live:
        return "live"
    return {"movie": "movies", "episode": "tv", "track": "music"}.get(media_type, "other")


def _flag(value: Any) -> bool:
    return value in (True, 1, "1", "true")


def _int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _stream(streams: list[dict[str, Any]], kind: int) -> dict[str, Any] | None:
    """The selected stream of a kind (1 video, 2 audio, 3 subtitles), else the first."""
    matching = [s for s in streams if _int(s.get("streamType")) == kind]
    return next((s for s in matching if _flag(s.get("selected"))), matching[0] if matching else None)


def _decision(stream: dict[str, Any] | None) -> str | None:
    """A stream's decision: transcode, copy, or direct play (Plex writes "directplay", or nothing)."""
    if stream is None:
        return None
    return str(stream.get("decision") or "direct play").replace("directplay", "direct play")


def _resolution(media: dict[str, Any], video: dict[str, Any] | None) -> str | None:
    if video is not None and _int(video.get("width")) >= 3840:
        value = "4k"
    else:
        value = str(media.get("videoResolution") or "").lower().rstrip("ip")
    if not value:
        return None
    scan = str((video or {}).get("scanType") or "")[:1] or "p"
    return VIDEO_RESOLUTION_OVERRIDES.get(value, value + scan)


def _thumb(item: dict[str, Any]) -> str | None:
    """The poster to show: a show's for an episode, an album's for a track."""
    if item.get("type") == "episode":
        return item.get("grandparentThumb") or item.get("thumb")
    if item.get("type") == "track":
        return item.get("parentThumb") or item.get("grandparentThumb") or item.get("thumb")
    return item.get("thumb") or item.get("art")


def _upper(value: Any) -> str:
    return str(value or "").upper() or "?"


def why(
    video_decision: str | None,
    audio_decision: str | None,
    subtitles: dict[str, Any] | None,
    transcode: dict[str, Any] | None,
    source: dict[str, Any],
    stream: dict[str, Any],
    source_audio: dict[str, Any] | None,
    location: str,
    relayed: bool,
) -> list[str]:
    """Mastarr: why a stream isn't played as it is, in plain words, from what Plex reports (it gives no reasons, so
    they're read off the differences between the file and what's sent, as Plex's own dashboard shows them)."""
    t = transcode or {}
    out: list[str] = []
    burn = _decision(subtitles) == "burn"
    if burn:
        out.append(f"{_upper((subtitles or {}).get('codec'))} subtitles are burned into the picture: the player can't show them itself")
    if video_decision == "transcode":
        src_codec, dst_codec = t.get("sourceVideoCodec") or source.get("video_codec"), t.get("videoCodec") or stream.get("video_codec")
        src_res, dst_res = source.get("resolution"), stream.get("resolution")
        codec = bool(src_codec and dst_codec and str(src_codec).lower() != str(dst_codec).lower())
        lowered = bool(src_res and dst_res and src_res != dst_res)
        if codec:
            out.append(f"The player can't play {_upper(src_codec)} video, so it's converted to {_upper(dst_codec)}")
        if lowered:
            limit = "Plex's relay, which caps the speed" if relayed else "the remote quality setting or the connection" if location != "lan" else "the player's quality setting"
            out.append(f"Lowered from {src_res} to {dst_res} by {limit}")
        if not (codec or lowered or burn):
            limit = "Plex's relay" if relayed else "the remote quality setting" if location != "lan" else "the player's quality setting"
            out.append(f"The video's bitrate is more than {limit} allows")
    if audio_decision == "transcode":
        src, dst = t.get("sourceAudioCodec") or source.get("audio_codec"), t.get("audioCodec") or stream.get("audio_codec")
        channels, to_channels = _int((source_audio or {}).get("channels")), _int(t.get("audioChannels"))
        ch = f" ({channels} channels{f', sent as {to_channels}' if to_channels and to_channels != channels else ''})" if channels else ""
        out.append(f"The player can't play {_upper(src)} audio{ch}, so it's converted to {_upper(dst)}")
    if not out and "copy" in (video_decision, audio_decision):
        src, dst = source.get("container"), t.get("container") or stream.get("container")
        out.append(f"Only the container changes ({_upper(src)} to {_upper(dst)}): the picture and sound are sent as they are")
    return out


def parse(item: dict[str, Any], sources: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """get_session_each: one session as the Now Playing page shows it."""
    user, player, session = item.get("User") or {}, item.get("Player") or {}, item.get("Session") or {}
    transcode = item.get("TranscodeSession")
    media = (item.get("Media") or [{}])[0]
    part = (media.get("Part") or [{}])[0]
    streams = part.get("Stream") or []
    video, audio, subtitles = _stream(streams, 1), _stream(streams, 2), _stream(streams, 3)
    video_decision, audio_decision = _decision(video), _decision(audio)
    live = _flag(item.get("live"))
    if live and transcode:  # overrides for live sessions
        video_decision, audio_decision = transcode.get("videoDecision") or video_decision, transcode.get("audioDecision") or audio_decision
    decisions = {video_decision, audio_decision}
    decision = "transcode" if "transcode" in decisions else "copy" if "copy" in decisions else "direct play"

    platform = str(player.get("platform") or "")
    platform = PLATFORM_NAME_OVERRIDES.get(platform, platform) or ("DLNA" if player.get("product") == "DLNA" else "")
    local = _flag(player.get("local"))
    location = session.get("location") or ("lan" if local else "wan")
    relayed = _flag(player["relayed"]) if "relayed" in player else location != "lan" and str(player.get("remotePublicAddress") or "") == "127.0.0.1"
    rating_key = str(item.get("ratingKey") or "")
    source = sources.get(rating_key) or {}
    source_media = (source.get("Media") or [{}])[0]
    source_video = _stream(((source_media.get("Part") or [{}])[0]).get("Stream") or [], 1)
    source_audio = _stream(((source_media.get("Part") or [{}])[0]).get("Stream") or [], 2) or audio
    duration = _int(item.get("duration") or media.get("duration"))
    offset = _int(item.get("viewOffset"))
    media_type = str(item.get("type") or "")
    source_info = {
        "resolution": _resolution(source_media, source_video) if source_media else None,
        "container": source_media.get("container"),
        "video_codec": source_media.get("videoCodec"),
        "audio_codec": source_media.get("audioCodec"),
        "bitrate": _int(source_media.get("bitrate")) or None,
    }
    stream_info = {
        "resolution": _resolution(media, video) if media_type in ("movie", "episode", "clip") else None,
        "container": (transcode or {}).get("container") or media.get("container"),
        "video_codec": (transcode or {}).get("videoCodec") or (video or {}).get("codec"),
        "audio_codec": (transcode or {}).get("audioCodec") or (audio or {}).get("codec"),
        "bitrate": _int(media.get("bitrate")) or None,
    }
    return {
        "session_key": str(item.get("sessionKey") or ""),
        "session_id": str(session.get("id") or "") or None,  # what Plex needs to stop it
        "rating_key": rating_key,
        "grandparent_rating_key": str(item.get("grandparentRatingKey") or "") or None,  # an episode's show
        "media_type": media_type,
        "category": category(media_type, live),
        "live": live,
        "title": item.get("title") or "",
        "grandparent_title": item.get("grandparentTitle"),
        "parent_title": item.get("parentTitle"),
        "season": _int(item.get("parentIndex")) if item.get("parentIndex") is not None else None,
        "episode": _int(item.get("index")) if item.get("index") is not None and media_type == "episode" else None,
        "year": _int(item.get("year")) or None,
        "thumb": _thumb(item),
        "library_section_id": _int(item.get("librarySectionID")) or None,
        "library": item.get("librarySectionTitle"),
        "duration": duration,
        "view_offset": offset,
        "progress": round(offset * 100 / duration) if duration else 0,
        "state": player.get("state") or "playing",
        "user": {"id": _int(user.get("id")), "name": user.get("title") or "", "thumb": user.get("thumb")},
        "player": {
            "title": player.get("title") or player.get("product") or "",
            "product": player.get("product") or "",
            "platform": platform,
            "device": player.get("device") or "",
            "ip": str(player.get("address") or "").split("::ffff:")[-1],
            "location": location,
            "local": local,
            "relayed": relayed,
            "secure": _flag(player["secure"]) if "secure" in player else None,
        },
        "decision": decision,
        "video_decision": video_decision,
        "audio_decision": audio_decision,
        "subtitle_decision": _decision(subtitles),
        "source": source_info,
        "stream": stream_info,
        "subtitle_codec": (subtitles or {}).get("codec"),
        "why": why(video_decision, audio_decision, subtitles, transcode, source_info, stream_info, source_audio, location, relayed),
        "transcode": (
            {
                "speed": round(float(transcode.get("speed") or 0), 1),
                "progress": round(float(transcode.get("progress") or 0)),
                "throttled": _flag(transcode.get("throttled")),
                "hardware": _flag(transcode.get("transcodeHwFullPipeline")) or bool(transcode.get("transcodeHwEncoding")),
                "hw_decoding": bool(transcode.get("transcodeHwDecoding")),
                "hw_encoding": bool(transcode.get("transcodeHwEncoding")),
            }
            if transcode
            else None
        ),
        "bandwidth": _int(session.get("bandwidth")) or None,  # kbps
    }


# -- the recorder ----------------------------------------------------------------------------------------------------


@dataclass
class _Playing:
    started: datetime
    last_poll: datetime
    state: str
    paused_seconds: float = 0.0
    last_paused: datetime | None = None  # set_session_last_paused: when it was first seen paused, until it resumes
    snapshot: dict[str, Any] = field(default_factory=dict)


_playing: dict[str, _Playing] = {}  # session key + rating key (the next episode is a new stream) -> its progress
_sources: dict[str, dict[str, Any]] = {}
current: list[dict[str, Any]] = []  # the last poll's sessions
_polled = 0.0  # time.monotonic() of the last poll
RECENT = 10.0  # seconds a poll answers Now Playing for (every open dashboard asks, and the scheduled recorder polls)


def reset() -> None:
    """Tests."""
    global _polled
    _playing.clear()
    _sources.clear()
    current.clear()
    _polled = 0.0


def polled_within(seconds: float) -> bool:
    return _polled > 0 and time.monotonic() - _polled < seconds


async def recent() -> list[dict[str, Any]]:
    """The sessions of a poll from the last few seconds, else a new poll."""
    if time.monotonic() - _polled < RECENT:
        return list(current)
    return await poll()


def track(sessions: list[dict[str, Any]], now: datetime) -> list[PlexStreamRow]:
    """activity_pinger: note what's playing; the streams that stopped since the last poll, as history rows."""
    seen = set()
    for s in sessions:
        key = f"{s['session_key']}:{s['rating_key']}"
        seen.add(key)
        playing = _playing.get(key)
        if playing is None:
            playing = _playing[key] = _Playing(started=now, last_poll=now, state=s["state"], snapshot=s)
        paused = s["state"] == "paused"
        if paused and playing.last_paused is None:
            playing.last_paused = now
        elif not paused and playing.last_paused is not None:  # resumed: the pause adds to paused_counter
            playing.paused_seconds += (now - playing.last_paused).total_seconds()
            playing.last_paused = None
        playing.state, playing.last_poll, playing.snapshot = s["state"], now, s
    rows = []
    for key in [k for k in _playing if k not in seen]:
        playing = _playing.pop(key)
        row = _history_row(playing, now)
        if row is not None:
            rows.append(row)
    return rows


def _history_row(playing: _Playing, stopped: datetime) -> PlexStreamRow | None:
    """write_session_history, with its rules for what isn't worth logging."""
    s = playing.snapshot
    if playing.last_paused is not None:  # stopped while paused
        playing.paused_seconds += (stopped - playing.last_paused).total_seconds()
    played = (stopped - playing.started).total_seconds() - playing.paused_seconds
    if s["media_type"] in ("movie", "episode") and played < LOGGING_IGNORE_INTERVAL:
        return None
    if s["media_type"] == "track" and played < TRACK_SKIPPED and s["duration"] >= 30_000:
        return None
    return PlexStreamRow(
        session_key=s["session_key"],
        started=playing.started,
        stopped=stopped,
        paused_seconds=int(playing.paused_seconds),
        account_id=s["user"]["id"],
        user_name=s["user"]["name"],
        media_type=s["media_type"],
        live=s["live"],
        rating_key=s["rating_key"] or None,
        title=s["title"],
        grandparent_title=s["grandparent_title"],
        parent_title=s["parent_title"],
        library_section_id=s["library_section_id"],
        player=s["player"]["title"],
        product=s["player"]["product"],
        platform=s["player"]["platform"],
        location=s["player"]["location"],
        decision=s["decision"],
        video_decision=s["video_decision"],
        audio_decision=s["audio_decision"],
        source_resolution=s["source"]["resolution"],
        stream_resolution=s["stream"]["resolution"],
        bandwidth=s["bandwidth"],
        duration=s["duration"] or None,
        view_offset=s["view_offset"] or None,
    )


async def poll() -> list[dict[str, Any]]:
    """What's playing now (Server Stats > Now Playing), recording the streams that stopped. Raises PlexNotConfigured or
    PlexServerError."""
    server = await db_call(plex_service.server_for)
    items = await server.sessions()
    missing = sorted({str(i.get("ratingKey")) for i in items if i.get("ratingKey") and str(i.get("ratingKey")) not in _sources})
    if missing:  # the source media (what's in the library), for "1080p, transcoded to 720p"
        for meta in await server.metadata_many(missing[:50]):
            _sources[str(meta.get("ratingKey"))] = {"Media": (meta.get("Media") or [])[:1]}
        while len(_sources) > SOURCE_CACHE:
            _sources.pop(next(iter(_sources)))
    sessions = [parse(i, _sources) for i in items]
    names = await db_call(history.nicknames)
    for s in sessions:  # the names you gave people, here and in the streams recorded
        s["user"]["name"] = names.get(str(s["user"]["id"])) or s["user"]["name"]
    rows = track(sessions, datetime.now(UTC))
    if rows:

        def write(db: Any) -> None:
            db.add_all(rows)
            db.flush()
            history.match_streams(db)  # the play it finished may be imported already

        await db_call(write)
    global _polled
    changed = len(sessions) != len(current) or bool(rows)
    current[:] = sessions
    _polled = time.monotonic()
    if changed:
        broker.publish("serverstats.activity", {"streams": len(sessions)}, audience="admin")
    return sessions


async def poll_task() -> None:
    """The scheduled recorder (Settings > Schedules: Record Plex streams)."""
    try:
        await poll()
    except plex_service.PlexNotConfigured:
        return
    except Exception as e:  # noqa: BLE001 - Plex down: the next poll tries again
        log.debug("Couldn't read Plex activity: %s", e)
