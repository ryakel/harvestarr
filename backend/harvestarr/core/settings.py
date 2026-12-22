"""Process settings, read once from HARVESTARR_* environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HARVESTARR_")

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
    # Synthetic data, no login. Uses its own database and freezes application
    # settings, so it can never expose or alter a real configuration.
    demo: bool = False
    demo_sonarr_url: str = "http://127.0.0.1:18989"
    demo_radarr_url: str = "http://127.0.0.1:17878"
    demo_prowlarr_url: str = "http://127.0.0.1:19696"

    @field_validator("url_base")
    @classmethod
    def _normalize_url_base(cls, value: str) -> str:
        value = value.strip().strip("/")
        return f"/{value}" if value else ""

    @property
    def stream_domain_list(self) -> list[str]:
        return [name.strip().lower() for name in self.stream_domains.split(",") if name.strip()]

    @property
    def database_path(self) -> Path:
        return self.config_dir / ("demo.db" if self.demo else "harvestarr.db")


@lru_cache
def get_settings() -> Settings:
    return Settings()
