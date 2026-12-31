from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import URL, Engine, create_engine
from sqlalchemy.exc import SQLAlchemyError

from app.settings import DatabaseSettings

# Created by app.repositories.bootstrap.
ADMIN_ROLE = "helpdesk_admin"
APP_ROLE = "app_rw"
STATEMENT_TIMEOUT_MS = 5000


def database_url(user: str | None = None) -> URL:
    """URL from the DB_* settings, optionally for a different role."""
    settings = DatabaseSettings()
    return URL.create(
        "postgresql+psycopg",
        username=user or settings.user,
        password=settings.password.get_secret_value() if settings.password else None,
        host=settings.host,
        port=settings.port,
        database=settings.name,
        query={"connect_timeout": str(settings.connect_timeout_seconds)},
    )


@lru_cache
def get_engine() -> Engine:
    """The API's connections. Always the role that row-level security binds, whatever DB_USER is."""
    return create_engine(
        database_url(user=APP_ROLE),
        pool_pre_ping=True,
        # Keeps bound values (later: emails, questions) out of error text, and so out of logs.
        hide_parameters=True,
        connect_args={
            "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS}",
            # A prepared statement can switch to a plan made for no tenant in particular, which
            # for a large tenant runs past the statement limit (story 5.3).
            "prepare_threshold": None,
        },
    )


class DatabaseFailed(Exception):
    """Carries only the kind of failure."""


@contextmanager
def without_values() -> Iterator[None]:
    """A database's message can quote what was sent to it, so only its type leaves this block."""
    try:
        yield
    except SQLAlchemyError as error:
        raise DatabaseFailed(type(error).__name__) from None
