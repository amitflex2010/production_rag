from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal
from app.repositories.database import get_engine
from app.repositories.queue import DramatiqQueue, TicketQueue
from app.services.escalation import EscalationService, NotAvailable, Preview
from app.services.feedback import AnswerNotFound
from app.settings import QueueSettings

router = APIRouter(prefix="/answers")


def get_ticket_queue() -> TicketQueue:
    return DramatiqQueue(QueueSettings().url)


def get_escalation_service(
    engine: Annotated[Engine, Depends(get_engine)],
    queue: Annotated[TicketQueue, Depends(get_ticket_queue)],
) -> EscalationService:
    return EscalationService(engine, queue)


Service = Annotated[EscalationService, Depends(get_escalation_service)]


@contextmanager
def _reported() -> Iterator[None]:
    try:
        yield
    except AnswerNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found") from None
    except NotAvailable:
        raise HTTPException(status.HTTP_409_CONFLICT, "Escalation is not set up") from None


@router.get("/{answer_id}/escalation")
def preview_escalation(
    answer_id: UUID, principal: CurrentPrincipal, service: Service, response: Response
) -> Preview:
    """What would be sent, and to whom. Nothing is sent."""
    response.headers["Cache-Control"] = "no-store"
    with _reported():
        return service.preview(principal, answer_id)


@router.post("/{answer_id}/escalation", status_code=status.HTTP_204_NO_CONTENT)
def raise_ticket(answer_id: UUID, principal: CurrentPrincipal, service: Service) -> None:
    with _reported():
        service.raise_ticket(principal, answer_id)
