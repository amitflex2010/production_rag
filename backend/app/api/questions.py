import asyncio
import json
import logging
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, StringConstraints
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal
from app.api.quotas import within_question_quota
from app.repositories.answerer import AnswerModel, AnswerUnavailable, OpenAIAnswerer
from app.repositories.database import get_engine
from app.repositories.embedder import (
    Embedder,
    EmbeddingRejected,
    EmbeddingUnavailable,
    OpenAIEmbedder,
)
from app.repositories.limiter import LimiterUnavailable, RateLimiter, RedisLimiter
from app.services.auth import Principal
from app.services.conversations import (
    Conversation,
    ConversationFailed,
    ConversationNotFound,
    ConversationService,
    Summary,
)
from app.services.questions import Answer, QuestionService
from app.services.search import InvalidQuestion, SearchFailed, SearchService
from app.services.usage import metered
from app.settings import (
    AnswerSettings,
    EmbeddingSettings,
    QuestionSettings,
    QueueSettings,
)

router = APIRouter()
logger = logging.getLogger(__name__)
# Between the words of a streamed answer, so that they can be seen to arrive.
PIECE_SECONDS = 0.02
UNAVAILABLE = "Answers are temporarily unavailable"


@lru_cache
def get_question_embedder() -> Embedder:
    settings = EmbeddingSettings()
    return OpenAIEmbedder(
        settings.api_key,
        model=settings.model,
        base_url=str(settings.base_url),
        timeout_seconds=settings.timeout_seconds,
        retries=settings.retries,
    )


@lru_cache
def get_answer_model() -> AnswerModel:
    settings = AnswerSettings()
    return OpenAIAnswerer(
        settings.api_key,
        model=settings.model,
        base_url=str(settings.base_url),
        reasoning_effort=settings.reasoning_effort,
        max_output_tokens=settings.max_output_tokens,
        timeout_seconds=settings.timeout_seconds,
        retries=settings.retries,
    )


@lru_cache
def get_limiter() -> RateLimiter:
    settings = QuestionSettings()
    limits = [(settings.per_minute, 60), (settings.per_day, 24 * 60 * 60)]
    return RedisLimiter(QueueSettings().url, limits)


def within_limit(
    principal: CurrentPrincipal, limiter: Annotated[RateLimiter, Depends(get_limiter)]
) -> None:
    """Counted before anything that costs money, whether or not the question then succeeds."""
    try:
        wait = limiter.seconds_to_wait(principal.tenant_id, principal.subject)
    except LimiterUnavailable as error:
        # Without a count there is no limit on cost, so nothing is asked.
        logger.warning("Questions could not be counted: %s", error)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None
    if wait:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many questions",
            {"Retry-After": str(wait)},
        )


# In this order: a question the tenant may not ask does not use up the person's own limit.
ALLOWED = [Depends(within_question_quota), Depends(within_limit)]


def get_question_service(
    engine: Annotated[Engine, Depends(get_engine)],
    embedder: Annotated[Embedder, Depends(get_question_embedder)],
    model: Annotated[AnswerModel, Depends(get_answer_model)],
) -> QuestionService:
    return QuestionService(SearchService(engine, embedder), model)


def get_conversation_service(
    engine: Annotated[Engine, Depends(get_engine)],
    questions: Annotated[QuestionService, Depends(get_question_service)],
    model: Annotated[AnswerModel, Depends(get_answer_model)],
) -> ConversationService:
    return ConversationService(engine, questions, model)


Conversations = Annotated[ConversationService, Depends(get_conversation_service)]


class Question(BaseModel):
    # The length limit is the search service's, after spaces are collapsed.
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StreamedQuestion(Question):
    # None starts a new conversation.
    conversation_id: UUID | None = None


@contextmanager
def _reported() -> Iterator[None]:
    """Turns what the services raise into a status, without repeating the question."""
    try:
        yield
    except InvalidQuestion as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except ConversationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found") from None
    except (
        AnswerUnavailable,
        EmbeddingUnavailable,
        EmbeddingRejected,
        SearchFailed,
        ConversationFailed,
    ) as error:
        # The embedder's messages are written for files, so only the kind of failure is logged.
        reason = str(error) if isinstance(error, AnswerUnavailable) else type(error).__name__
        logger.warning("A question could not be answered: %s", reason)
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNAVAILABLE) from None


@router.post("/questions", dependencies=ALLOWED)
def ask_question(
    body: Question,
    principal: CurrentPrincipal,
    service: Annotated[QuestionService, Depends(get_question_service)],
    engine: Annotated[Engine, Depends(get_engine)],
) -> Answer:
    """One question on its own: nothing is saved."""
    with _reported(), _metered(engine, principal):
        return service.ask(principal, body.question)


@router.get("/conversations")
def list_conversations(
    principal: CurrentPrincipal, service: Conversations, response: Response
) -> list[Summary]:
    response.headers["Cache-Control"] = "no-store"
    with _reported():
        return service.summaries(principal)


@router.get("/conversations/{conversation_id}")
def read_conversation(
    conversation_id: UUID,
    principal: CurrentPrincipal,
    service: Conversations,
    response: Response,
) -> Conversation:
    response.headers["Cache-Control"] = "no-store"
    with _reported():
        return service.open(principal, conversation_id)


def _metered(engine: Engine, principal: Principal) -> AbstractContextManager[None]:
    """One question's cost and wait. A refused question is not one."""
    not_counted = (InvalidQuestion, ConversationNotFound)
    return metered(engine, principal.tenant_id, question=True, not_counted=not_counted)


async def _streamed(answer: Answer, conversation_id: UUID, answer_id: UUID) -> AsyncIterator[str]:
    """One JSON object per line: the conversation, the text in pieces, then what it rests on."""
    # First, so that a reply that breaks off can still be followed up in the same conversation.
    yield json.dumps({"type": "conversation", "id": str(conversation_id)}) + "\n"
    for piece in re.findall(r"\s*\S+\s*", answer.answer):
        yield json.dumps({"type": "text", "text": piece}) + "\n"
        await asyncio.sleep(PIECE_SECONDS)
    done = {
        "type": "done",
        "answered": answer.answered,
        "sources": [asdict(source) for source in answer.sources],
        # What a rating refers to.
        "message_id": answer_id,
    }
    yield json.dumps(done, default=str) + "\n"


@router.post("/questions/stream", dependencies=ALLOWED)
def stream_answer(
    body: StreamedQuestion,
    principal: CurrentPrincipal,
    service: Conversations,
    engine: Annotated[Engine, Depends(get_engine)],
) -> StreamingResponse:
    # The whole answer is checked and saved before the first byte, so a failure is still an
    # error status.
    with _reported(), _metered(engine, principal):
        answer, conversation_id, answer_id = service.ask(
            principal, body.question, body.conversation_id
        )
    # nginx would otherwise hold the pieces back.
    return StreamingResponse(
        _streamed(answer, conversation_id, answer_id),
        media_type="application/x-ndjson",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"},
    )
