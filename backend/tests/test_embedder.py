"""Story 2.4: the real OpenAI client, against a local stand-in."""

import socket

import pytest
from pydantic import SecretStr

from app.repositories.embedder import (
    DIMENSIONS,
    EmbeddingRejected,
    EmbeddingUnavailable,
    OpenAIEmbedder,
)
from tests.openai_fake import fake_openai

KEY = "test-key-not-real"


def client(url: str, key: str | None = KEY, timeout: float = 5) -> OpenAIEmbedder:
    return OpenAIEmbedder(
        SecretStr(key) if key is not None else None,
        model="text-embedding-3-small",
        base_url=url,
        timeout_seconds=timeout,
        retries=1,
    )


def test_vectors_come_back_in_the_order_the_texts_were_sent() -> None:
    with fake_openai() as server:
        vectors = client(server.url).embed(["first", "second"])

    assert [(len(v), v[0]) for v in vectors] == [(DIMENSIONS, 1.0), (DIMENSIONS, 2.0)]
    assert server.requests[0]["input"] == ["first", "second"]
    assert server.requests[0]["model"] == "text-embedding-3-small"
    assert server.keys == [f"Bearer {KEY}"]


@pytest.mark.parametrize(
    ("status", "reason", "requests"),
    [
        (401, "Waiting for OpenAI: the API key was rejected", 1),
        (403, "Waiting for OpenAI: the API key was rejected", 1),
        (404, "Waiting for OpenAI: it refused the request", 1),
        (429, "Waiting for OpenAI: rate limit or quota reached", 2),
        (500, "Waiting for OpenAI: it could not be reached", 2),
    ],
)
def test_a_service_problem_is_reported_without_quoting_openai(
    status: int, reason: str, requests: int
) -> None:
    with fake_openai() as server:
        server.status = status
        with pytest.raises(EmbeddingUnavailable) as raised:
            client(server.url).embed(["private words"])

    assert str(raised.value) == reason
    assert raised.value.__cause__ is None and raised.value.__suppress_context__
    assert len(server.requests) == requests  # limited retries


def test_refused_text_is_a_problem_with_the_file() -> None:
    with fake_openai() as server:
        server.status = 400
        with pytest.raises(EmbeddingRejected) as raised:
            client(server.url).embed(["private words"])

    assert str(raised.value) == "OpenAI could not process the text"


def test_a_slow_answer_times_out() -> None:
    with fake_openai() as server:
        server.delay = 1
        with pytest.raises(EmbeddingUnavailable, match="could not be reached"):
            client(server.url, timeout=0.2).embed(["a"])


def test_an_unreachable_service_is_unavailable() -> None:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]

    with pytest.raises(EmbeddingUnavailable, match="could not be reached"):
        client(f"http://127.0.0.1:{port}/v1").embed(["a"])


def test_a_vector_of_the_wrong_size_is_not_accepted() -> None:
    with fake_openai() as server:
        server.dimensions = 3
        with pytest.raises(EmbeddingUnavailable, match="unexpected answer"):
            client(server.url).embed(["a"])


@pytest.mark.parametrize("key", [None, "", "  "])
def test_without_a_key_nothing_is_sent(key: str | None) -> None:
    with fake_openai() as server:
        with pytest.raises(EmbeddingUnavailable, match="no API key is set"):
            client(server.url, key).embed(["a"])

    assert server.requests == []
