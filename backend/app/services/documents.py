"""Who may see and manage which documents. The tenant always comes from the principal."""

import logging
import re
from pathlib import PurePosixPath
from typing import IO
from uuid import UUID, uuid4

from pydantic import BaseModel
from sqlalchemy import Connection, Engine

from app.repositories import audit
from app.repositories import documents as repository
from app.repositories.queue import JobQueue
from app.repositories.storage import FileStorage
from app.repositories.tenant import tenant_transaction
from app.services.auth import Principal
from app.services.chunking import OVERLAP_WORDS
from app.services.file_types import content_type_of

logger = logging.getLogger(__name__)


class Document(BaseModel):
    id: UUID
    title: str


class ManagedDocument(Document):
    departments: list[str]
    # Of the latest version.
    status: str | None = None
    error: str | None = None
    # A version is being used in answers; a newer one may still be processing or have failed.
    in_use: bool = False


class EmptyFile(Exception):
    pass


class TenantNotSetUp(Exception):
    pass


class DocumentNotFound(Exception):
    pass


class UnknownDepartment(Exception):
    pass


# A heading, a page and some text.
Part = tuple[str | None, int | None, str]


class TextSection(BaseModel):
    heading: str | None
    page: int | None
    text: str


class DocumentText(BaseModel):
    id: UUID
    title: str
    sections: list[TextSection]


def joined(pieces: list[Part]) -> list[Part]:
    """Puts the chunks of a long section back together, without the words they share."""
    sections: list[Part] = []
    previous = ""
    for heading, page, content in pieces:
        words = [match.start() for match in re.finditer(r"\S{1,20}", previous)]
        tail = previous[words[-OVERLAP_WORDS] :] if len(words) > OVERLAP_WORDS else ""
        if tail and sections[-1][0] == heading and content.startswith(tail):
            sections[-1] = (heading, sections[-1][1], sections[-1][2] + content[len(tail) :])
        else:
            sections.append((heading, page, content))
        previous = content
    return sections


def _record(connection: Connection, admin: Principal, action: str, document_id: UUID) -> None:
    audit.record(connection, admin.tenant_id, admin.subject, action, document_id)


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

    def text_for(self, principal: Principal, document_id: UUID) -> DocumentText:
        with tenant_transaction(self._engine, principal.tenant_id) as connection:
            rows = repository.current_text(connection, document_id, principal.departments)
        if not rows:
            raise DocumentNotFound
        parts = joined([(r["heading"], r["page"], r["content"]) for r in rows])
        return DocumentText(
            id=document_id,
            title=rows[0]["title"],
            sections=[TextSection(heading=h, page=p, text=t) for h, p, t in parts],
        )

    def list_all(self, admin: Principal) -> list[ManagedDocument]:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            rows = repository.list_all(connection)
        return [ManagedDocument.model_validate(dict(row)) for row in rows]

    def departments(self, admin: Principal) -> list[str]:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            return repository.department_codes(connection)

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
            _record(connection, admin, "document.departments", document_id)

    def upload(
        self,
        admin: Principal,
        storage: FileStorage,
        queue: JobQueue,
        *,
        file_name: str,
        content: IO[bytes],
        size: int,
        title: str | None,
        codes: list[str],
    ) -> ManagedDocument:
        if size == 0:
            raise EmptyFile
        content_type = content_type_of(file_name, content)
        document_id, version_id = uuid4(), uuid4()
        key = f"{admin.tenant_id}/{document_id}/{version_id}"
        title = title or PurePosixPath(file_name).stem
        wanted = set(codes)
        try:
            # The rows and the file succeed or fail together.
            with tenant_transaction(self._engine, admin.tenant_id) as connection:
                if not repository.tenant_exists(connection, admin.tenant_id):
                    raise TenantNotSetUp
                departments = repository.department_ids(connection, wanted)
                if len(departments) != len(wanted):
                    raise UnknownDepartment
                repository.add_document(connection, admin.tenant_id, document_id, title)
                repository.replace_departments(
                    connection, admin.tenant_id, document_id, departments
                )
                storage.save(key, content)
                repository.add_queued_version(
                    connection,
                    tenant_id=admin.tenant_id,
                    document_id=document_id,
                    version_id=version_id,
                    storage_key=key,
                    original_name=file_name,
                    content_type=content_type,
                    size_bytes=size,
                )
                _record(connection, admin, "document.upload", document_id)
        except Exception:
            storage.delete(key)
            raise
        # After the commit, and outside the clean-up above: the upload has succeeded.
        self._enqueue(queue, admin.tenant_id, version_id)
        return ManagedDocument(
            id=document_id, title=title, departments=sorted(wanted), status="queued"
        )

    def upload_version(
        self,
        admin: Principal,
        storage: FileStorage,
        queue: JobQueue,
        document_id: UUID,
        *,
        file_name: str,
        content: IO[bytes],
        size: int,
    ) -> ManagedDocument:
        """The version in use stays until this one is ready."""
        if size == 0:
            raise EmptyFile
        content_type = content_type_of(file_name, content)
        version_id = uuid4()
        key = f"{admin.tenant_id}/{document_id}/{version_id}"
        try:
            with tenant_transaction(self._engine, admin.tenant_id) as connection:
                if not repository.lock_existing(connection, document_id):
                    raise DocumentNotFound
                storage.save(key, content)
                repository.add_queued_version(
                    connection,
                    tenant_id=admin.tenant_id,
                    document_id=document_id,
                    version_id=version_id,
                    storage_key=key,
                    original_name=file_name,
                    content_type=content_type,
                    size_bytes=size,
                )
                row = repository.managed(connection, document_id)
                _record(connection, admin, "document.replace", document_id)
        except Exception:
            storage.delete(key)
            raise
        self._enqueue(queue, admin.tenant_id, version_id)
        return ManagedDocument.model_validate(dict(row))

    def delete(self, admin: Principal, document_id: UUID) -> None:
        with tenant_transaction(self._engine, admin.tenant_id) as connection:
            if not repository.mark_deleted(connection, document_id):
                raise DocumentNotFound
            _record(connection, admin, "document.delete", document_id)

    def _enqueue(self, queue: JobQueue, tenant_id: UUID, version_id: UUID) -> None:
        try:
            queue.enqueue(tenant_id, version_id)
        except Exception as error:  # the worker finds it later
            logger.warning("Version %s not queued (%s)", version_id, type(error).__name__)
