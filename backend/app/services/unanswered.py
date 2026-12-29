"""The unanswered questions of an administrator's own tenant."""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine

from app.repositories import audit
from app.repositories import unanswered as repository
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal

# The newest open questions listed.
LISTED = 100


class QuestionNotFound(Exception):
    """No such unanswered question in this tenant."""


@dataclass(frozen=True)
class UnansweredQuestion:
    id: UUID
    question: str
    asked_at: datetime


class UnansweredService:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def open_questions(self, admin: Principal) -> list[UnansweredQuestion]:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            rows = repository.list_open(connection, LISTED)
        return [UnansweredQuestion(r["id"], r["question"], r["asked_at"]) for r in rows]

    def resolve(self, admin: Principal, question_id: UUID) -> None:
        """Resolving one that is already resolved changes and records nothing."""
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            if repository.resolve(connection, question_id):
                audit.record(
                    connection, admin.tenant_id, admin.subject, "question.resolve", question_id
                )
            elif not repository.exists(connection, question_id):
                raise QuestionNotFound
