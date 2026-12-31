from decimal import Decimal
from pathlib import Path

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.repositories.answerer import ReasoningEffort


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


class MailSettings(BaseSettings):
    """The mail server, from MAIL_* variables. Only the worker reads these."""

    model_config = SettingsConfigDict(env_prefix="MAIL_")

    # None: tickets are kept and their email waits.
    host: str | None = None
    port: int = 1025
    sender: str = "helpdesk@helpdesk.example"
    timeout_seconds: float = Field(default=10, gt=0, le=30)


class EmbeddingSettings(BaseSettings):
    """The embedding model, from EMBEDDING_* variables, for the worker and the API."""

    model_config = SettingsConfigDict(env_prefix="EMBEDDING_")

    api_key: SecretStr | None = None
    model: str = "text-embedding-3-small"
    base_url: AnyHttpUrl = AnyHttpUrl("https://api.openai.com/v1")
    timeout_seconds: float = Field(default=30, gt=0)
    retries: int = Field(default=2, ge=0, le=5)


class AnswerSettings(BaseSettings):
    """The answer model, from ANSWER_* variables. Only the API reads these."""

    model_config = SettingsConfigDict(env_prefix="ANSWER_")

    api_key: SecretStr | None = None
    model: str = "gpt-6-luna"
    base_url: AnyHttpUrl = AnyHttpUrl("https://api.openai.com/v1")
    reasoning_effort: ReasoningEffort = "low"
    # Includes the tokens the model reasons with.
    max_output_tokens: int = Field(default=2000, ge=100)
    timeout_seconds: float = Field(default=20, gt=0)
    retries: int = Field(default=1, ge=0, le=5)


class QuestionSettings(BaseSettings):
    """How many questions one user may ask, from QUESTIONS_* variables."""

    model_config = SettingsConfigDict(env_prefix="QUESTIONS_")

    per_minute: int = Field(default=10, ge=1)
    per_day: int = Field(default=200, ge=1)


class QuotaSettings(BaseSettings):
    """What a tenant may use unless it has limits of its own, from QUOTA_* variables."""

    model_config = SettingsConfigDict(env_prefix="QUOTA_")

    questions_per_month: int = Field(default=5000, ge=0)
    # New documents and new versions.
    uploads_per_day: int = Field(default=100, ge=0)


class AuthSettings(BaseSettings):
    """How to check tokens, from AUTH_* variables."""

    model_config = SettingsConfigDict(env_prefix="AUTH_")

    issuer: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    jwks_url: AnyHttpUrl
    jwks_timeout_seconds: float = 5


class KeycloakSettings(BaseSettings):
    """The identity provider's admin login, from KEYCLOAK_* variables, for tenant setup only."""

    model_config = SettingsConfigDict(env_prefix="KEYCLOAK_")

    url: AnyHttpUrl
    realm: str = "helpdesk"
    admin_username: str = Field(min_length=1)
    admin_password: SecretStr = Field(min_length=1)
    timeout_seconds: float = Field(default=10, gt=0, le=30)


class Price(BaseModel):
    """US dollars for a million tokens."""

    input: Decimal
    cached_input: Decimal
    # For input written to the cache, in place of the input rate.
    cache_write: Decimal
    output: Decimal


class UsageSettings(BaseSettings):
    """OpenAI's published US dollar prices per million tokens, from USAGE_* variables."""

    model_config = SettingsConfigDict(env_prefix="USAGE_")

    # From developers.openai.com. Long prompts (over 272k tokens) cost more; ours are far shorter.
    prices: dict[str, Price] = {
        "gpt-6-luna": Price(
            input=Decimal("0.10"),
            cached_input=Decimal("0.01"),
            cache_write=Decimal("0.125"),
            output=Decimal("0.50"),
        ),
        "text-embedding-3-small": Price(
            input=Decimal("0.02"),
            cached_input=Decimal("0.02"),
            cache_write=Decimal("0.02"),
            output=Decimal("0"),
        ),
    }
    prices_date: str = "2026-12-31"
