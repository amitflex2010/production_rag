"""Acceptance for story 3.5: excess requests get 429. The counts are kept in a real Redis."""

import os
import time
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.auth import get_verifier
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.main import app
from app.repositories.limiter import RateLimiter, RedisLimiter
from app.services.auth import TokenVerifier
from tests.test_conversations import Model
from tests.test_search import Questions, add, admin_db  # noqa: F401
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

REDIS = os.environ.get("QUEUE_URL", "redis://redis:6379/0")


def limiter(*limits: tuple[int, int]) -> RedisLimiter:
    return RedisLimiter(REDIS, limits or [(2, 60)])


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def use(admin_db: Engine, model: Model) -> Iterator[Any]:  # noqa: F811
    """A client whose questions are limited by the given limiter."""

    def client(limit: RateLimiter) -> TestClient:
        app.dependency_overrides[get_limiter] = lambda: limit
        return TestClient(app)

    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_question_embedder] = Questions
    app.dependency_overrides[get_answer_model] = lambda: model
    add(admin_db, "Leave")
    yield client
    app.dependency_overrides.clear()


def ask(
    client: TestClient, path: str = "/questions", question: str = "alpha?", **claims: Any
) -> Any:
    headers = {"Authorization": f"Bearer {token(**claims)}"}
    return client.post(path, json={"question": question}, headers=headers)


def someone() -> str:
    """A subject nobody has counted yet."""
    return str(uuid4())


def test_a_request_over_the_limit_gets_429_and_reaches_nothing(
    use: Any,
    model: Model,
    admin_db: Engine,  # noqa: F811
) -> None:
    client, sub = use(limiter()), someone()
    assert ask(client, "/questions/stream", sub=sub).status_code == 200
    assert ask(client, "/questions/stream", sub=sub).status_code == 200

    refused = ask(client, "/questions/stream", sub=sub)

    assert refused.status_code == 429
    assert 0 < int(refused.headers["retry-after"]) <= 60
    assert len(model.asked) == 2
    with admin_db.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM conversations")).scalar_one() == 2


def test_both_question_endpoints_share_one_count(use: Any) -> None:
    client, sub = use(limiter()), someone()
    ask(client, "/questions", sub=sub)
    ask(client, "/questions/stream", sub=sub)

    assert ask(client, "/questions", sub=sub).status_code == 429
    assert ask(client, "/questions/stream", sub=sub).status_code == 429


def test_failed_and_invalid_questions_count_too(use: Any) -> None:
    client, sub = use(limiter()), someone()
    assert ask(client, question="a" * 2000, sub=sub).status_code == 422
    assert ask(client, question="", sub=sub).status_code == 422

    assert ask(client, sub=sub).status_code == 429


def test_each_user_of_each_tenant_is_counted_apart(use: Any) -> None:
    client, sub = use(limiter((1, 60))), someone()
    assert ask(client, sub=sub).status_code == 200
    assert ask(client, sub=sub).status_code == 429

    assert ask(client, sub=someone()).status_code == 200
    assert ask(client, sub=sub, tenant_id=OTHER_TENANT).status_code == 200


def test_reading_saved_chats_is_not_limited(use: Any) -> None:
    client, sub = use(limiter((1, 60))), someone()
    ask(client, sub=sub)
    headers = {"Authorization": f"Bearer {token(sub=sub)}"}

    assert client.get("/conversations", headers=headers).status_code == 200


def test_sign_in_is_checked_before_anything_is_counted(use: Any) -> None:
    client = use(RedisLimiter("redis://nothing.invalid:6379/0", [(1, 60)]))

    assert client.post("/questions", json={"question": "alpha?"}).status_code == 401


def test_without_redis_questions_are_refused(use: Any, model: Model) -> None:
    client = use(RedisLimiter("redis://nothing.invalid:6379/0", [(1, 60)]))

    response = ask(client, sub=someone())

    assert response.status_code == 503
    assert response.json() == {"detail": "Answers are temporarily unavailable"}
    assert model.asked == []


def test_the_count_starts_again_after_the_window() -> None:
    limit, tenant, sub = limiter((1, 1)), UUID(TENANT), someone()
    assert limit.seconds_to_wait(tenant, sub) == 0
    assert limit.seconds_to_wait(tenant, sub) > 0

    time.sleep(1.1)

    assert limit.seconds_to_wait(tenant, sub) == 0


def test_the_longer_window_still_holds_and_refusals_do_not_use_it_up() -> None:
    limit, tenant, sub = limiter((1, 1), (2, 3600)), UUID(TENANT), someone()
    assert limit.seconds_to_wait(tenant, sub) == 0
    for _ in range(5):
        assert 0 < limit.seconds_to_wait(tenant, sub) <= 1
    time.sleep(1.1)
    assert limit.seconds_to_wait(tenant, sub) == 0
    time.sleep(1.1)

    assert limit.seconds_to_wait(tenant, sub) > 60
