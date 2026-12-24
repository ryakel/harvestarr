"""Process settings, read once from HARVESTARR_* environment variables.

Those in EDITABLE can also be changed in the interface, unless the environment sets them.
"""

import re
from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

EDITABLE = ("scan_interval_minutes", "log_level", "staging_dir", "stream_domains")


def _split(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVESTARR_", env_ignore_empty=True)

    config_dir: Path = Path("/config")
    host: str = "127.0.0.1"
    port: int = 8790
    url_base: str = ""
    # Comma-separated proxy addresses whose X-Forwarded-* headers are believed.
    trusted_proxies: str = "127.0.0.1"
    scan_interval_minutes: int = Field(default=60, ge=5)
    log_level: str = "INFO"
    static_dir: Path | None = None
    # Where videos are kept until Sonarr has imported them. Streaming is off without it.
    staging_dir: Path | None = None
    # Sites that streams may use, separated by commas.
    stream_domains: str = "youtube.com,youtu.be"
    # If set, Sonarr is only ever asked to import episodes of these series, whatever the
    # interface says. Keys such as tvdb-series:12345, separated by commas.
    import_series: str = ""
    # If set, downloads and imports happen only while Harvestarr holds a lock on this file, so
    # that a deployment can keep them from starting. It must exist.
    lock_file: Path | None = None
    # Synthetic data, no login. Uses its own database and freezes application
    # settings, so it can never expose or alter a real configuration.
    demo: bool = False
    demo_sonarr_url: str = "http://127.0.0.1:18989"
    demo_radarr_url: str = "http://127.0.0.1:17878"
    demo_prowlarr_url: str = "http://127.0.0.1:19696"
    demo_seerr_url: str = "http://127.0.0.1:15055"

    @field_validator("url_base")
    @classmethod
    def _normalize_url_base(cls, value: str) -> str:
        value = value.strip().strip("/")
        return f"/{value}" if value else ""

    @field_validator("import_series")
    @classmethod
    def _check_series(cls, value: str) -> str:
        for key in _split(value):
            if not re.fullmatch(r"(tvdb|sonarr)-series:[1-9]\d*", key):
                raise ValueError(f"{key} is not a series key such as tvdb-series:12345")
        if value.strip() and not _split(value):
            raise ValueError("It names no series")
        return value

    @property
    def import_series_set(self) -> frozenset[str]:
        return frozenset(_split(self.import_series))

    @property
    def stream_domain_list(self) -> list[str]:
        return [name.lower() for name in _split(self.stream_domains)]

    @property
    def database_path(self) -> Path:
        return self.config_dir / ("demo.db" if self.demo else "harvestarr.db")


@lru_cache
def get_settings() -> Settings:
    return Settings()
