"""Story 5.1: a value that fails in a query or a sign-in is not written to a service log.

The planted values are looked for here in the application's own logs, and by
scripts/check-logs.sh in the PostgreSQL and Keycloak logs after the tests.
"""

import logging
import traceback

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DataError

from app.api.auth import get_verifier
from app.main import app
from app.repositories.database import DatabaseFailed, database_url, without_values
from app.services.auth import TokenVerifier
from tests.tokens import AUDIENCE, ISSUER, StaticKeys, token

EMAIL = "planted-in-logs@example.invalid"
SECRET = "planted-in-logs-secret"


def failing_query(value: str) -> None:
    """PostgreSQL's message for this quotes the value."""
    engine = create_engine(database_url(), hide_parameters=True)
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT CAST(:value AS uuid)"), {"value": value})
    finally:
        engine.dispose()


@pytest.mark.parametrize("value", [EMAIL, SECRET])
def test_the_database_is_asked_something_it_refuses(value: str) -> None:
    with pytest.raises(DataError, match=value):
        failing_query(value)


def test_a_database_error_leaves_the_worker_without_its_values() -> None:
    with pytest.raises(DatabaseFailed) as raised, without_values():
        failing_query(EMAIL)

    printed = "".join(traceback.format_exception(raised.value))
    assert EMAIL not in printed and "DataError" in printed


def test_an_unexpected_database_error_in_the_api_is_logged_by_type_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.add_api_route("/test-only/database-error", lambda: failing_query(EMAIL))
    try:
        with caplog.at_level(logging.DEBUG):
            response = TestClient(app).get(
                "/test-only/database-error", headers={"Authorization": f"Bearer {token()}"}
            )
    finally:
        app.router.routes.pop()
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert EMAIL not in response.text and EMAIL not in caplog.text
    assert "DataError" in caplog.text


def test_a_failed_sign_in_reaches_keycloak() -> None:
    """Keycloak would log the username."""
    import os

    reply = httpx2.post(
        f"{os.environ['AUTH_ISSUER']}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "helpdesk-dev-cli",
            "username": EMAIL,
            "password": SECRET,
        },
        timeout=10,
    )

    assert reply.json()["error"] == "invalid_grant"
