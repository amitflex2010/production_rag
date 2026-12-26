from sqlalchemy import URL

from app.settings import DatabaseSettings


def database_url() -> URL:
    settings = DatabaseSettings()
    return URL.create(
        "postgresql+psycopg",
        username=settings.user,
        password=settings.password.get_secret_value() if settings.password else None,
        host=settings.host,
        port=settings.port,
        database=settings.name,
        query={"connect_timeout": str(settings.connect_timeout_seconds)},
    )
