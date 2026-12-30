"""Rating answers, and what an administrator sees of the ratings.

Only the person who asked can rate, and not an answer now hidden from them. An administrator sees
the question, but the answer only if their own departments allow every document it cites.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Engine

from app.repositories import documents
from app.repositories import feedback as repository
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal
from app.services.search import clean

# The newest ratings listed.
LISTED = 100


class AnswerNotFound(Exception):
    """No such answer, not the asker's, or hidden from them: these are not told apart."""


@dataclass(frozen=True)
class RatedAnswer:
    id: UUID
    question: str
    # None when the administrator may not read it.
    answer: str | None
    documents: list[str]
    rating: int
    comment: str | None
    rated_at: datetime


class FeedbackService:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def rate(self, principal: Principal, answer_id: UUID, rating: int, comment: str | None) -> None:
        """A comment is kept only with a poor rating."""
        comment = (clean(comment) or None) if comment and rating < 0 else None
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            answer = repository.owned_answer(connection, answer_id, principal.subject)
            if answer is None:
                raise AnswerNotFound
            cited = [UUID(s["document_id"]) for s in answer["sources"]]
            if not set(cited) <= documents.visible_ids(connection, cited, principal.departments):
                raise AnswerNotFound
            repository.save(connection, principal.tenant_id, answer_id, rating, comment)

    def ratings(self, admin: Principal, include_good: bool) -> list[RatedAnswer]:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            rows = repository.list_rated(connection, include_good, LISTED)
            visible = documents.visible_ids(
                connection,
                [UUID(s["document_id"]) for row in rows for s in row["sources"]],
                admin.departments,
            )
        return [
            RatedAnswer(
                row["id"],
                row["question"],
                row["answer"]
                if all(UUID(s["document_id"]) in visible for s in row["sources"])
                else None,
                [s["title"] for s in row["sources"]],
                row["rating"],
                row["comment"],
                row["rated_at"],
            )
            for row in rows
        ]
