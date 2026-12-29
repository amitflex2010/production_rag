"""Story 3.5: a request body is capped before sign-in is checked. Uploads have their own cap."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.api.body_limit import MAX_BYTES
from app.main import app

DOCUMENT = "11111111-2222-4333-8444-555555555555"


@pytest.fixture
def client() -> Iterator[TestClient]:
    yield TestClient(app)


def pieces(size: int) -> Iterator[bytes]:
    """No Content-Length is sent for a body given this way."""
    for _ in range(size // 1024 + 1):
        yield b"a" * 1024


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/questions"),
        ("POST", "/questions/stream"),
        ("PUT", f"/admin/documents/{DOCUMENT}/departments"),
        ("POST", "/admin/documents/"),
        ("PUT", "/admin/documents"),
        ("POST", "/anything"),
    ],
)
@pytest.mark.parametrize("declared", [True, False], ids=["declared", "chunked"])
def test_a_large_body_is_refused_without_sign_in(
    client: TestClient, method: str, path: str, declared: bool
) -> None:
    body = b"a" * (MAX_BYTES + 1) if declared else pieces(MAX_BYTES)

    response = client.request(
        method, path, content=body, headers={"Content-Type": "multipart/form-data; boundary=x"}
    )

    assert response.status_code == 413
    assert response.json() == {"detail": "Request too large"}


@pytest.mark.parametrize("path", ["/admin/documents", f"/admin/documents/{DOCUMENT}/versions"])
def test_uploads_are_left_to_their_own_limit(client: TestClient, path: str) -> None:
    # Not signed in: refused for that, and not for the size.
    assert client.post(path, content=b"a" * (MAX_BYTES + 1)).status_code == 401


@pytest.mark.parametrize("chunked", [True, False])
def test_an_ordinary_body_arrives_whole(client: TestClient, chunked: bool) -> None:
    sent = json.dumps({"question": "q" * 1000}).encode()
    body = iter([sent[:10], sent[10:]]) if chunked else sent

    response = client.post("/questions", content=body, headers={"Content-Type": "application/json"})

    assert response.status_code == 401
