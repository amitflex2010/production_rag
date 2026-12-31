"""Story 5.3: a prepared statement can switch to a plan made for no tenant in particular, which for
a large tenant takes longer than the statement limit. The API's connections must not prepare."""

from uuid import UUID

from sqlalchemy import Engine, text

from app.repositories.database import get_engine
from app.repositories.tenant import tenant_transaction
from tests.test_search import admin_db  # noqa: F401
from tests.tokens import TENANT


def test_a_query_repeated_on_one_connection_is_never_prepared(
    admin_db: Engine,  # noqa: F811
) -> None:
    query = text("SELECT count(*) FROM chunks WHERE position >= :from_position")
    # psycopg prepares a query after five runs; the pool gives the same connection back.
    for _ in range(12):
        with tenant_transaction(get_engine(), UUID(TENANT)) as connection:
            connection.execute(query, {"from_position": 0})

    with get_engine().connect() as connection:
        prepared = connection.execute(text("SELECT count(*) FROM pg_prepared_statements"))
        assert prepared.scalar_one() == 0
