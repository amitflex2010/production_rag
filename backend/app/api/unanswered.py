from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal, require_admin
from app.repositories.database import get_engine
from app.services.unanswered import QuestionNotFound, UnansweredQuestion, UnansweredService

# The check is on the router, so a route added here cannot forget it.
admin_router = APIRouter(prefix="/admin/questions", dependencies=[Depends(require_admin)])


def get_unanswered_service(engine: Annotated[Engine, Depends(get_engine)]) -> UnansweredService:
    return UnansweredService(engine)


Service = Annotated[UnansweredService, Depends(get_unanswered_service)]


@admin_router.get("")
def list_unanswered(
    principal: CurrentPrincipal, service: Service, response: Response
) -> list[UnansweredQuestion]:
    response.headers["Cache-Control"] = "no-store"
    return service.open_questions(principal)


@admin_router.post("/{question_id}/resolve", status_code=status.HTTP_204_NO_CONTENT)
def resolve_question(question_id: UUID, principal: CurrentPrincipal, service: Service) -> None:
    try:
        service.resolve(principal, question_id)
    except QuestionNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found") from None
