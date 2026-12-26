from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import Engine

from app.api.auth import CurrentPrincipal, require_admin
from app.repositories.database import get_engine
from app.services.documents import (
    Document,
    DocumentNotFound,
    DocumentService,
    ManagedDocument,
    UnknownDepartment,
)

router = APIRouter(prefix="/documents")
# The check is on the router, so a route added here cannot forget it.
admin_router = APIRouter(prefix="/admin/documents", dependencies=[Depends(require_admin)])


def get_document_service(engine: Annotated[Engine, Depends(get_engine)]) -> DocumentService:
    return DocumentService(engine)


Service = Annotated[DocumentService, Depends(get_document_service)]
DepartmentCode = Annotated[str, StringConstraints(min_length=1, max_length=64)]


class DepartmentAssignment(BaseModel):
    departments: list[DepartmentCode] = Field(max_length=50)


def not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, "Document not found")


@router.get("")
def list_documents(principal: CurrentPrincipal, service: Service) -> list[Document]:
    return service.list_for(principal)


@router.get("/{document_id}")
def get_document(document_id: UUID, principal: CurrentPrincipal, service: Service) -> Document:
    try:
        return service.get_for(principal, document_id)
    except DocumentNotFound:
        raise not_found() from None


@admin_router.get("")
def list_all_documents(principal: CurrentPrincipal, service: Service) -> list[ManagedDocument]:
    return service.list_all(principal)


@admin_router.put("/{document_id}/departments", status_code=status.HTTP_204_NO_CONTENT)
def set_document_departments(
    document_id: UUID,
    assignment: DepartmentAssignment,
    principal: CurrentPrincipal,
    service: Service,
) -> None:
    try:
        service.set_departments(principal, document_id, assignment.departments)
    except DocumentNotFound:
        raise not_found() from None
    except UnknownDepartment:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown department") from None
