from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:3001",
    "tauri://localhost",
    "http://tauri.localhost",
]


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables and a local .env file."""

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "Music Platform API"
    service_name: str = "music-platform-api"
    environment: Literal["development", "test", "staging", "production"] = "development"
    api_v1_prefix: str = "/api/v1"
    log_level: str = "INFO"
    cors_origins: list[str] = Field(default_factory=lambda: list(DEFAULT_CORS_ORIGINS))

    database_url: str = (
        "postgresql+asyncpg://musicplatform:musicplatform@localhost:5432/musicplatform"
    )
    redis_url: str = "redis://localhost:6379/0"

    # Custom S3 endpoint (MinIO / moto). Set to an empty string or leave unset to use AWS S3.
    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: SecretStr = SecretStr("minioadmin")
    s3_bucket_media: str = "music-platform-media"
    s3_region: str = "us-east-1"

    # Curator Desk access. Curators authenticate with a bearer token until accounts exist
    # (Phase 3). An empty token disables the Curator Desk API entirely.
    curator_api_token: SecretStr = SecretStr("")
    curator_name: str = "curator"

    # Openverse provider adapter (https://api.openverse.org/v1). A bearer token is optional;
    # anonymous access works but has much lower search limits (see docs/sources.md).
    openverse_api_url: str = "https://api.openverse.org/v1"
    openverse_access_token: SecretStr = SecretStr("")
    curator_user_agent: str = (
        "music-platform-curator/0.2 (+https://github.com/naitik7844/music-platform)"
    )
    media_fetch_timeout_seconds: float = 60.0
    media_fetch_max_bytes: int = 150 * 1024 * 1024

    # Media processing worker.
    worker_queue_name: str = "music-platform:media-jobs"
    worker_max_attempts: int = 2
    worker_poll_timeout_seconds: int = 5
    worker_stale_job_seconds: int = 900
    ffmpeg_binary: str = "ffmpeg"
    ffmpeg_timeout_seconds: int = 300
    ffmpeg_sandbox_prefix: str = ""
    max_audio_duration_seconds: int = 3600
    media_presign_ttl_seconds: int = 300

    @field_validator("s3_endpoint_url", mode="before")
    @classmethod
    def blank_s3_endpoint_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("api_v1_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/"):
            raise ValueError("API prefix must start with '/'")
        if len(value) > 1 and value.endswith("/"):
            raise ValueError("API prefix must not end with '/'")
        return value

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, value: str) -> str:
        level = value.upper()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("Unsupported log level")
        return level

    @field_validator(
        "media_fetch_timeout_seconds",
        "media_fetch_max_bytes",
        "worker_max_attempts",
        "worker_poll_timeout_seconds",
        "worker_stale_job_seconds",
        "ffmpeg_timeout_seconds",
        "max_audio_duration_seconds",
        "media_presign_ttl_seconds",
    )
    @classmethod
    def validate_positive_numbers(cls, value: int | float) -> int | float:
        if value <= 0:
            raise ValueError("Value must be greater than zero")
        return value

    @field_validator("media_presign_ttl_seconds")
    @classmethod
    def validate_presign_ttl(cls, value: int) -> int:
        if value > 3600:
            raise ValueError("Presigned URL lifetime must not exceed 3600 seconds")
        return value

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def curator_configured(self) -> bool:
        return bool(self.curator_api_token.get_secret_value().strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
