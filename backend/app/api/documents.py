from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import FormData

from app.api.auth import CurrentPrincipal, require_admin
from app.api.quotas import within_upload_quota
from app.api.upload_form import (
    OPENAPI_BODY,
    VERSION_OPENAPI_BODY,
    DepartmentCode,
    parse_file_only,
    parse_form,
    read_form,
    safe_name,
)
from app.repositories.database import get_engine
from app.repositories.queue import DramatiqQueue, JobQueue
from app.repositories.storage import FileStorage, LocalStorage
from app.services.documents import (
    Document,
    DocumentNotFound,
    DocumentService,
    DocumentText,
    EmptyFile,
    ManagedDocument,
    TenantNotSetUp,
    UnknownDepartment,
)
from app.services.file_types import UnsupportedType
from app.settings import QueueSettings, StorageSettings

router = APIRouter(prefix="/documents")
# The check is on the router, so a route added here cannot forget it.
admin_router = APIRouter(prefix="/admin/documents", dependencies=[Depends(require_admin)])


departments_router = APIRouter(prefix="/admin/departments", dependencies=[Depends(require_admin)])


def get_document_service(engine: Annotated[Engine, Depends(get_engine)]) -> DocumentService:
    return DocumentService(engine)


def get_storage() -> FileStorage:
    return LocalStorage(StorageSettings().path)


def get_queue() -> JobQueue:
    return DramatiqQueue(QueueSettings().url)


Service = Annotated[DocumentService, Depends(get_document_service)]
Storage = Annotated[FileStorage, Depends(get_storage)]
Queue = Annotated[JobQueue, Depends(get_queue)]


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


@router.get("/{document_id}/text")
def get_document_text(
    document_id: UUID, principal: CurrentPrincipal, service: Service
) -> DocumentText:
    try:
        return service.text_for(principal, document_id)
    except DocumentNotFound:
        raise not_found() from None


@admin_router.get("")
def list_all_documents(principal: CurrentPrincipal, service: Service) -> list[ManagedDocument]:
    return service.list_all(principal)


@departments_router.get("")
def list_departments(principal: CurrentPrincipal, service: Service) -> list[str]:
    return service.departments(principal)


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


@asynccontextmanager
async def _upload_errors(request: Request) -> AsyncIterator[FormData]:
    """The upload form, with the service's errors turned into answers."""
    form = await read_form(request)
    try:
        yield form
    except DocumentNotFound:
        raise not_found() from None
    except UnsupportedType:
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only PDF, Word (.docx) and text files"
        ) from None
    except EmptyFile:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty") from None
    except UnknownDepartment:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown department") from None
    except TenantNotSetUp:
        raise HTTPException(status.HTTP_409_CONFLICT, "Tenant is not set up") from None
    finally:
        await form.close()


@admin_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=OPENAPI_BODY,
    dependencies=[Depends(within_upload_quota)],
)
async def upload_document(
    request: Request,
    principal: CurrentPrincipal,
    service: Service,
    storage: Storage,
    queue: Queue,
) -> ManagedDocument:
    async with _upload_errors(request) as form:
        file, fields = parse_form(form)
        return await run_in_threadpool(
            service.upload,
            principal,
            storage,
            queue,
            file_name=safe_name(file.filename or ""),
            content=file.file,
            size=file.size or 0,
            title=fields.title,
            codes=fields.departments,
        )


@admin_router.post(
    "/{document_id}/versions",
    status_code=status.HTTP_201_CREATED,
    openapi_extra=VERSION_OPENAPI_BODY,
    dependencies=[Depends(within_upload_quota)],
)
async def upload_new_version(
    document_id: UUID,
    request: Request,
    principal: CurrentPrincipal,
    service: Service,
    storage: Storage,
    queue: Queue,
) -> ManagedDocument:
    async with _upload_errors(request) as form:
        file = parse_file_only(form)
        return await run_in_threadpool(
            service.upload_version,
            principal,
            storage,
            queue,
            document_id,
            file_name=safe_name(file.filename or ""),
            content=file.file,
            size=file.size or 0,
        )


@admin_router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(document_id: UUID, principal: CurrentPrincipal, service: Service) -> None:
    try:
        service.delete(principal, document_id)
    except DocumentNotFound:
        raise not_found() from None
