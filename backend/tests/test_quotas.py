"""Story 5.2: a tenant over quota is refused with a clear message; others are unaffected."""

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import ProgrammingError

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.api.questions import get_answer_model, get_limiter, get_question_embedder
from app.api.quotas import get_quota_settings
from app.main import app
from app.quota import run
from app.repositories import metering
from app.repositories.answerer import AnswerUnavailable, ModelReply, Source
from app.repositories.database import get_engine
from app.repositories.storage import LocalStorage
from app.repositories.tenant import tenant_transaction
from app.services.auth import TokenVerifier
from app.services.quotas import next_day, next_month
from app.settings import QuotaSettings
from tests.test_conversations import Model
from tests.test_search import Questions, add, admin_db  # noqa: F401
from tests.test_uploads import ADMIN, PDF, NoQueue
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

PATHS = ("/questions", "/questions/stream")


class Counting:
    """A personal limit that notes how often it was asked."""

    def __init__(self) -> None:
        self.taken = 0

    def seconds_to_wait(self, tenant_id: UUID, subject: str) -> int:
        self.taken += 1
        return 0


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def personal() -> Counting:
    return Counting()


def limits(questions: int = 2, uploads: int = 2) -> None:
    settings = QuotaSettings(questions_per_month=questions, uploads_per_day=uploads)
    app.dependency_overrides[get_quota_settings] = lambda: settings


@pytest.fixture
def client(
    admin_db: Engine,  # noqa: F811
    model: Model,
    personal: Counting,
    tmp_path: Path,
) -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_question_embedder] = Questions
    app.dependency_overrides[get_answer_model] = lambda: model
    app.dependency_overrides[get_limiter] = lambda: personal
    app.dependency_overrides[get_storage] = lambda: LocalStorage(tmp_path / "files")
    app.dependency_overrides[get_queue] = NoQueue
    limits()
    for tenant in (TENANT, OTHER_TENANT):
        add(admin_db, "Leave", tenant=tenant)
    yield TestClient(app)
    app.dependency_overrides.clear()


def headers(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(**claims)}"}


def ask(client: TestClient, path: str = "/questions", **claims: Any) -> Any:
    return client.post(path, json={"question": "alpha?"}, headers=headers(**claims))


def upload(client: TestClient, **claims: Any) -> Any:
    files = {"file": ("leave.pdf", PDF)}
    return client.post("/admin/documents", files=files, headers=headers(**{**ADMIN, **claims}))


def replace(client: TestClient, document: str) -> Any:
    files = {"file": ("leave.pdf", PDF)}
    url = f"/admin/documents/{document}/versions"
    return client.post(url, files=files, headers=headers(**ADMIN))


def sql(engine: Engine, statement: str, **values: Any) -> None:
    with engine.begin() as connection:
        connection.execute(text(statement), values)


def count(engine: Engine, table: str) -> int:
    with engine.connect() as connection:
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())


def command(engine: Engine, *arguments: str) -> str:
    said: list[str] = []
    defaults = QuotaSettings(questions_per_month=2, uploads_per_day=2)
    run(list(arguments), engine, defaults, said.append)
    return "\n".join(said)


@pytest.mark.parametrize("path", PATHS)
def test_a_tenant_over_its_quota_is_refused_and_another_is_not(
    client: TestClient, model: Model, path: str
) -> None:
    assert [ask(client, path).status_code for _ in range(2)] == [200, 200]

    # Counted for the tenant, not for the person asking.
    refused = ask(client, path, sub="someone-else")

    assert refused.status_code == 429
    detail = refused.json()["detail"]
    assert detail["code"] == "question_quota"
    assert detail["message"].startswith(
        "Your organisation has reached its question limit for this month. It resets on 1 "
    )
    assert 0 < int(refused.headers["retry-after"]) <= 31 * 24 * 60 * 60
    assert len(model.asked) == 2
    assert ask(client, path, tenant_id=OTHER_TENANT).status_code == 200


def test_a_refused_question_costs_nothing_and_uses_none_of_the_persons_own_limit(
    client: TestClient,
    personal: Counting,
    admin_db: Engine,  # noqa: F811
) -> None:
    limits(questions=1)
    ask(client)
    rows = count(admin_db, "usage_log")

    assert ask(client).status_code == 429

    assert personal.taken == 1
    assert count(admin_db, "usage_log") == rows


def test_both_question_routes_share_the_count(client: TestClient) -> None:
    ask(client, "/questions")
    ask(client, "/questions/stream")

    assert ask(client, "/questions").status_code == 429


class Unreachable(Model):
    """Fails as the real client does, after noting the request it sent."""

    def answer(self, question: str, passages: Sequence[Source]) -> ModelReply:
        with metering.measured("answer", "gpt-6-luna"):
            raise AnswerUnavailable("down")


def test_a_question_that_failed_after_reaching_a_model_counts(client: TestClient) -> None:
    limits(questions=1)
    app.dependency_overrides[get_answer_model] = Unreachable
    assert ask(client).status_code == 503

    assert ask(client).status_code == 429


def test_last_months_questions_do_not_count(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    limits(questions=1)
    # A second before this month, in UTC.
    sql(
        admin_db,
        "INSERT INTO usage_log (tenant_id, kind, latency_ms, at) VALUES (:t, 'question', 1, "
        "date_trunc('month', now(), 'UTC') - interval '1 second')",
        t=TENANT,
    )

    assert ask(client).status_code == 200


def test_the_counts_reset_at_the_start_of_the_next_month_and_day() -> None:
    december = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    june = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)

    assert next_month(december) == datetime(2027, 1, 1, tzinfo=UTC)
    assert next_month(june) == datetime(2026, 7, 1, tzinfo=UTC)
    assert next_day(december) == datetime(2027, 1, 1, tzinfo=UTC)


def test_a_tenants_own_limit_replaces_the_default(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    sql(admin_db, "UPDATE tenants SET monthly_question_limit = 0 WHERE id = :t", t=TENANT)

    assert ask(client).status_code == 429
    assert ask(client, tenant_id=OTHER_TENANT).status_code == 200


def test_a_token_for_a_tenant_that_is_not_set_up_is_refused(
    client: TestClient, model: Model
) -> None:
    refused = ask(client, tenant_id="33333333-3333-4333-8333-333333333333")

    assert refused.status_code == 409
    assert model.asked == []


def test_uploads_over_the_days_limit_are_refused_and_keep_nothing(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
    tmp_path: Path,
) -> None:
    first = upload(client)
    assert first.status_code == 201
    assert replace(client, first.json()["id"]).status_code == 201
    versions = count(admin_db, "document_versions")

    for refused in (upload(client), replace(client, first.json()["id"])):
        assert refused.status_code == 429
        assert refused.json()["detail"] == {
            "code": "upload_quota",
            "message": "Your organisation has reached its upload limit for today. "
            "It resets at 00:00 UTC.",
        }
        assert 0 < int(refused.headers["retry-after"]) <= 24 * 60 * 60
    assert count(admin_db, "document_versions") == versions
    assert len([p for p in (tmp_path / "files").rglob("*") if p.is_file()]) == 2
    assert upload(client, tenant_id=OTHER_TENANT).status_code == 201


def test_deleting_a_document_does_not_free_up_uploads(client: TestClient) -> None:
    limits(uploads=1)
    document = upload(client).json()["id"]
    client.delete(f"/admin/documents/{document}", headers=headers(**ADMIN))

    assert upload(client).status_code == 429


def test_yesterdays_uploads_do_not_count(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    limits(uploads=1)
    sql(
        admin_db,
        "INSERT INTO audit_log (tenant_id, actor, action, at) VALUES (:t, 'x', "
        "'document.upload', date_trunc('day', now(), 'UTC') - interval '1 second')",
        t=TENANT,
    )

    assert upload(client).status_code == 201


def test_someone_who_is_not_an_administrator_is_still_told_so(client: TestClient) -> None:
    limits(uploads=0)

    assert upload(client, roles=["employee"]).status_code == 403


def test_the_application_cannot_change_a_limit(client: TestClient) -> None:
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        tenant_transaction(get_engine(), UUID(TENANT)) as connection,
    ):
        connection.execute(text("UPDATE tenants SET monthly_question_limit = 1000000"))


def test_the_operator_sees_each_tenants_use_and_can_change_its_limits(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    sql(admin_db, "UPDATE tenants SET name = 'Fernhollow' WHERE id = :t", t=TENANT)
    ask(client)
    ask(client)
    upload(client)
    assert ask(client).status_code == 429

    shown = command(admin_db)

    row = next(line for line in shown.splitlines() if line.startswith("Fernhollow"))
    assert row.split() == ["Fernhollow", "2", "of", "2", "(default)", "1", "of", "2", "(default)"]

    command(admin_db, "fernhollow", "--questions", "5", "--uploads", "0")

    assert ask(client).status_code == 200
    assert upload(client).status_code == 429

    command(admin_db, "Fernhollow", "--questions", "default", "--uploads", "default")

    assert ask(client).status_code == 429
    assert upload(client).status_code == 201


@pytest.mark.parametrize(
    "arguments",
    [
        ("Nobody", "--questions", "5"),
        ("Sample", "--questions", "5"),  # two tenants have this name
        ("--questions", "5"),
        ("Sample", "--questions", "-1"),
        ("Sample", "--questions", "lots"),
    ],
)
def test_the_operator_command_changes_nothing_when_it_is_unsure(
    admin_db: Engine,  # noqa: F811
    arguments: tuple[str, ...],
) -> None:
    with pytest.raises(SystemExit) as stopped:
        command(admin_db, *arguments)

    assert stopped.value.code
    with admin_db.connect() as connection:
        query = text("SELECT count(*) FROM tenants WHERE monthly_question_limit IS NOT NULL")
        assert connection.execute(query).scalar_one() == 0
