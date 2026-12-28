import logging
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal
from app.repositories.answerer import AnswerModel, AnswerUnavailable, OpenAIAnswerer
from app.repositories.database import get_engine
from app.repositories.embedder import (
    Embedder,
    EmbeddingRejected,
    EmbeddingUnavailable,
    OpenAIEmbedder,
)
from app.services.questions import Answer, QuestionService
from app.services.search import InvalidQuestion, SearchFailed, SearchService
from app.settings import AnswerSettings, EmbeddingSettings

router = APIRouter()
logger = logging.getLogger(__name__)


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


def get_question_service(
    engine: Annotated[Engine, Depends(get_engine)],
    embedder: Annotated[Embedder, Depends(get_question_embedder)],
    model: Annotated[AnswerModel, Depends(get_answer_model)],
) -> QuestionService:
    return QuestionService(SearchService(engine, embedder), model)


class Question(BaseModel):
    # The length limit is the search service's, after spaces are collapsed.
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


@router.post("/questions")
def ask_question(
    body: Question,
    principal: CurrentPrincipal,
    service: Annotated[QuestionService, Depends(get_question_service)],
) -> Answer:
    try:
        return service.ask(principal, body.question)
    except InvalidQuestion as error:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(error)) from None
    except (AnswerUnavailable, EmbeddingUnavailable, EmbeddingRejected, SearchFailed) as error:
        # The embedder's messages are written for files, so only the kind of failure is logged.
        reason = str(error) if isinstance(error, AnswerUnavailable) else type(error).__name__
        logger.warning("A question could not be answered: %s", reason)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Answers are temporarily unavailable"
        ) from None
