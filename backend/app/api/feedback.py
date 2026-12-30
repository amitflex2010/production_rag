import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.api.auth import CurrentPrincipal, require_admin
from app.repositories.database import get_engine
from app.services.feedback import AnswerNotFound, FeedbackService, RatedAnswer

router = APIRouter(prefix="/answers")
# The check is on the router, so a route added here cannot forget it.
admin_router = APIRouter(prefix="/admin/ratings", dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


def get_feedback_service(engine: Annotated[Engine, Depends(get_engine)]) -> FeedbackService:
    return FeedbackService(engine)


Service = Annotated[FeedbackService, Depends(get_feedback_service)]


class Rating(BaseModel):
    rating: Literal[-1, 1]
    comment: str | None = Field(default=None, max_length=500)


@contextmanager
def _stored() -> Iterator[None]:
    try:
        yield
    except SQLAlchemyError as error:
        # A database message can quote a comment, so only the kind of failure is logged.
        logger.warning("A rating query failed (%s)", type(error).__name__)
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Ratings are temporarily unavailable"
        ) from None


@router.put("/{answer_id}/feedback", status_code=status.HTTP_204_NO_CONTENT)
def rate_answer(
    answer_id: UUID, body: Rating, principal: CurrentPrincipal, service: Service
) -> None:
    try:
        with _stored():
            service.rate(principal, answer_id, body.rating, body.comment)
    except AnswerNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found") from None


@admin_router.get("")
def list_ratings(
    principal: CurrentPrincipal,
    service: Service,
    response: Response,
    include_good: bool = False,
) -> list[RatedAnswer]:
    response.headers["Cache-Control"] = "no-store"
    with _stored():
        return service.ratings(principal, include_good)
