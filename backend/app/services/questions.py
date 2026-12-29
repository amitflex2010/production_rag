"""Answers a question from the passages its asker may see, or says it does not know.

An answer is shown only if it cites passages that were sent. That proves a cited passage was
retrieved, not that it supports the answer.
"""

from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.repositories.answerer import AnswerModel, Source
from app.services.auth import Principal
from app.services.search import Passage, clean

# How many of the best passages the model is given (ADR 0006).
PASSAGES = 12
REFUSAL = "I don't know"


@dataclass(frozen=True)
class Cited:
    document_id: UUID
    title: str
    heading: str | None
    page: int | None


@dataclass(frozen=True)
class Answer:
    answered: bool
    answer: str
    sources: list[Cited]


class Search(Protocol):
    def search(self, principal: Principal, question: str) -> list[Passage]: ...


class QuestionService:
    def __init__(self, search: Search, model: AnswerModel) -> None:
        self._search = search
        self._model = model

    def ask(self, principal: Principal, question: str) -> Answer:
        question = clean(question)
        passages = self._search.search(principal, question)[:PASSAGES]
        if not passages:
            return Answer(False, REFUSAL, [])
        reply = self._model.answer(
            question, [Source(p.title, p.heading, p.content) for p in passages]
        )
        numbers = sorted(set(reply.citations))
        if (
            not reply.answered
            or not reply.answer.strip()
            or not numbers
            or not all(1 <= n <= len(passages) for n in numbers)
        ):
            return Answer(False, REFUSAL, [])
        # Two passages of one section are one source.
        cited = dict.fromkeys(
            Cited(p.document_id, p.title, p.heading, p.page)
            for p in (passages[n - 1] for n in numbers)
        )
        return Answer(True, reply.answer.strip(), list(cited))
