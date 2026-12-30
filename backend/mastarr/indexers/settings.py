"""Per-indexer settings models.

Radarr/Sonarr Indexers/Torznab/TorznabSettings.cs (+ NewznabSettings, SeedCriteriaSettings) merged into
one model, plus the TorrentLeech definition's settings block. Secret fields use the settings framework's
`Secret` marker: encrypted at rest, masked in API responses.
"""

from __future__ import annotations

from typing import Literal

import regex
from pydantic import BaseModel, Field, field_validator

from mastarr.indexers.release import MovieIndexerFlags
from mastarr.settings.sections import Secret

MINIMUM_SEEDERS = 1  # IndexerDefaults.MINIMUM_SEEDERS
DEFAULT_RATE_LIMIT = 2.0  # HttpIndexerBase.RateLimit

_ADDITIONAL_PARAMETERS = regex.compile(r"(&.+?\=.+?)+")

REQUIRED_FLAG_OPTIONS = [{"value": int(f), "label": (f.name or "").replace("_", " ")} for f in MovieIndexerFlags if f != MovieIndexerFlags.AHD_Internal]


class TorrentIndexerSettings(BaseModel):
    movie_categories: list[int] = Field(
        default_factory=lambda: [2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060],
        title="Movie categories",
        json_schema_extra={"widget": "categories"},
    )
    tv_categories: list[int] = Field(default_factory=lambda: [5030, 5040], title="TV categories", json_schema_extra={"widget": "categories"})
    minimum_seeders: int = Field(MINIMUM_SEEDERS, ge=0, title="Minimum seeders", description="Releases with fewer seeders are rejected.")
    seed_ratio: float | None = Field(None, ge=0, title="Seed ratio", description="Ratio to reach before a torrent may be removed. Empty uses the download client default.")
    seed_time: int | None = Field(None, ge=0, title="Seed time", description="Minutes to seed before a torrent may be removed. Empty uses the download client default.")
    remove_year: bool = Field(False, title="Remove year from movie searches", json_schema_extra={"advanced": True})
    use_vpn_proxy: bool = Field(
        False,
        title="Use the proxy",
        description="Send this indexer's requests through the HTTP proxy in INDEXER_PROXY (.env). Off by default: some private trackers tie a login to one IP.",
    )
    rate_limit: float = Field(DEFAULT_RATE_LIMIT, ge=0, le=60, title="Rate limit", description="Minimum seconds between requests to this indexer.", json_schema_extra={"advanced": True})
    # TorznabSettings.RequiredFlags: Radarr IndexerFlags values (AHD_Internal is obsolete there and left out).
    # TODO(ref): Sonarr's IndexerFlags differ; TV releases are checked against these from phase 9.
    required_flags: list[int] = Field(
        default_factory=list,
        title="Required flags",
        description="Select which indexer flags should be mandatory. Leave blank to use with all flags.",
        json_schema_extra={"widget": "flags", "flag_options": REQUIRED_FLAG_OPTIONS, "advanced": True},
    )

    @field_validator("required_flags")
    @classmethod
    def _known_flags(cls, value: list[int]) -> list[int]:
        known = {o["value"] for o in REQUIRED_FLAG_OPTIONS}
        unknown = [v for v in value if v not in known]
        if unknown:
            raise ValueError(f"Unknown indexer flags: {unknown}")
        return sorted(set(value))


TORRENTLEECH_LINKS = [
    "https://www.torrentleech.org/",
    "https://www.torrentleech.cc/",
    "https://www.torrentleech.me/",
    "https://www.tleechreload.org/",
    "https://www.tlgetin.cc/",
    "https://rss.torrentleech.cc/",
]
TORRENTLEECH_LEGACY_LINKS = ["https://v4.torrentleech.org/"]
TORRENTLEECH_REQUEST_DELAY = 4.1  # torrentleech.yml requestDelay


class TorrentLeechSettings(TorrentIndexerSettings):
    """reference/Indexers/definitions/v11/torrentleech.yml `settings`."""

    base_url: str = Field(TORRENTLEECH_LINKS[0], title="Base URL", json_schema_extra={"enum": TORRENTLEECH_LINKS})
    username: str = Field("", title="Username")
    password: Secret = Field("", title="Password", json_schema_extra={"secret": True})
    alt2fatoken: Secret = Field(
        "",
        title="Alt 2FA token",
        description="Site Profile > Alt 2FA Token. Only needed if 2FA is enabled on your TorrentLeech account.",
        json_schema_extra={"secret": True},
    )
    freeleech: bool = Field(False, title="Search freeleech only")
    exclude_scene: bool = Field(False, title="Exclude SCENE torrents from results")
    exclude_archives: bool = Field(False, title="Exclude torrents with the RAR tag", description="Not applied to IMDb ID searches.")
    sort: Literal["added", "seeders", "size", "nameSort"] = Field("added", title="Sort requested from site")
    type: Literal["desc", "asc"] = Field("desc", title="Order requested from site")
    rate_limit: float = Field(TORRENTLEECH_REQUEST_DELAY, ge=TORRENTLEECH_REQUEST_DELAY, le=60, title="Rate limit", json_schema_extra={"advanced": True})
    # Mastarr (after Mediarium and autobrr): mastarr/indexers/announce.py
    irc_announce: bool = Field(False, title="Grab from IRC announces", description="Read TorrentLeech's IRC announce channel and grab wanted releases the moment they're uploaded, before RSS sync would see them.")
    irc_nick: str = Field("", max_length=30, title="IRC nick", description="The nick Mastarr uses on TorrentLeech's IRC, e.g. yourname_bot.")
    irc_account: str = Field("", max_length=30, title="NickServ account", description="The registered nick to sign in as; empty: the IRC nick.")
    irc_password: Secret = Field("", title="NickServ password", json_schema_extra={"secret": True})
    irc_key: Secret = Field("", title="IRC key", description="TorrentLeech Profile > IRC key: it gets the invite to the announce channel.", json_schema_extra={"secret": True})
    irc_server: str = Field("irc.torrentleech.org", title="IRC server", json_schema_extra={"advanced": True})
    irc_port: int = Field(7021, ge=1, le=65535, title="IRC port", json_schema_extra={"advanced": True})
    irc_tls: bool = Field(True, title="IRC over TLS", json_schema_extra={"advanced": True})
    irc_channel: str = Field("#tlannounces", title="Announce channel", json_schema_extra={"advanced": True})
    irc_announcer: str = Field("_AnnounceBot_", title="Announcer", description="The bot whose lines are announces.", json_schema_extra={"advanced": True})
    irc_invite_command: str = Field("TL-Monkey !invite {key}", title="Invite command", description="Who to message and what, {key} standing for the IRC key.", json_schema_extra={"advanced": True})

    @field_validator("base_url")
    @classmethod
    def _site_link(cls, value: str) -> str:
        # CardigannBase.ResolveSiteLink: legacy links are swapped for the default.
        value = value.strip() or TORRENTLEECH_LINKS[0]
        if value in TORRENTLEECH_LEGACY_LINKS:
            return TORRENTLEECH_LINKS[0]
        return value if value.endswith("/") else value + "/"


class TorznabSettings(TorrentIndexerSettings):
    base_url: str = Field(..., title="URL", description="e.g. http://prowlarr:9696/1/ or a Jackett indexer's Torznab feed")
    api_path: str = Field("/api", title="API path", json_schema_extra={"advanced": True})
    api_key: Secret = Field("", title="API key", json_schema_extra={"secret": True})
    additional_parameters: str = Field("", title="Additional parameters", description="Added to the query string, e.g. &extended=1", json_schema_extra={"advanced": True})

    @field_validator("base_url")
    @classmethod
    def _root_url(cls, value: str) -> str:
        value = value.strip()
        if not regex.match(r"^https?://[^\s/]+", value, regex.IGNORECASE):
            raise ValueError("Must be a valid http(s) URL")
        return value

    @field_validator("api_path")
    @classmethod
    def _url_base(cls, value: str) -> str:
        value = value.strip() or "/api"
        if not value.startswith("/") or "://" in value or " " in value:
            raise ValueError("Must be a valid URL base, e.g. /api")
        return value

    @field_validator("additional_parameters")
    @classmethod
    def _additional(cls, value: str) -> str:
        value = value.strip()
        if value and not _ADDITIONAL_PARAMETERS.match(value):
            raise ValueError("Must look like &name=value")
        return value
