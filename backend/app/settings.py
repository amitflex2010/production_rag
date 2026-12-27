from pathlib import Path

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="APP_")

    name: str = "Helpdesk assistant"


settings = Settings()


class DatabaseSettings(BaseSettings):
    """Connection details from DB_* variables. Read only when a database is needed."""

    model_config = SettingsConfigDict(env_prefix="DB_")

    host: str
    port: int = 5432
    name: str
    user: str
    password: SecretStr | None = None
    connect_timeout_seconds: int = 5


class RolePasswords(BaseSettings):
    """Passwords the bootstrap step gives the two database roles."""

    model_config = SettingsConfigDict(env_prefix="DB_")

    admin_password: SecretStr = Field(min_length=1)
    app_password: SecretStr = Field(min_length=1)


class StorageSettings(BaseSettings):
    """Where uploaded files go, from STORAGE_* variables."""

    model_config = SettingsConfigDict(env_prefix="STORAGE_")

    path: Path


class QueueSettings(BaseSettings):
    """The job queue, from QUEUE_* variables."""

    model_config = SettingsConfigDict(env_prefix="QUEUE_")

    url: str = Field(min_length=1)


class WorkerSettings(BaseSettings):
    """Retry and recovery timing, from WORKER_* variables."""

    model_config = SettingsConfigDict(env_prefix="WORKER_")

    retry_min_ms: int = Field(default=1000, ge=1)
    retry_max_ms: int = Field(default=10_000, ge=1)
    # Versions still waiting after this long are queued again.
    queued_seconds: int = Field(default=60, ge=0)
    # Processing for longer than this means the worker died.
    stale_seconds: int = Field(default=600, ge=10)
    sweep_seconds: int = Field(default=60, ge=1)


class EmbeddingSettings(BaseSettings):
    """The embedding model, from EMBEDDING_* variables. Only the worker reads these."""

    model_config = SettingsConfigDict(env_prefix="EMBEDDING_")

    api_key: SecretStr | None = None
    model: str = "text-embedding-3-small"
    base_url: AnyHttpUrl = AnyHttpUrl("https://api.openai.com/v1")
    timeout_seconds: float = Field(default=30, gt=0)
    retries: int = Field(default=2, ge=0, le=5)


class AuthSettings(BaseSettings):
    """How to check tokens, from AUTH_* variables."""

    model_config = SettingsConfigDict(env_prefix="AUTH_")

    issuer: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    jwks_url: AnyHttpUrl
    jwks_timeout_seconds: float = 5
