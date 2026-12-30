"""Download client settings: qBittorrent, Transmission and Deluge.

Ported from Radarr src/NzbDrone.Core/Download/Clients/{QBittorrent/{QBittorrentSettings,QBittorrentState,
QBittorrentContentLayout},Transmission/TransmissionSettings,Deluge/DelugeSettings}.cs, with Sonarr's TV category
alongside Radarr's movie category. Secret fields use the settings framework's `Secret` marker (encrypted at rest,
masked in the API).
TODO(ref): Radarr's recent/older priority (move to the top of the queue) needs release dates at grab time.
"""

from __future__ import annotations

from typing import Literal

import regex
from pydantic import BaseModel, Field, field_validator, model_validator

from mastarr.settings.sections import Secret

_CATEGORY = regex.compile(r"^([^\\\/](\/?[^\\\/])*)?$")
_HOST = regex.compile(r"^[-_a-z0-9.\[\]:]+$", regex.IGNORECASE)

InitialState = Literal["start", "force_start", "stop"]
ContentLayout = Literal["default", "original", "subfolder"]


def _valid_host(value: str) -> str:
    value = value.strip()
    if not value or not _HOST.match(value):
        raise ValueError("Must be a valid host name or IP address, without http://")
    return value


def _valid_url_base(value: str) -> str:
    value = value.strip()
    if value and ("://" in value or " " in value):
        raise ValueError("Must be a valid URL base, e.g. /qbittorrent")
    return value


class Categories:
    """A client's movie and TV categories (labels in Transmission and Deluge). Each model declares the fields."""

    def category_for(self, media_type: str | None) -> str:
        return self.tv_category if media_type == "tv" else self.movie_category  # type: ignore[attr-defined]

    def categories(self) -> list[str]:
        return list(dict.fromkeys(c for c in (self.movie_category, self.tv_category) if c.strip()))  # type: ignore[attr-defined]


class QBittorrentSettings(Categories, BaseModel):
    host: str = Field("localhost", title="Host", description="The PC or container qBittorrent runs on. From Mastarr's container, host.docker.internal is the computer Docker runs on.")
    port: int = Field(8080, ge=1, le=65535, title="Port")
    use_ssl: bool = Field(False, title="Use SSL", description="Connect to qBittorrent's web UI over HTTPS.")
    url_base: str = Field("", title="URL base", description="Adds a prefix to the qBittorrent URL, e.g. http://[host]:[port]/[urlBase]/api", json_schema_extra={"advanced": True})
    username: str = Field("", title="Username")
    password: Secret = Field("", title="Password", json_schema_extra={"secret": True})
    api_key: Secret = Field("", title="API key", description="qBittorrent 5.2+ API key. Use instead of username and password.", json_schema_extra={"secret": True, "advanced": True})
    movie_category: str = Field("mastarr-movies", title="Movie category", description="Movie downloads go in this qBittorrent category. Created on test if missing.")
    tv_category: str = Field("mastarr-tv", title="TV category", description="TV downloads go in this qBittorrent category. Created on test if missing.")
    movie_imported_category: str = Field("", title="Post-import movie category", description="Category to move movies to after import. Leave empty to keep them where they are.", json_schema_extra={"advanced": True})
    tv_imported_category: str = Field("", title="Post-import TV category", description="Category to move TV downloads to after import. Leave empty to keep them where they are.", json_schema_extra={"advanced": True})
    initial_state: InitialState = Field("start", title="Initial state", description="State for torrents added to qBittorrent. Force started torrents ignore qBittorrent's queue limits.")
    sequential_order: bool = Field(False, title="Sequential order", description="Download pieces in order (qBittorrent 4.1.0+).", json_schema_extra={"advanced": True})
    first_and_last: bool = Field(False, title="First and last first", description="Download the first and last pieces first (qBittorrent 4.1.0+).", json_schema_extra={"advanced": True})
    content_layout: ContentLayout = Field("default", title="Content layout", description="Default uses qBittorrent's setting; Original keeps the torrent's layout; Subfolder always creates a folder.", json_schema_extra={"advanced": True})

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return _valid_host(value)

    @field_validator("url_base")
    @classmethod
    def _url_base(cls, value: str) -> str:
        return _valid_url_base(value)

    @field_validator("movie_category", "tv_category", "movie_imported_category", "tv_imported_category")
    @classmethod
    def _valid_category(cls, value: str) -> str:
        value = value.strip()
        if not _CATEGORY.match(value):
            raise ValueError("Can not contain '\\', '//', or start/end with '/'")
        return value

    @model_validator(mode="after")
    def _api_key_xor_login(self) -> QBittorrentSettings:
        if self.api_key.strip() and self.username.strip():
            raise ValueError("Username must be empty when using API Key.")
        if self.api_key.strip() and self.password.strip():
            raise ValueError("Password must be empty when using API Key.")
        return self


# TransmissionSettingsValidator: a category is a label (Transmission 4+) or a subfolder of the download folder
_TRANSMISSION_CATEGORY = regex.compile(r"^\.?[-a-z]*$", regex.IGNORECASE)


class TransmissionSettings(Categories, BaseModel):
    host: str = Field("localhost", title="Host")
    port: int = Field(9091, ge=1, le=65535, title="Port")
    use_ssl: bool = Field(False, title="Use SSL", description="Connect to Transmission over HTTPS.")
    url_base: str = Field("/transmission/", title="URL base", description="Adds a prefix to the Transmission rpc URL, e.g. http://[host]:[port]/[urlBase]/rpc. Transmission's default is /transmission/.", json_schema_extra={"advanced": True})
    username: str = Field("", title="Username")
    password: Secret = Field("", title="Password", json_schema_extra={"secret": True})
    movie_category: str = Field("mastarr-movies", title="Movie category", description="A label on Transmission 4, else a subfolder of Transmission's download folder. Leave empty to use the movie directory instead.")
    tv_category: str = Field("mastarr-tv", title="TV category", description="A label on Transmission 4, else a subfolder of Transmission's download folder. Leave empty to use the TV directory instead.")
    movie_imported_category: str = Field("", title="Post-import movie category", description="Label to give movies after import (Transmission 4+). Leave empty to keep them as they are.", json_schema_extra={"advanced": True})
    tv_imported_category: str = Field("", title="Post-import TV category", description="Label to give TV downloads after import (Transmission 4+). Leave empty to keep them as they are.", json_schema_extra={"advanced": True})
    movie_directory: str = Field("", title="Movie directory", description="Where movie downloads go, instead of Transmission's download folder. Empty the movie category to use it.", json_schema_extra={"advanced": True})
    tv_directory: str = Field("", title="TV directory", description="Where TV downloads go, instead of Transmission's download folder. Empty the TV category to use it.", json_schema_extra={"advanced": True})
    add_paused: bool = Field(False, title="Add paused", description="Add torrents stopped; start them in Transmission.")

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return _valid_host(value)

    @field_validator("url_base")
    @classmethod
    def _url_base(cls, value: str) -> str:
        return _valid_url_base(value)

    @field_validator("movie_category", "tv_category", "movie_imported_category", "tv_imported_category", "movie_directory", "tv_directory")
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @field_validator("movie_category", "tv_category")
    @classmethod
    def _valid_category(cls, value: str) -> str:
        if not _TRANSMISSION_CATEGORY.match(value.strip()):
            raise ValueError("Allowed characters a-z and -")
        return value.strip()

    @model_validator(mode="after")
    def _category_or_directory(self) -> TransmissionSettings:
        if self.movie_category and self.movie_directory:
            raise ValueError("Cannot use a movie category and a movie directory")
        if self.tv_category and self.tv_directory:
            raise ValueError("Cannot use a TV category and a TV directory")
        return self

    def directory_for(self, media_type: str | None) -> str:
        return self.tv_directory if media_type == "tv" else self.movie_directory


# DelugeSettingsValidator: labels from Deluge's Label plugin
_DELUGE_LABEL = regex.compile(r"^[-a-z0-9]*$")


class DelugeSettings(Categories, BaseModel):
    host: str = Field("localhost", title="Host")
    port: int = Field(8112, ge=1, le=65535, title="Port", description="Deluge's web UI port.")
    use_ssl: bool = Field(False, title="Use SSL", description="Connect to Deluge's web UI over HTTPS.")
    url_base: str = Field("", title="URL base", description="Adds a prefix to the Deluge json URL, e.g. http://[host]:[port]/[urlBase]/json", json_schema_extra={"advanced": True})
    password: Secret = Field("deluge", title="Password", description="Deluge's web UI password (deluge until you change it).", json_schema_extra={"secret": True})
    movie_category: str = Field("mastarr-movies", title="Movie category", description="A label from Deluge's Label plugin; created on test if missing.")
    tv_category: str = Field("mastarr-tv", title="TV category", description="A label from Deluge's Label plugin; created on test if missing.")
    movie_imported_category: str = Field("", title="Post-import movie category", description="Label to move movies to after import. Leave empty to keep them where they are.", json_schema_extra={"advanced": True})
    tv_imported_category: str = Field("", title="Post-import TV category", description="Label to move TV downloads to after import. Leave empty to keep them where they are.", json_schema_extra={"advanced": True})
    add_paused: bool = Field(False, title="Add paused", description="Add torrents paused; start them in Deluge.")
    download_directory: str = Field("", title="Download directory", description="Where downloads go, instead of Deluge's download folder.", json_schema_extra={"advanced": True})
    completed_directory: str = Field("", title="Move completed to", description="Where Deluge moves finished downloads, instead of its own setting.", json_schema_extra={"advanced": True})

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        return _valid_host(value)

    @field_validator("url_base")
    @classmethod
    def _url_base(cls, value: str) -> str:
        return _valid_url_base(value)

    @field_validator("movie_category", "tv_category", "movie_imported_category", "tv_imported_category")
    @classmethod
    def _valid_label(cls, value: str) -> str:
        value = value.strip()
        if not _DELUGE_LABEL.match(value):
            raise ValueError("Allowed characters a-z, 0-9 and -")
        return value


ClientSettings = QBittorrentSettings | TransmissionSettings | DelugeSettings

DEFAULT_QUEUE_POLL_INTERVAL = 10
