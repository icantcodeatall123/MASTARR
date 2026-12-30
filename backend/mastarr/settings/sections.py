"""Settings sections: one Pydantic model per section, stored as JSON."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from mastarr.auth.permissions import DEFAULT_USER_PERMISSIONS

# Marks a string field as a secret: encrypted at rest, masked in API responses.
Secret = Annotated[str, Field(json_schema_extra={"secret": True})]


# Time zone abbreviations people type for a zone (Settings > General kept a free text field once)
_ZONE_ABBREVIATIONS = {
    "EST": "America/New_York", "EDT": "America/New_York", "CST": "America/Chicago", "CDT": "America/Chicago",
    "MST": "America/Denver", "MDT": "America/Denver", "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles",
    "AKST": "America/Anchorage", "AKDT": "America/Anchorage", "HST": "Pacific/Honolulu", "GMT": "UTC", "UTC": "UTC", "Z": "UTC",
    "BST": "Europe/London", "WET": "Europe/Lisbon", "CET": "Europe/Paris", "CEST": "Europe/Paris", "EET": "Europe/Athens",
    "EEST": "Europe/Athens", "MSK": "Europe/Moscow", "IST": "Asia/Kolkata", "JST": "Asia/Tokyo", "KST": "Asia/Seoul",
    "AEST": "Australia/Sydney", "AEDT": "Australia/Sydney", "ACST": "Australia/Adelaide", "AWST": "Australia/Perth",
    "NZST": "Pacific/Auckland", "NZDT": "Pacific/Auckland",
}  # fmt: skip


def local_zone() -> str:
    """This computer's IANA time zone (TZ, then the system's), else UTC."""
    try:
        import tzlocal

        return os.environ.get("TZ") or tzlocal.get_localzone_name() or "UTC"
    except Exception:  # noqa: BLE001
        return "UTC"


def time_zone(value: object) -> str:
    """An IANA zone name from what was stored or sent: an abbreviation becomes its zone, anything unknown this
    computer's zone. Never raises, so a bad stored value can't reset the rest of Settings > General."""
    from zoneinfo import ZoneInfo

    text = str(value or "").strip()
    text = _ZONE_ABBREVIATIONS.get(text.upper(), text)
    try:
        ZoneInfo(text)
        return text
    except (ValueError, KeyError, OSError):
        return local_zone()


class GeneralSettings(BaseModel):
    instance_name: str = Field(
        "Mastarr",
        min_length=1,
        max_length=64,
        title="Instance name",
        description="The name the sidebar and the sign-in page show. Your own name (or logo) puts 'A Mastarr System' under it.",
    )
    application_url: str = Field("", title="Application URL", description="External URL, used in notification links. Optional.")
    log_level: str = Field("info", title="Log level", json_schema_extra={"enum": ["trace", "debug", "info", "warning", "error"]})
    timezone: str = Field(
        default_factory=local_zone,
        title="Time zone",
        description="Release dates from indexers are read in it.",
        json_schema_extra={"widget": "timezone"},
    )
    language: Literal["en", "zh", "hi", "es", "ar", "fr", "bn", "pt", "ru", "ur", "fa"] = Field(
        "en",
        title="Language",
        description="The app's language for everyone; each person can pick their own on their profile. The User Guide stays in English.",
        json_schema_extra={"widget": "language"},
    )
    api_key: Secret = Field("", title="API key", json_schema_extra={"secret": True, "readonly": True})
    # which media servers Mastarr works with (first-run setup asks): sign-in buttons, settings pages, Server Stats
    use_plex: bool = Field(True, title="Use Plex")
    use_jellyfin: bool = Field(False, title="Use Jellyfin")

    @field_validator("timezone", mode="before")
    @classmethod
    def _time_zone(cls, value: object) -> str:
        return time_zone(value)


class QuotaDefault(BaseModel):
    # Seerr MainSettings.defaultQuotas: { quotaLimit?, quotaDays? }; 0/None means unlimited.
    quota_limit: int | None = Field(None, ge=0)
    quota_days: int | None = Field(None, ge=1)


class UserDefaultSettings(BaseModel):
    default_permissions: int = Field(DEFAULT_USER_PERMISSIONS, title="Default permissions for new users")
    movie_quota: QuotaDefault = Field(default_factory=QuotaDefault, title="Default movie quota")
    tv_quota: QuotaDefault = Field(default_factory=QuotaDefault, title="Default series quota")


class MetadataSettings(BaseModel):
    tmdb_api_key: Secret = Field("", title="TMDB API key", description="v3 key or v4 read access token. Overrides the TMDB_API_KEY env var when set.")
    certification_country: str = Field("US", min_length=2, max_length=2, title="Certification country")
    language: str = Field("en", title="Metadata language")


class DownloadClientsConfig(BaseModel):
    """Radarr Settings > Download Clients (global part): completed and failed download handling."""

    queue_poll_interval: int = Field(10, ge=2, le=300, title="Queue refresh interval", description="Seconds between qBittorrent checks while something is downloading (Settings > Schedules has the idle one).")
    enable_completed_download_handling: bool = Field(
        True, title="Completed download handling", description="Automatically import completed downloads from the download client."
    )
    auto_redownload_failed: bool = Field(True, title="Redownload failed", description="Automatically search for and attempt to download a different release.")
    speed_schedule: bool = Field(
        False,
        title="Speed schedule",
        description="Turn the download client's alternative speed limits on during these hours and off after them (they can be faster than its usual limits). qBittorrent and Transmission only.",
    )
    speed_schedule_start: str = Field("08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", title="Slow from", json_schema_extra={"widget": "time"})
    speed_schedule_end: str = Field(
        "23:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$", title="Until", description="Earlier than the start: until the next morning.", json_schema_extra={"widget": "time"}
    )
    speed_schedule_days: list[int] = Field(
        default_factory=lambda: [0, 1, 2, 3, 4, 5, 6], title="On", description="The days it starts on, Monday first.", json_schema_extra={"widget": "weekdays"}
    )
    slow_download_kbps: int = Field(1000, ge=0, le=10_000_000, title="Alternative download limit (KB/s)", description="0: no limit.")
    slow_upload_kbps: int = Field(200, ge=0, le=10_000_000, title="Alternative upload limit (KB/s)", description="0: no limit.")
    auto_redownload_failed_from_interactive_search: bool = Field(
        True,
        title="Redownload failed from interactive search",
        description="Automatically search for and attempt to download a different release when the failed release was grabbed from interactive search.",
    )


class IndexerOptions(BaseModel):
    """Radarr Settings > Indexers > Options: the values the decision engine reads (IConfigService).

    Usenet-only options (minimum age, retention) are left out.
    """

    rss_sync_interval: int = Field(
        15,
        ge=0,
        le=120,
        title="RSS sync interval (minutes)",
        description="Interval in minutes. Set to zero to disable (this will stop all automatic release grabbing). Minimum 10.",
    )

    prefer_indexer_flags: bool = Field(False, title="Prefer indexer flags", description="Prioritize releases with special flags.")
    availability_delay: int = Field(
        0,
        ge=-365,
        le=365,
        title="Movie delay (days)",
        description="Radarr's availability delay: automatic grabs wait this many days after a movie reaches its minimum availability (in theaters, or out on digital or disc), so better releases have time to appear. Negative searches earlier. Searches you start yourself aren't held.",
    )
    episode_search_delay: int = Field(
        0,
        ge=0,
        le=720,
        title="Episode delay (hours)",
        description="Automatic grabs wait this many hours after an episode airs, so better releases have time to appear. Searches you start yourself aren't held.",
    )
    research_window: int = Field(
        30,
        ge=0,
        le=3650,
        title="Search again for titles out in the last (days)",
        description="The scheduled search for released titles that aren't downloaded yet (Settings > Schedules) covers titles out within this many days, after the delays above. 0 covers every missing title, which can mean many indexer searches.",
    )
    missing_search_limit: int = Field(
        5,
        ge=0,
        le=100,
        title="Remove missing movies after (searches)",
        description="A monitored movie with no file, released before this year, is removed from the library after this many searches find nothing to grab for it (scheduled ones, re-searches after a failed download and ones you start; not Interactive Search). Nothing on disk is touched, the admins get an alert naming what was removed, and a monitored collection or a followed person won't add it back. A grab or an import starts the count again. Wanted > Missing shows each movie's count. 0 never removes.",
    )
    upgrade_batch: int = Field(
        100,
        ge=1,
        le=5000,
        title="Upgrade searches per run",
        description="How many movies, and how many seasons, the scheduled search for upgrades (Settings > Schedules) looks for each time it runs, those searched longest ago first. Each is at least one indexer search.",
    )
    upgrade_search_limit: int = Field(
        3,
        ge=0,
        le=50,
        title="Stop looking for an upgrade after (searches)",
        description="A movie or episode below its profile's cutoff is searched this many times without an upgrade (by the scheduled search, or from Wanted > Cutoff Unmet), then the scheduled search leaves it alone and it's listed under Wanted > Cutoff Unmet's Not upgrading, with a lower profile to change to. When the scheduled search stops, it's also listed in the alerts. A new file or a changed profile starts the count again. 0 never stops (Not upgrading then lists titles after 3).",
    )
    allow_hardcoded_subs: bool = Field(False, title="Allow hardcoded subs", description="Detected hardcoded subs will be automatically downloaded.")
    whitelisted_hardcoded_subs: str = Field("", title="Whitelisted subtitle tags", description="Subtitle tags set here will not be considered hardcoded. Comma-separated.")
    reject_upscaled: bool = Field(
        True, title="Skip upscaled releases", description="Releases made bigger than their source (Upscaled, AI upscale, Regrade in the name) aren't grabbed: they look no better than the source."
    )
    reject_3d: bool = Field(True, title="Skip 3D releases", description="3D releases (3D, SBS, Half-OU in the name) aren't grabbed: they play badly on a normal screen.")

    @field_validator("rss_sync_interval")
    @classmethod
    def _rss_interval(cls, value: int) -> int:
        # IndexerConfigController: 0 (disabled) or between 10 and 120 minutes
        if value != 0 and not 10 <= value <= 120:
            raise ValueError("Must be 0 (disabled) or between 10 and 120 minutes")
        return value


class MediaManagementSettings(BaseModel):
    """Radarr/Sonarr Settings > Media Management (IConfigService values). Root folders and naming have their own pages.

    TODO(ref): recycle bin (deferred), file dates, permissions and script import aren't offered.
    """

    create_empty_movie_folders: bool = Field(False, title="Create empty movie folders", description="Create missing movie folders during disk scan.")
    create_empty_series_folders: bool = Field(False, title="Create empty series folders", description="Create missing series folders during disk scan.")
    delete_empty_folders: bool = Field(False, title="Delete empty folders", description="Delete empty movie folders during disk scan and when movie files are deleted.")
    skip_free_space_check_when_importing: bool = Field(
        False, title="Skip free space check", description="Use when Mastarr is unable to detect free space of your root folder."
    )
    minimum_free_space_when_importing: int = Field(
        100, ge=0, title="Minimum free space (MB)", description="Prevent import if it would leave less than this amount of disk space available."
    )
    copy_using_hardlinks: bool = Field(
        True,
        title="Use hardlinks instead of copy",
        description="Hardlinks let Mastarr import seeding torrents to the movie folder without taking extra disk space. They only work when the download and the library are on the same volume.",
    )
    copied_download_handling: Literal["keep", "remove", "seeding_goals"] = Field(
        "seeding_goals",
        title="Downloads that had to be copied",
        description="When the import can't hardlink (hardlinks off, or the download and the library on different drives), it copies the file and the download takes the space twice. Keep: leave it in qBittorrent. Remove after import: remove the torrent and its files once the copy is complete. Remove after seeding: once it reaches the seeding goals in Settings > Download Clients.",
        json_schema_extra={"enum_labels": {"keep": "Keep seeding", "remove": "Remove after import", "seeding_goals": "Remove after seeding"}},
    )
    analyse_video_files: bool = Field(
        True,
        title="Analyze video files",
        description="Read the codecs, resolution, HDR, audio and subtitles from video files (for naming, the poster details and subtitles).",
    )
    import_extra_files: bool = Field(True, title="Import extra files", description="Import matching extra files (subtitles) after importing a movie file.")
    unpack_archives: bool = Field(
        True,
        title="Unpack archives (RAR, etc.)",
        description="A download that comes as RAR archives (or ZIP, 7-Zip) is unpacked in its folder, the video imported, and the unpacked copy deleted; the archives keep seeding.",
    )
    reject_unsafe_downloads: bool = Field(
        True,
        title="Reject unsafe downloads",
        description="A download with an executable or a shortcut in it (inside its archives too), or a password-protected archive, fails: it's blocklisted and another release is searched for.",
    )
    reject_runtime_mismatch: bool = Field(
        True,
        title="Reject wrong runtimes",
        description="A downloaded video far shorter than the title (under 60% of its runtime: a trailer, a sample or the wrong film) fails the same way. Needs Analyze video files.",
    )
    reject_missing_audio_language: bool = Field(
        True,
        title="Reject missing audio language",
        description="A downloaded video whose audio is in none of the languages Foreign titles' audio allows fails the same way. Audio without a language tag passes. Needs Analyze video files.",
    )
    foreign_audio: Literal["original", "dubbed"] = Field(
        "original",
        title="Foreign titles' audio",
        description="Original language is fine: audio in your languages, the title's original language or any language spoken in it (TMDB's) passes. Only with audio in your languages: a foreign film needs a dub.",
        json_schema_extra={"enum_labels": {"original": "Original language is fine", "dubbed": "Only with audio in your languages"}},
    )
    audio_languages: list[str] = Field(
        default_factory=lambda: ["en"],
        title="Your languages",
        description="The languages you watch in; a quality profile set to one language uses that one instead.",
        json_schema_extra={"widget": "languages"},
    )
    extra_file_extensions: str = Field(
        "srt,ass,ssa,sub,idx,vtt", title="Extra file extensions", description="Comma separated list of extra files to import, e.g. 'srt,sub'."
    )
    auto_unmonitor_previously_downloaded_movies: bool = Field(
        False, title="Unmonitor deleted movies", description="Movies deleted from disk are automatically unmonitored."
    )
    auto_unmonitor_previously_downloaded_episodes: bool = Field(
        False, title="Unmonitor deleted episodes", description="Episodes deleted from disk are automatically unmonitored."
    )
    late_moves_at: str = Field(
        "03:00",
        pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
        title="Late-night folder moves",
        description=(
            "When folder moves you put off (Edit on the Movies and TV pages, Move the files: Late night) run, and when a move that "
            "failed because a file was in use (someone watching from that folder) tries again, up to three nights. Pick a time "
            "nobody's watching: Plex scans the moved folders then too."
        ),
        json_schema_extra={"widget": "time"},
    )
    kodi_metadata: bool = Field(
        False,
        title="Write Kodi metadata",
        description="Write .nfo files and artwork (poster.jpg, fanart.jpg, season posters) next to the media for Kodi, Jellyfin and Emby, after each import; System > Tasks writes them for the whole library. Plex doesn't need them.",
    )
    unmonitor_finished_series: bool = Field(
        True,
        title="Unmonitor finished series",
        description="A series that has ended is unmonitored once every episode is on disk at its profile's cutoff, so nothing more is searched for it (after Mediarium).",
    )
    season_pack_upgrade: Literal["all", "threshold", "any"] = Field(
        "all",
        title="Allow season pack upgrades",
        description=(
            "When a season pack is grabbed for a season you already have files for. All episodes: it has to be an upgrade for "
            "every episode (a missing episode counts as one). A share of episodes: for at least the threshold below. Any episode: "
            "one is enough, even a single missing episode, and the profile's Upgrades allowed being off doesn't stop it; the "
            "pack replaces the files it's better than. Applies to every automatic grab (Sonarr's Allow Season Pack Upgrades)."
        ),
        json_schema_extra={"enum_labels": {"all": "All episodes", "threshold": "A share of episodes", "any": "Any episode"}},
    )
    season_pack_upgrade_threshold: float = Field(
        100.0,
        ge=0,
        le=100,
        title="Season pack upgrade threshold",
        description="With A share of episodes: the percent of a season pack's episodes it has to be an upgrade for (75: 6 of 8, 9 of 12, 18 of 24).",
        json_schema_extra={"parent": "season_pack_upgrade", "parent_value": "threshold"},
    )
    download_propers_and_repacks: Literal["preferAndUpgrade", "doNotUpgrade", "doNotPrefer"] = Field(
        "preferAndUpgrade",
        title="Propers and repacks",
        description="Whether or not to automatically upgrade to propers and repacks. Use 'Do not prefer' to sort by custom format score over propers and repacks.",
        json_schema_extra={"enum_labels": {"preferAndUpgrade": "Prefer and upgrade", "doNotUpgrade": "Do not upgrade automatically", "doNotPrefer": "Do not prefer"}},
    )


class NamingSettings(BaseModel):
    """Radarr Organizer/NamingConfig.cs (Settings > Media Management > Movie Naming)."""

    rename_movies: bool = Field(False, title="Rename movies", description="Mastarr uses the existing file name if renaming is disabled.")
    replace_illegal_characters: bool = Field(
        True, title="Replace illegal characters", description="Replace illegal characters. If unchecked, Mastarr will remove them instead."
    )
    colon_replacement_format: Literal["delete", "dash", "spaceDash", "spaceDashSpace", "smart"] = Field(
        "smart",
        title="Colon replacement",
        description="Change how Mastarr handles colon replacement.",
        json_schema_extra={
            "enum_labels": {
                "delete": "Delete",
                "dash": "Replace with dash",
                "spaceDash": "Replace with space dash",
                "spaceDashSpace": "Replace with space dash space",
                "smart": "Smart replace (dash or space dash depending on name)",
            }
        },
    )
    standard_movie_format: str = Field("{Movie Title} ({Release Year}) {Quality Full}", min_length=1, title="Standard movie format")
    movie_folder_format: str = Field(
        "{Movie Title} ({Release Year})", min_length=1, title="Movie folder format", description="Used when adding a new movie."
    )


_COLON_LABELS = {
    "delete": "Delete",
    "dash": "Replace with dash",
    "spaceDash": "Replace with space dash",
    "spaceDashSpace": "Replace with space dash space",
    "smart": "Smart replace (dash or space dash depending on name)",
}


# Series of the same name (three Battlestar Galacticas) get folders of their own: the year, and TMDB's id in the form
# Plex reads ({tmdb-1972}), so Plex matches the right show too. Read when a section is made (tests use a plain one).
SERIES_FOLDER_FORMAT = "{Series TitleYear} {tmdb-{TmdbId}}"


class TvNamingSettings(BaseModel):
    """Sonarr Organizer/NamingConfig.cs (Settings > Media Management > Episode Naming), with Sonarr's defaults."""

    rename_episodes: bool = Field(False, title="Rename episodes", description="Mastarr uses the existing file name if renaming is disabled.")
    replace_illegal_characters: bool = Field(True, title="Replace illegal characters", description="Replace illegal characters. If unchecked, Mastarr will remove them instead.")
    colon_replacement_format: Literal["delete", "dash", "spaceDash", "spaceDashSpace", "smart"] = Field(
        "smart", title="Colon replacement", json_schema_extra={"enum_labels": _COLON_LABELS}
    )
    multi_episode_style: Literal["extend", "duplicate", "repeat", "scene", "range", "prefixedRange"] = Field(
        "prefixedRange",
        title="Multi-episode style",
        json_schema_extra={
            "enum_labels": {
                "extend": "Extend (S01E01-02-03)",
                "duplicate": "Duplicate (S01E01.S01E02)",
                "repeat": "Repeat (S01E01E02E03)",
                "scene": "Scene (S01E01-E02-E03)",
                "range": "Range (S01E01-03)",
                "prefixedRange": "Prefixed Range (S01E01-E03)",
            }
        },
    )
    standard_episode_format: str = Field("{Series Title} - S{season:00}E{episode:00} - {Episode Title} {Quality Full}", min_length=1, title="Standard episode format")
    daily_episode_format: str = Field("{Series Title} - {Air-Date} - {Episode Title} {Quality Full}", min_length=1, title="Daily episode format")
    series_folder_format: str = Field(
        default_factory=lambda: SERIES_FOLDER_FORMAT,
        min_length=1,
        title="Series folder format",
        description="Used when adding a new series, and when the TV page's Edit moves series into a root folder. The year and the TMDB id keep series of the same name apart.",
    )
    season_folder_format: str = Field("Season {season}", min_length=1, title="Season folder format")
    specials_folder_format: str = Field("Specials", min_length=1, title="Specials folder format")


class TorrentToolsSettings(BaseModel):
    """Torrent tools ported from QBitTools (QBitSettings.cs defaults), approved for phase 5. Stalled and slow downloads are
    watched in every client; the RAR guard and the queue order need qBittorrent."""

    protected_tags: str = Field("keep", title="Never-touch tags", description="Comma-separated tags (labels in Transmission). Torrents with one are never flagged, removed or deleted by these tools.")
    stalled_minutes: int = Field(30, ge=0, le=1440, title="Stalled after (minutes)", description="A download stalled or stuck fetching metadata this long is flagged. 0 turns the check off.")
    no_seeders_minutes: int = Field(
        60, ge=0, le=2880, title="No seeders after (minutes)", description="A download with no seeders in the swarm (and not one whole copy among its peers) this long is flagged. 0 turns the check off."
    )
    stuck_minutes: int = Field(
        120, ge=0, le=2880, title="Stuck after (minutes)", description="A download whose percentage hasn't moved this long is flagged, however far along (one stuck at 99.9% never finishes). 0 turns the check off."
    )
    slow_minutes: int = Field(60, ge=0, le=1440, title="Slow window (minutes)", description="Average speed is measured over this window. 0 turns the check off.")
    slow_min_speed: int = Field(50, ge=0, le=100_000, title="Minimum speed (KiB/s)", description="Downloads averaging less over the window are flagged as slow. 0 turns the check off.")
    skip_above_percent: int = Field(90, ge=0, le=100, title="Ignore above (%)", description="Downloads this far along are never flagged.")
    auto_remove_stalled: bool = Field(
        True,
        title="Remove flagged downloads",
        description="Remove stalled, stuck, seedless and slow downloads automatically instead of only flagging them in the queue. A download Mastarr grabbed is blocklisted and the next best release is grabbed.",
    )
    remove_delete_files: bool = Field(True, title="Delete their files", description="When a stalled, slow or RAR download is removed, delete what it downloaded.")
    rar_guard: bool = Field(
        False, title="Delete RAR releases", description="Delete downloads whose files are mostly RAR archives (qBittorrent). Off: they're unpacked and imported (Settings > Media Management > Unpack archives (RAR, etc.))."
    )
    rar_search_again: bool = Field(
        True,
        title="Search again after deleting a RAR release",
        description="When a RAR release is deleted (Delete RAR releases above), or an archived download can't be unpacked (damaged, a part missing, a password), it's blocklisted and its movie or episodes are searched again for another release, whatever Settings > Download Clients' Redownload failed says. Downloads added outside Mastarr are searched again too when they match a library title.",
    )
    queue_smallest_first: bool = Field(
        True,
        title="Keep downloads smallest first",
        description="Order qBittorrent's download queue by size, smallest first, so small downloads finish first. Checked after every grab and about once a minute; needs Torrent Queueing on in qBittorrent.",
    )


class PlexLibrary(BaseModel):
    """Seerr's Library: a Plex movie or show section and whether availability scans read it."""

    id: str
    name: str
    type: Literal["movie", "show"]
    enabled: bool = False
    last_scan: datetime | None = None


class PlexPathMapping(BaseModel):
    """Radarr/Sonarr's Plex "Map Paths From/To": a folder as Mastarr sees it, and the same folder as Plex sees it."""

    source: str = Field(min_length=1)
    target: str = Field(min_length=1)


class PlexSettings(BaseModel):
    """Settings > Plex: Seerr's PlexSettings (server, libraries) plus the Plex Media Server connection Radarr and Sonarr
    use for partial library updates after an import. The admin's Plex token lives on their user (encrypted)."""

    client_id: str = Field("", title="Client identifier", json_schema_extra={"readonly": True})
    owner_user_id: int | None = Field(None, title="Linked admin", json_schema_extra={"readonly": True})
    name: str = Field("", title="Server name", json_schema_extra={"readonly": True})
    machine_id: str = Field("", title="Machine identifier", json_schema_extra={"readonly": True})
    server_url: str = Field("", title="Server URL", description="The connection chosen from the account's servers.")
    url_override: str = Field("", title="URL override", description="Use this URL instead, e.g. http://plex:32400 inside Docker.")
    libraries: list[PlexLibrary] = Field(default_factory=list, title="Libraries")
    update_library: bool = Field(True, title="Update library after import", description="Ask Plex to scan a title's folder after it is imported, upgraded or renamed.")
    path_mappings: list[PlexPathMapping] = Field(default_factory=list, title="Path mappings")

    @property
    def url(self) -> str:
        return (self.url_override or self.server_url).strip().rstrip("/")


class WatchlistFeed(BaseModel):
    """A Plex watchlist RSS feed (spec: "my own and my friends' feeds"), attributed to an app user with a rule set."""

    id: str = Field(min_length=1, max_length=64)
    name: str = Field("", max_length=128)
    url: str = Field(min_length=8, max_length=2048)
    user_id: int | None = Field(None, description="Requests from this feed are made as this user.")
    rules_user_id: int | None = Field(None, description="Whose content rules and quotas apply (default: the requesting user).")
    enabled: bool = True


class ImportList(BaseModel):
    """A Trakt, Letterboxd, TMDB, MDBList or Simkl list or watchlist whose titles become requests
    (mastarr/requests/lists.py)."""

    id: str = Field(min_length=1, max_length=64)
    name: str = Field("", max_length=128)
    url: str = Field(min_length=8, max_length=2048)
    user_id: int | None = Field(None, description="Requests from this list are made as this user.")
    rules_user_id: int | None = Field(None, description="Whose content rules and quotas apply (default: the requesting user).")
    enabled: bool = True


class JellyfinLibrary(BaseModel):
    """Seerr's Library for Jellyfin: a movie or show library and whether availability scans read it."""

    id: str
    name: str
    type: Literal["movie", "show"]
    enabled: bool = False


class JellyfinSettings(BaseModel):
    """Settings > Jellyfin: Seerr's JellyfinSettings (server, API key, libraries) and the
    library refresh after imports. The API key is made on the server when the admin connects with their login."""

    url: str = Field("", title="Server URL", description="As Mastarr reaches it, e.g. http://host.docker.internal:8096.")
    external_url: str = Field("", title="External URL", description="Where Watch on Jellyfin links go, when it isn't the server URL.")
    api_key: Secret = Field("", title="API key", json_schema_extra={"secret": True})
    name: str = Field("", title="Server name", json_schema_extra={"readonly": True})
    server_id: str = Field("", title="Server identifier", json_schema_extra={"readonly": True})
    owner_user_id: int | None = Field(None, title="Linked admin", json_schema_extra={"readonly": True})
    libraries: list[JellyfinLibrary] = Field(default_factory=list, title="Libraries")
    update_library: bool = Field(True, title="Update library after import", description="Tell Jellyfin a title's folder changed after it is imported, upgraded or renamed.")
    path_mappings: list[PlexPathMapping] = Field(default_factory=list, title="Path mappings")

    @property
    def base(self) -> str:
        return self.url.strip().rstrip("/")


class RequestSettings(BaseModel):
    """Settings > Requests: where approved requests go (Seerr's default Radarr/Sonarr server settings), Plex sign-in for
    new users, and the watchlist auto-request options."""

    movie_root_folder: str = Field("", title="Movie root folder", description="Empty: the first movie root folder.")
    movie_profile_id: int | None = Field(None, title="Movie quality profile", description="Empty: the first movie profile.")
    movie_minimum_availability: Literal["announced", "inCinemas", "released"] = Field("released", title="Minimum availability")
    tv_root_folder: str = Field("", title="TV root folder", description="Empty: the first TV root folder.")
    tv_profile_id: int | None = Field(None, title="TV quality profile", description="Empty: the first TV profile.")
    tv_series_type: Literal["standard", "daily", "anime"] = Field("standard", title="Series type")
    tv_season_folder: bool = Field(True, title="Season folders")
    tv_monitor_new_items: Literal["all", "none"] = Field("all", title="Monitor new seasons", description="For series added by a request.")
    watchlist_tv_seasons: Literal["all", "first", "latest"] = Field("all", title="Watchlisted series request", description="Which seasons a series on a watchlist requests.")
    watchlist_cancel_removed: bool = Field(False, title="Cancel on removal", description="When an item leaves a watchlist, cancel its request if it is still pending.")
    rss_feeds: list[WatchlistFeed] = Field(default_factory=list, title="Watchlist RSS feeds")
    friend_watchlists: list[int] = Field(
        default_factory=list,
        title="Friends' watchlists",
        description="The users whose Plex watchlists are read through the server owner's Plex account (people the server is shared with, who never sign in to Mastarr). Set on Settings > Requests.",
        json_schema_extra={"readonly": True},
    )
    import_lists: list[ImportList] = Field(default_factory=list, title="Import lists")
    trakt_client_id: Secret = Field("", title="Trakt Client ID", description="From an app you create at trakt.tv/oauth/applications (any redirect URI). Letterboxd, TMDB and MDBList need none.")
    simkl_client_id: Secret = Field("", title="Simkl Client ID", description="From an app you create at simkl.com/settings/developer (any redirect URI); then connect your account in Following > Lists.")
    simkl_token: Secret = Field("", title="Simkl connection", json_schema_extra={"secret": True, "readonly": True})
    karma_bonus: int = Field(
        0,
        ge=0,
        le=50,
        title="Request karma",
        description="Extra requests in each quota period for people who watch what they ask for: up to this many, by the share of their available requests they've watched. 0: off.",
    )



class DashboardLinkSettings(BaseModel):
    """Settings > Dashboard Link (`mastarr.dashboardlink`): the owner's dashboard adds titles through their Supabase,
    which Mastarr calls out to. Nothing comes in."""

    enabled: bool = Field(False, title="Enabled", description="Mastarr checks the dashboard's Supabase every minute for titles to add, and keeps it told which TMDB ids are in the library.")
    supabase_url: str = Field("", title="Supabase URL", description="The dashboard's Supabase, https only.")
    anon_key: Secret = Field("", title="Anon key", description="The Supabase project's public anon key.")
    sync_token: Secret = Field("", title="Sync token", description="The dashboard's token for Mastarr, which may only run the four mastarr_ functions. It lasts a year.")

    @field_validator("supabase_url")
    @classmethod
    def _https(cls, value: str) -> str:
        url = value.strip().rstrip("/")
        if not url:
            return ""
        host = url.removeprefix("https://").split("/", 1)[0]
        if not url.startswith("https://") or not host or any(c.isspace() for c in url):
            raise ValueError("Must be an https:// address")
        return url


class ScheduleSettings(BaseModel):
    """Settings > Schedules: how often the jobs that have no setting elsewhere run, in seconds (0 = off where the page
    offers it). RSS sync, the download check and the VPN check keep their settings in their own sections."""

    watchlist_sync: int = Field(300, ge=0, title="Check Plex watchlists")
    friend_watchlists: int = Field(1200, ge=0, title="Check friends' Plex watchlists")
    plex_recent_scan: int = Field(900, ge=0, title="Scan Plex for recently added")
    plex_full_scan: int = Field(86400, ge=0, title="Full Plex library scan")
    jellyfin_recent_scan: int = Field(900, ge=0, title="Scan Jellyfin for recently added")
    jellyfin_full_scan: int = Field(86400, ge=0, title="Full Jellyfin library scan")
    refresh_library: int = Field(43200, ge=3600, title="Refresh movie and series details")
    queue_idle: int = Field(120, ge=10, title="Check qBittorrent when nothing is downloading")
    health_checks: int = Field(900, ge=60, title="Health checks")
    indexer_definitions: int = Field(86400, ge=0, title="Update indexer definitions")
    imdb_ratings: int = Field(86400, ge=0, title="Refresh IMDb ratings")
    backups: int = Field(86400, ge=3600, title="Back up the database")
    research_missing: int = Field(86400, ge=0, title="Search again for released titles not downloaded yet")
    upgrade_search: int = Field(0, ge=0, title="Search Cutoff Unmet")
    plex_activity: int = Field(30, ge=0, title="Record Plex streams")
    plex_history: int = Field(900, ge=0, title="Import Plex watch history")
    recycle_cleanup: int = Field(86400, ge=3600, title="Empty old files from the recycle bin")
    refresh_collections: int = Field(86400, ge=0, title="Add new movies from monitored collections")
    media_info: int = Field(900, ge=0, title="Read media info from video files")
    refresh_people: int = Field(86400, ge=0, title="Add new titles from monitored people and studios")
    subtitles: int = Field(21600, ge=0, title="Look for wanted subtitles")
    nas_check: int = Field(120, ge=30, title="Check the NAS shares")
    update_check: int = Field(86400, ge=0, title="Check for a newer Mastarr")
    import_lists: int = Field(21600, ge=0, title="Import lists")
    posters: int = Field(0, ge=0, title="Make custom posters for the library")
    discover: int = Field(1800, ge=0, title="Prepare Discover")
    weekly_summary: int = Field(604800, ge=0, title="Weekly summary")


AutoSubtitles = Literal["off", "foreign", "all"]
_AUTO_LABELS = {"off": "Only when I ask", "foreign": "Foreign-language titles", "all": "Every title"}


class SubtitleSettings(BaseModel):
    """Settings > Subtitles (Mastarr's, after Bazarr): the languages wanted, when they're searched for by themselves,
    how a subtitle must fit, and the subtitle sites. Bazarr's defaults for the minimum scores."""

    languages: list[str] = Field(default_factory=lambda: ["en"], title="Languages", description="In the order you prefer them.", json_schema_extra={"widget": "languages"})
    movies: AutoSubtitles = Field(
        "off",
        title="Movies",
        description="Foreign-language titles: ones whose original language isn't one of yours.",
        json_schema_extra={"enum_labels": _AUTO_LABELS},
    )
    series: AutoSubtitles = Field("off", title="Series", json_schema_extra={"enum_labels": _AUTO_LABELS})
    hearing_impaired: Literal["never", "avoid", "prefer"] = Field(
        "avoid",
        title="Hearing-impaired subtitles",
        json_schema_extra={"enum_labels": {"never": "Never", "avoid": "Only when there's nothing else", "prefer": "Prefer them"}},
    )
    skip_embedded: bool = Field(True, title="Skip languages the file already has", description="A subtitle track inside the video counts.")
    minimum_score_movie: int = Field(70, ge=0, le=100, title="Minimum score for movies (%)")
    minimum_score_episode: int = Field(90, ge=0, le=100, title="Minimum score for episodes (%)")
    opensubtitles: bool = Field(False, title="OpenSubtitles.com")
    opensubtitles_username: str = Field("", max_length=128, title="Username")
    opensubtitles_password: Secret = Field("", title="Password")
    opensubtitles_api_key: Secret = Field("", title="API key", description="Create one under your account's API consumers on opensubtitles.com.")
    subdl: bool = Field(False, title="SubDL")
    subdl_api_key: Secret = Field("", title="API key", description="From your account on subdl.com.")
    addic7ed: bool = Field(True, title="Addic7ed (series)", description="Through Gestdown; no account needed.")
    yify: bool = Field(False, title="YIFY Subtitles (movies)", description="No account needed; the site is often unreachable.")

    @field_validator("opensubtitles_api_key")
    @classmethod
    def _opensubtitles_key(cls, value: str, info: ValidationInfo) -> str:
        """A sign-in token (a JWT, eyJ….….…) pasted as the key: OpenSubtitles answers every search it hasn't cached with
        "You cannot consume this service". Checked only when the key is being changed."""
        changed = (info.context or {}).get("changed", ())
        if "opensubtitles_api_key" in changed and value.startswith("eyJ") and value.count(".") == 2:
            raise ValueError("That's an OpenSubtitles sign-in token, not an API key. The API key is the 32 letters and digits on opensubtitles.com under API consumers.")
        return value


class ExtrasSettings(BaseModel):
    """Settings > Extras (Mastarr's addition): the fun parts, each one switchable."""

    marquee: bool = Field(True, title="Blockbusters marquee", description="The Blockbusters row as a Hollywood marquee, its sign ringed with bulbs. Off: a plain row.")
    marquee_chase: bool = Field(
        True,
        title="Chasing lights",
        description="The marquee's bulbs chase round the sign. Off: they stay lit, still.",
        json_schema_extra={"parent": "marquee"},
    )
    occasions: bool = Field(True, title="Holidays and occasions", description="Halloween, December snow, May the 4th and other dates dress up the marquee and the top bar.")
    on_this_day: bool = Field(True, title="On This Day", description="Discover's row of your movies first in theaters on today's date.")
    letterboxd_padding: bool = Field(
        True, title="Pad My Letterboxd Stats", description="Discover's row of short films (under 30 minutes) you haven't seen on Plex: Letterboxd counts each one as a film."
    )
    best_picture: bool = Field(True, title="Best Picture in Oscars week", description="Discover's gold row of the Best Picture nominees, from a week before the Academy Awards to the day after.")
    screensaver: bool = Field(True, title="Screensaver", description="After 10 minutes without a click or a key, the Mastarr logo bounces round the window.")
    easter_eggs: bool = Field(
        True,
        title="Easter eggs",
        description="The badges and jokes: Ship of Theseus, Great Scott!, Waiting for Godot, a film reel that spins when you click the logo, and the rest.",
    )
    celebrations: bool = Field(
        True,
        title="Milestones and achievements",
        description="Confetti at library milestones (100, 1,000, 10,000 titles; 1, 10, 100 TB), badges to earn (Library › Achievements), and a Glow Up when a title upgrades.",
    )


class StorageSettings(BaseModel):
    """File Management > Drive Space (Mastarr's addition): the drives (or mount paths) whose space is shown."""

    drives: list[str] = Field(default_factory=list, title="Tracked drives")
    recycle_days: int = Field(7, ge=0, le=365, title="Keep deleted files for (days)", description="File Management > Recycle Bin. 0 deletes them straight away.")


class UpdateSettings(BaseModel):
    """System > Updates (Mastarr's addition): where Mastarr's releases are published, and what the last check found
    (mastarr/updates.py)."""

    repository: str = Field("", title="GitHub repository", description="Where Mastarr's releases are published, as owner/name. Empty: no update checks.")
    prereleases: bool = Field(False, title="Include pre-releases")
    latest_version: str = Field("", json_schema_extra={"readonly": True})
    latest_name: str = Field("", json_schema_extra={"readonly": True})
    latest_url: str = Field("", json_schema_extra={"readonly": True})
    latest_notes: str = Field("", json_schema_extra={"readonly": True})
    latest_published_at: datetime | None = Field(None, json_schema_extra={"readonly": True})
    checked_at: datetime | None = Field(None, json_schema_extra={"readonly": True})
    error: str = Field("", json_schema_extra={"readonly": True})
    notified_version: str = Field("", json_schema_extra={"readonly": True})


PosterProvider = Literal["tmdb", "fanart", "tvdb", "plex"]
_GRAVITY = {"south": "Bottom", "center": "Middle", "north": "Top"}


class PosterStyle(BaseModel):
    """How one kind of image is drawn (Library > Posters > Style; after Posterizarr's PosterOverlayPart and its
    siblings). Sizes are pixels on the full-size image: 2000x3000 posters, 3840x2160 backgrounds and title cards."""

    add_overlay: bool = Field(True, title="Gradient")
    overlay_strength: int = Field(80, ge=0, le=100, title="Gradient strength (%)")
    overlay_file: str = Field("", title="Overlay image")
    add_border: bool = Field(True, title="Border")
    border_width: int = Field(15, ge=1, le=200, title="Border width")
    border_color: str = Field("#FFFFFF", title="Border color")
    add_text: bool = Field(True, title="Text")
    text_source: Literal["title", "logo"] = Field("title", title="Text from", json_schema_extra={"enum_labels": {"title": "The title", "logo": "The logo, else the title"}})
    font: str = Field("Bebas Neue", title="Font")
    font_color: str = Field("#FFFFFF", title="Text color")
    all_caps: bool = Field(True, title="All caps")
    min_size: int = Field(100, ge=10, le=800, title="Smallest text")
    max_size: int = Field(250, ge=10, le=800, title="Largest text")
    box_width: int = Field(1500, ge=100, le=3800, title="Text box width")
    box_height: int = Field(250, ge=40, le=2000, title="Text box height")
    offset: int = Field(200, ge=0, le=2000, title="Text box from the bottom")
    line_spacing: int = Field(0, ge=-200, le=400, title="Line spacing")
    gravity: Literal["south", "center", "north"] = Field("south", title="Text in the box", json_schema_extra={"enum_labels": _GRAVITY})
    add_stroke: bool = Field(False, title="Text outline")
    stroke_color: str = Field("#000000", title="Outline color")
    stroke_width: int = Field(4, ge=1, le=40, title="Outline width")
    new_line_symbols: str = Field(" - |:", title="New line at", description="Separated by |; a symbol with spaces round it is replaced by the new line.")
    # Mastarr: a title that would come out small on one line goes onto two, the box growing to hold the second
    two_lines: bool = Field(True, title="Long titles on two lines")
    two_lines_below: int = Field(150, ge=10, le=800, title="Two lines when one would be under")
    # season posters, title cards: the second line (SEASON 1, SEASON 1 • EPISODE 4)
    label_format: str = Field("", title="Label")
    label_size: int = Field(90, ge=10, le=400, title="Label size")
    label_offset: int = Field(120, ge=0, le=2000, title="Label from the bottom")


def _poster_style() -> PosterStyle:
    return PosterStyle()


def _season_style() -> PosterStyle:
    return PosterStyle(label_format="SEASON {season}", label_size=160, label_offset=230, add_text=False, offset=420, max_size=140, min_size=70)


def _background_style() -> PosterStyle:
    return PosterStyle(add_border=False, add_text=False, box_width=2800, box_height=300, offset=260, max_size=280, min_size=120)


def _title_card_style() -> PosterStyle:
    return PosterStyle(add_border=False, box_width=2800, box_height=260, offset=330, max_size=220, min_size=100, label_format="SEASON {season} · EPISODE {episode}", label_size=100, label_offset=170)


def _collection_style() -> PosterStyle:
    return PosterStyle()


class PosterSettings(BaseModel):
    """Library > Posters (Mastarr's, after Posterizarr): custom posters, backgrounds, season posters and title cards
    made from textless artwork, with a gradient, a border and the title, and uploaded to Plex."""

    enabled: bool = Field(
        True,
        title="Poster mode",
        description="Off: nothing is made or uploaded to Plex by itself (new titles, the schedule), Make Posters is "
        "turned off, and the Movies and TV pages show the usual posters. What Plex shows stays until it's put back.",
    )
    posters: bool = Field(True, title="Posters")
    season_posters: bool = Field(True, title="Season posters")
    backgrounds: bool = Field(False, title="Backgrounds")
    title_cards: bool = Field(False, title="Episode title cards")
    collections: bool = Field(False, title="Collection posters")
    upload_to_plex: bool = Field(True, title="Upload to Plex")
    new_titles: bool = Field(True, title="New titles get theirs on arrival")
    languages: str = Field("xx,en", title="Artwork languages", description="In order; xx is textless.")
    providers: list[PosterProvider] = Field(default_factory=lambda: ["tmdb", "fanart", "tvdb", "plex"], title="Artwork sources")
    fanart_api_key: Secret = Field("", title="Fanart.tv API key")
    tvdb_api_key: Secret = Field("", title="TheTVDB API key")
    tvdb_pin: Secret = Field("", title="TheTVDB subscriber PIN")
    min_poster_width: int = Field(1000, ge=300, le=4000, title="Smallest poster (width)")
    min_background_width: int = Field(1920, ge=640, le=7680, title="Smallest background (width)")
    skip_label: str = Field("skip_mastarr", title="Skip titles with this Plex label")
    asset_folder: str = Field("", title="Asset folder")
    in_library: bool = Field(True, title="Show them on the Movies and TV pages")
    hide_titles: bool = Field(False, title="No title under posters that carry it")
    poster_style: PosterStyle = Field(default_factory=_poster_style)
    season_style: PosterStyle = Field(default_factory=_season_style)
    background_style: PosterStyle = Field(default_factory=_background_style)
    title_card_style: PosterStyle = Field(default_factory=_title_card_style)
    collection_style: PosterStyle = Field(default_factory=_collection_style)


@dataclass(frozen=True)
class SectionInfo:
    model: type[BaseModel]
    title: str
    # Shown in the generic settings form; false for sections with a dedicated UI.
    generic_form: bool = True


SECTIONS: dict[str, SectionInfo] = {
    "general": SectionInfo(GeneralSettings, "General"),
    "users": SectionInfo(UserDefaultSettings, "Users", generic_form=False),
    "metadata": SectionInfo(MetadataSettings, "Metadata"),
    "downloads": SectionInfo(DownloadClientsConfig, "Download Clients", generic_form=False),
    "indexer_options": SectionInfo(IndexerOptions, "Indexer Options", generic_form=False),
    "media_management": SectionInfo(MediaManagementSettings, "Media Management", generic_form=False),
    "naming": SectionInfo(NamingSettings, "Movie Naming", generic_form=False),
    "tv_naming": SectionInfo(TvNamingSettings, "Episode Naming", generic_form=False),
    "torrent_tools": SectionInfo(TorrentToolsSettings, "Torrent Tools", generic_form=False),
    "plex": SectionInfo(PlexSettings, "Plex", generic_form=False),
    "jellyfin": SectionInfo(JellyfinSettings, "Jellyfin", generic_form=False),
    "requests": SectionInfo(RequestSettings, "Requests", generic_form=False),
    "dashboard_link": SectionInfo(DashboardLinkSettings, "Dashboard Link", generic_form=False),
    "schedules": SectionInfo(ScheduleSettings, "Schedules", generic_form=False),
    "storage": SectionInfo(StorageSettings, "Drive Space", generic_form=False),
    "extras": SectionInfo(ExtrasSettings, "Extras"),
    "subtitles": SectionInfo(SubtitleSettings, "Subtitles", generic_form=False),
    "updates": SectionInfo(UpdateSettings, "Updates", generic_form=False),
    "posters": SectionInfo(PosterSettings, "Posters", generic_form=False),
}


# Settings that take some explaining: their forms (Settings and System pages only) show the description behind an
# info icon beside the label. The plain ones go without.
EXPLAINED: dict[str, frozenset[str]] = {
    "general": frozenset({"application_url"}),
    "downloads": frozenset(
        {"queue_poll_interval", "enable_completed_download_handling", "auto_redownload_failed", "speed_schedule", "auto_redownload_failed_from_interactive_search"}
    ),
    "indexer_options": frozenset(
        {"prefer_indexer_flags", "availability_delay", "episode_search_delay", "research_window", "upgrade_batch", "upgrade_search_limit", "allow_hardcoded_subs", "whitelisted_hardcoded_subs", "reject_upscaled"}
    ),
    "media_management": frozenset(
        {
            "skip_free_space_check_when_importing",
            "minimum_free_space_when_importing",
            "copy_using_hardlinks",
            "copied_download_handling",
            "analyse_video_files",
            "season_pack_upgrade",
            "season_pack_upgrade_threshold",
            "unpack_archives",
            "reject_unsafe_downloads",
            "reject_runtime_mismatch",
            "reject_missing_audio_language",
            "foreign_audio",
            "extra_file_extensions",
            "kodi_metadata",
            "late_moves_at",
            "unmonitor_finished_series",
            "download_propers_and_repacks",
        }
    ),
    "naming": frozenset({"colon_replacement_format"}),
    "tv_naming": frozenset({"colon_replacement_format", "multi_episode_style"}),
    "torrent_tools": frozenset(
        {"protected_tags", "stalled_minutes", "no_seeders_minutes", "stuck_minutes", "slow_minutes", "slow_min_speed", "skip_above_percent", "rar_guard", "rar_search_again", "queue_smallest_first"}
    ),
    "subtitles": frozenset({"hearing_impaired", "skip_embedded", "minimum_score_movie", "minimum_score_episode"}),
    "extras": frozenset({"letterboxd_padding", "easter_eggs"}),
    "storage": frozenset({"recycle_days"}),
}


def json_schema(key: str) -> dict[str, Any]:
    """A section's JSON schema for its form, with `explain` on the settings that take explaining."""
    schema = SECTIONS[key].model.model_json_schema()
    for name in EXPLAINED.get(key, ()):
        prop = schema.get("properties", {}).get(name)
        if prop is not None and prop.get("description"):
            prop["explain"] = True
    return schema


@cache
def secret_fields(model: type[BaseModel]) -> tuple[str, ...]:
    names = []
    for name, field in model.model_fields.items():
        extra = field.json_schema_extra
        if isinstance(extra, dict) and extra.get("secret"):
            names.append(name)
    return tuple(names)


@cache
def readonly_fields(model: type[BaseModel]) -> tuple[str, ...]:
    """Fields the API never accepts from a client (set by Mastarr itself)."""
    return tuple(
        name for name, field in model.model_fields.items() if isinstance(field.json_schema_extra, dict) and field.json_schema_extra.get("readonly")
    )
