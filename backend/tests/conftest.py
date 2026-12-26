from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from app.repositories.bootstrap import bootstrap
from app.repositories.database import database_url

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"
# The test database uses trust authentication, so these are never checked.
ADMIN_PASSWORD = SecretStr("unused-admin")
APP_PASSWORD = SecretStr("unused-app")


def run_bootstrap() -> None:
    bootstrap(database_url(user="postgres"), ADMIN_PASSWORD, APP_PASSWORD)


@pytest.fixture(scope="session", autouse=True)
def roles() -> None:
    run_bootstrap()


@pytest.fixture
def config() -> Iterator[Config]:
    alembic_config = Config(str(ALEMBIC_INI))
    command.downgrade(alembic_config, "base")
    yield alembic_config
    command.downgrade(alembic_config, "base")
