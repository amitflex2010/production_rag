from pydantic import Field, SecretStr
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
