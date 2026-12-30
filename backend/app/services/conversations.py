"""Saved conversations and follow-up questions. Only the owner can read or continue one.

A follow-up is rewritten into a question that stands alone, and only that is searched and
answered, with the asker's departments as they are now. A saved answer is hidden from its owner
once they may no longer see a document it cites.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import Connection, Engine, RowMapping
from sqlalchemy.exc import SQLAlchemyError

from app.repositories import conversations as repository
from app.repositories import documents
from app.repositories.answerer import AnswerModel, Turn
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal
from app.services.questions import Answer, QuestionService
from app.services.search import MAX_QUESTION, InvalidQuestion, clean

# How many earlier exchanges a follow-up is rewritten from.
TURNS = 3
# The newest conversations listed.
LISTED = 50
HIDDEN = "This answer is no longer available to you."

logger = logging.getLogger(__name__)


class ConversationNotFound(Exception):
    """No such conversation, or not the asker's: the two are not told apart."""


class ConversationFailed(Exception):
    pass


@dataclass(frozen=True)
class SavedSource:
    document_id: UUID
    title: str


@dataclass(frozen=True)
class SavedTurn:
    # The answer's.
    id: UUID
    question: str
    answer: str
    answered: bool
    hidden: bool
    sources: list[SavedSource]
    # The owner's own, if they gave one.
    rating: int | None


@dataclass(frozen=True)
class Summary:
    id: UUID
    title: str
    created_at: datetime


@dataclass(frozen=True)
class Conversation:
    id: UUID
    turns: list[SavedTurn]


class ConversationService:
    def __init__(self, engine: Engine, questions: QuestionService, model: AnswerModel) -> None:
        self._engine = engine
        self._questions = questions
        self._model = model

    def ask(
        self, principal: Principal, question: str, conversation_id: UUID | None
    ) -> tuple[Answer, UUID, UUID]:
        """The answer, and the ids of its conversation and of the saved answer."""
        question = clean(question)
        if len(question) > MAX_QUESTION:
            raise InvalidQuestion(f"Questions are limited to {MAX_QUESTION} characters")
        earlier: list[Turn] = []
        if conversation_id:
            with self._transaction(principal) as connection:
                self._check_owner(connection, principal, conversation_id)
                rows = repository.list_turns(connection, conversation_id, TURNS)
                earlier = [
                    Turn(t.question, None if t.hidden else t.answer)
                    for t in _saved(connection, principal, rows)
                ]
        # No transaction is open while OpenAI is called.
        standalone = self._standalone(question, earlier)
        answer = self._questions.ask(principal, standalone)
        sources = {s.document_id: s.title for s in answer.sources}
        with self._transaction(principal) as connection:
            if conversation_id:
                self._check_owner(connection, principal, conversation_id)
            else:
                user = repository.add_user(connection, principal.tenant_id, principal.subject)
                conversation_id = repository.add_conversation(connection, principal.tenant_id, user)
            answer_id = repository.add_turn(
                connection,
                principal.tenant_id,
                conversation_id,
                question,
                answer.answer,
                answer.answered,
                [{"document_id": str(d), "title": title} for d, title in sources.items()],
                searched_as=standalone if standalone != question else None,
            )
        return answer, conversation_id, answer_id

    def summaries(self, principal: Principal) -> list[Summary]:
        with self._transaction(principal) as connection:
            rows = repository.list_owned(connection, principal.subject, LISTED)
        return [Summary(r["id"], r["title"] or "", r["created_at"]) for r in rows]

    def open(self, principal: Principal, conversation_id: UUID) -> Conversation:
        with self._transaction(principal) as connection:
            self._check_owner(connection, principal, conversation_id)
            rows = repository.list_turns(connection, conversation_id)
            return Conversation(conversation_id, _saved(connection, principal, rows))

    def _standalone(self, question: str, earlier: list[Turn]) -> str:
        if not earlier:
            return question
        rewritten = clean(self._model.rewrite(question, earlier))
        # What the asker typed was acceptable, so a useless rewrite is not their error.
        return rewritten if 0 < len(rewritten) <= MAX_QUESTION else question

    def _check_owner(
        self, connection: Connection, principal: Principal, conversation_id: UUID
    ) -> None:
        if not repository.get_owned_conversation(connection, conversation_id, principal.subject):
            raise ConversationNotFound

    @contextmanager
    def _transaction(self, principal: Principal) -> Iterator[Connection]:
        try:
            with tenant_transaction(self._engine, principal.tenant_id) as connection:
                yield connection
        except SQLAlchemyError as error:
            # A database message can quote a question or an answer.
            logger.warning("A conversation query failed (%s)", type(error).__name__)
            raise ConversationFailed("The conversation could not be used") from None


def _saved(connection: Connection, principal: Principal, rows: list[RowMapping]) -> list[SavedTurn]:
    cited = [[SavedSource(UUID(s["document_id"]), s["title"]) for s in r["sources"]] for r in rows]
    visible = documents.visible_ids(
        connection, [s.document_id for sources in cited for s in sources], principal.departments
    )
    turns = []
    for row, sources in zip(rows, cited, strict=True):
        hidden = any(source.document_id not in visible for source in sources)
        turns.append(
            SavedTurn(
                row["id"],
                row["question"],
                HIDDEN if hidden else row["answer"],
                row["answered"],
                hidden,
                [] if hidden else sources,
                row["rating"],
            )
        )
    return turns
