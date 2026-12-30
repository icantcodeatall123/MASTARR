"""Process-level configuration read from environment variables.

Everything a user edits at runtime lives in the settings framework (mastarr.settings);
this module only holds what is needed before the database is open.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _default_config_dir() -> Path:
    # Inside the Docker image /config is a volume; in development fall back to ./config.
    docker_config = Path("/config")
    if docker_config.is_dir() and Path("/.dockerenv").exists():
        return docker_config
    return _REPO_ROOT / "config"


class EnvConfig(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env",),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_secret_key: str = Field(default="", validation_alias="APP_SECRET_KEY")
    tmdb_api_key: str = Field(default="", validation_alias="TMDB_API_KEY")

    config_dir: Path = Field(default_factory=_default_config_dir, validation_alias="MASTARR_CONFIG_DIR")
    host: str = Field(default="0.0.0.0", validation_alias="MASTARR_HOST")
    port: int = Field(default=5656, validation_alias="MASTARR_PORT")
    log_level: str = Field(default="info", validation_alias="MASTARR_LOG_LEVEL")
    frontend_dist: Path = Field(default=_REPO_ROOT / "frontend" / "dist", validation_alias="MASTARR_FRONTEND_DIST")
    # Polls the download client in the background; tests turn it off and refresh the queue by hand.
    queue_monitor: bool = Field(default=True, validation_alias="MASTARR_QUEUE_MONITOR")
    # The daily IMDb ratings dataset download; tests turn it off.
    imdb_refresh: bool = Field(default=True, validation_alias="MASTARR_IMDB_REFRESH")
    # Episode air times from TVmaze on series refresh; tests turn it off (or fake it).
    tvmaze: bool = Field(default=True, validation_alias="MASTARR_TVMAZE")
    # fetch the library's posters into the image cache ahead of time (off in tests)
    image_prefetch: bool = Field(default=True, validation_alias="MASTARR_IMAGE_PREFETCH")
    # fill in details older titles were stored without (countries, cast), a batch at a time (off in tests)
    complete_details: bool = Field(default=True, validation_alias="MASTARR_COMPLETE_DETAILS")
    # Discover's rows fetched from TMDB ahead, on their schedule (off in tests)
    discover_prefetch: bool = Field(default=True, validation_alias="MASTARR_DISCOVER_PREFETCH")
    # Prowlarr's Cardigann definitions, downloaded on start and daily; tests turn it off.
    indexer_definitions: bool = Field(default=True, validation_alias="MASTARR_INDEXER_DEFINITIONS")
    # Secure cookies need HTTPS; leave off for plain-HTTP LAN installs.
    secure_cookies: bool = Field(default=False, validation_alias="MASTARR_SECURE_COOKIES")

    # How /data looks in the UI, e.g. M:\ for the Windows drive Docker mounts there (mastarr.pathview).
    data_shown_as: str = Field(default="", validation_alias="DATA_SHOWN_AS")
    # An HTTP proxy for indexers with "Use the proxy" on.
    indexer_proxy: str = Field(default="", validation_alias="INDEXER_PROXY")

    @property
    def db_path(self) -> Path:
        return self.config_dir / "mastarr.db"

    @property
    def logs_dir(self) -> Path:
        return self.config_dir / "logs"

    @property
    def cache_dir(self) -> Path:
        return self.config_dir / "cache"

    @property
    def backups_dir(self) -> Path:
        return self.config_dir / "backups"

    def ensure_dirs(self) -> None:
        for path in (self.config_dir, self.logs_dir, self.cache_dir, self.backups_dir):
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_env() -> EnvConfig:
    return EnvConfig()
