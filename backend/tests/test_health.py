import pytest
from fastapi.testclient import TestClient

from app.main import app


def test_health_returns_200_and_ok_status() -> None:
    response = TestClient(app).get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_the_api_does_not_describe_itself(path: str) -> None:
    assert TestClient(app).get(path).status_code == 404
