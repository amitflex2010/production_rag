"""Finds the passages that may answer a question, by meaning and by keywords.

The tenant and departments come from the principal. The question is never logged or repeated
in an error.
"""

import logging
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, RowMapping
from sqlalchemy.exc import SQLAlchemyError

from app.repositories import search as repository
from app.repositories.embedder import Embedder
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal

MAX_QUESTION = 1000
TOP = 20
# Taken from each search before they are merged.
CANDIDATES = 50
# The usual constant of reciprocal rank fusion.
K = 60
_CONTROLS = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Passage:
    chunk_id: UUID
    document_id: UUID
    title: str
    position: int
    heading: str | None
    page: int | None
    content: str


class InvalidQuestion(Exception):
    pass


class SearchFailed(Exception):
    pass


def _passage(row: RowMapping) -> Passage:
    return Passage(
        row["chunk_id"],
        row["document_id"],
        row["title"],
        row["position"],
        row["heading"],
        row["page"],
        row["content"],
    )


def clean(question: str) -> str:
    """The question on one line, without control characters."""
    return _CONTROLS.sub("", re.sub(r"\s+", " ", question)).strip()


def fuse(*rankings: list[Passage]) -> list[Passage]:
    """Reciprocal rank fusion: a passage gains from each ranking it appears in."""
    scores: dict[UUID, float] = {}
    found: dict[UUID, Passage] = {}
    for ranking in rankings:
        for rank, passage in enumerate(ranking, 1):
            scores[passage.chunk_id] = scores.get(passage.chunk_id, 0) + 1 / (K + rank)
            found[passage.chunk_id] = passage
    return sorted(
        found.values(), key=lambda p: (-scores[p.chunk_id], p.title, p.position, p.chunk_id)
    )


class SearchService:
    def __init__(self, engine: Engine, embedder: Embedder) -> None:
        self._engine = engine
        self._embedder = embedder

    def search(self, principal: Principal, question: str) -> list[Passage]:
        return fuse(*self.halves(principal, question))[:TOP]

    def halves(self, principal: Principal, question: str) -> tuple[list[Passage], list[Passage]]:
        """The ranking by meaning and the ranking by keywords."""
        question = clean(question)
        if len(question) > MAX_QUESTION:
            raise InvalidQuestion(f"Questions are limited to {MAX_QUESTION} characters")
        if not question or not principal.departments:
            return [], []
        # Before the transaction, so that no connection waits for OpenAI.
        vector = self._embedder.embed([question])[0]
        codes, model = principal.departments, self._embedder.model
        try:
            with tenant_transaction(self._engine, principal.tenant_id) as connection:
                by_meaning = repository.nearest(connection, codes, vector, model, CANDIDATES)
                by_words = repository.matching(connection, codes, question, model, CANDIDATES)
        except SQLAlchemyError as error:
            # A database message can quote the question.
            logger.warning("Search failed (%s)", type(error).__name__)
            raise SearchFailed("Search failed") from None
        return [_passage(r) for r in by_meaning], [_passage(r) for r in by_words]
