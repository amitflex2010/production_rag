"""Who may see and manage which documents. The tenant always comes from the principal."""

from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import Engine

from app.repositories import documents as repository
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal


class Document(BaseModel):
    id: UUID
    title: str


class ManagedDocument(Document):
    departments: list[str]


class DocumentNotFound(Exception):
    pass


class UnknownDepartment(Exception):
    pass


class DocumentService:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def list_for(self, principal: Principal) -> list[Document]:
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            rows = repository.list_visible(connection, principal.departments)
        return [Document.model_validate(dict(row)) for row in rows]

    def get_for(self, principal: Principal, document_id: UUID) -> Document:
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            row = repository.get_visible(connection, document_id, principal.departments)
        if row is None:
            raise DocumentNotFound
        return Document.model_validate(dict(row))

    def list_all(self, admin: Principal) -> list[ManagedDocument]:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            rows = repository.list_all(connection)
        return [ManagedDocument.model_validate(dict(row)) for row in rows]

    def set_departments(self, admin: Principal, document_id: UUID, codes: list[str]) -> None:
        wanted = set(codes)
        # An error inside the transaction rolls all of it back.
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            if not repository.lock_existing(connection, document_id):
                raise DocumentNotFound
            departments = repository.department_ids(connection, wanted)
            if len(departments) != len(wanted):
                raise UnknownDepartment
            repository.replace_departments(connection, admin.tenant_id, document_id, departments)
