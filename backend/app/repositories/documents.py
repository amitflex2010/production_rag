"""Document queries. Run inside tenant_transaction, which limits every statement to one tenant.

Departments are not covered by row-level security, so every user-facing query must use
visible_to. Search (story 3.1) reuses it to filter before ranking.
"""

from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Connection,
    RowMapping,
    and_,
    column,
    exists,
    select,
    table,
    text,
)

documents = table(
    "documents",
    column("tenant_id"),
    column("id"),
    column("title"),
    column("deleted_at"),
    column("current_version_id"),
)
document_departments = table(
    "document_departments", column("tenant_id"), column("document_id"), column("department_id")
)
departments = table("departments", column("tenant_id"), column("id"), column("code"))
chunks = table(
    "chunks",
    column("tenant_id"),
    column("version_id"),
    column("position"),
    column("heading"),
    column("page"),
    column("content"),
)


def visible_to(codes: list[str]) -> ColumnElement[bool]:
    """A condition on documents. No departments, or none in common, means not visible."""
    shares_a_department = exists().where(
        document_departments.c.tenant_id == documents.c.tenant_id,
        document_departments.c.document_id == documents.c.id,
        departments.c.tenant_id == document_departments.c.tenant_id,
        departments.c.id == document_departments.c.department_id,
        departments.c.code.in_(codes),
    )
    return and_(documents.c.deleted_at.is_(None), shares_a_department)


def list_visible(connection: Connection, codes: list[str]) -> list[RowMapping]:
    query = (
        select(documents.c.id, documents.c.title)
        .where(visible_to(codes))
        .order_by(documents.c.title, documents.c.id)
    )
    return list(connection.execute(query).mappings())


def visible_ids(connection: Connection, ids: list[UUID], codes: list[str]) -> set[UUID]:
    """Which of these documents may be seen."""
    query = select(documents.c.id).where(documents.c.id.in_(ids), visible_to(codes))
    return set(connection.execute(query).scalars())


def ready_titles(connection: Connection) -> set[str]:
    """Every searchable document of the tenant. For development tools, not for users: no
    department is checked."""
    query = select(documents.c.title).where(
        documents.c.deleted_at.is_(None), documents.c.current_version_id.is_not(None)
    )
    return set(connection.execute(query).scalars())


def get_visible(connection: Connection, document_id: UUID, codes: list[str]) -> RowMapping | None:
    query = select(documents.c.id, documents.c.title).where(
        documents.c.id == document_id, visible_to(codes)
    )
    return connection.execute(query).mappings().one_or_none()


def current_text(connection: Connection, document_id: UUID, codes: list[str]) -> list[RowMapping]:
    """The chunks of the version in use, in order. Empty if the caller may not see it."""
    query = (
        select(documents.c.title, chunks.c.heading, chunks.c.page, chunks.c.content)
        .where(
            documents.c.id == document_id,
            chunks.c.tenant_id == documents.c.tenant_id,
            chunks.c.version_id == documents.c.current_version_id,
            visible_to(codes),
        )
        .order_by(chunks.c.position)
    )
    return list(connection.execute(query).mappings())


def list_all(connection: Connection) -> list[RowMapping]:
    """For administrators: every document of the tenant, with its department codes."""
    query = text(
        "SELECT d.id, d.title, "
        "d.current_version_id IS NOT NULL AS in_use, "
        "coalesce(array_agg(p.code ORDER BY p.code) FILTER (WHERE p.code IS NOT NULL), "
        "'{}') AS departments, "
        "(SELECT v.status FROM document_versions v WHERE v.tenant_id = d.tenant_id "
        "AND v.document_id = d.id ORDER BY v.created_at DESC LIMIT 1) AS status, "
        "(SELECT v.error FROM document_versions v WHERE v.tenant_id = d.tenant_id "
        "AND v.document_id = d.id ORDER BY v.created_at DESC LIMIT 1) AS error "
        "FROM documents d "
        "LEFT JOIN document_departments dd "
        "ON dd.tenant_id = d.tenant_id AND dd.document_id = d.id "
        "LEFT JOIN departments p ON p.tenant_id = dd.tenant_id AND p.id = dd.department_id "
        "WHERE d.deleted_at IS NULL GROUP BY d.tenant_id, d.id ORDER BY d.title, d.id"
    )
    return list(connection.execute(query).mappings())


def lock_existing(connection: Connection, document_id: UUID) -> bool:
    query = text("SELECT 1 FROM documents WHERE id = :id AND deleted_at IS NULL FOR UPDATE")
    return connection.execute(query, {"id": document_id}).first() is not None


def mark_deleted(connection: Connection, document_id: UUID) -> bool:
    """Gone for every reader at once. The worker removes the files and text afterwards."""
    result = connection.execute(
        text(
            "UPDATE documents SET deleted_at = now(), current_version_id = NULL "
            "WHERE id = :id AND deleted_at IS NULL"
        ),
        {"id": document_id},
    )
    if result.rowcount != 1:
        return False
    # Only the id and title remain.
    connection.execute(
        text("DELETE FROM document_departments WHERE document_id = :id"), {"id": document_id}
    )
    return True


def managed(connection: Connection, document_id: UUID) -> RowMapping:
    return next(row for row in list_all(connection) if row["id"] == document_id)


def department_codes(connection: Connection) -> list[str]:
    query = text("SELECT code FROM departments ORDER BY code")
    return list(connection.execute(query).scalars())


def department_ids(connection: Connection, codes: set[str]) -> list[UUID]:
    query = text("SELECT id FROM departments WHERE code = ANY(:codes)")
    return list(connection.execute(query, {"codes": list(codes)}).scalars())


def replace_departments(
    connection: Connection, tenant_id: UUID, document_id: UUID, departments: list[UUID]
) -> None:
    connection.execute(
        text("DELETE FROM document_departments WHERE document_id = :id"), {"id": document_id}
    )
    for department in departments:
        connection.execute(
            text(
                "INSERT INTO document_departments (tenant_id, document_id, department_id) "
                "VALUES (:tenant, :document, :department)"
            ),
            {"tenant": tenant_id, "document": document_id, "department": department},
        )


def tenant_exists(connection: Connection, tenant_id: UUID) -> bool:
    query = text("SELECT 1 FROM tenants WHERE id = :id")
    return connection.execute(query, {"id": tenant_id}).first() is not None


def add_document(connection: Connection, tenant_id: UUID, document_id: UUID, title: str) -> None:
    connection.execute(
        text("INSERT INTO documents (tenant_id, id, title) VALUES (:tenant, :id, :title)"),
        {"tenant": tenant_id, "id": document_id, "title": title},
    )


def add_queued_version(
    connection: Connection,
    *,
    tenant_id: UUID,
    document_id: UUID,
    version_id: UUID,
    storage_key: str,
    original_name: str,
    content_type: str,
    size_bytes: int,
) -> None:
    connection.execute(
        text(
            "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, status, "
            "original_name, content_type, size_bytes, created_at) VALUES (:tenant_id, :version_id, "
            ":document_id, :storage_key, 'queued', :original_name, :content_type, :size_bytes, "
            "clock_timestamp())"
        ),
        {
            "tenant_id": tenant_id,
            "version_id": version_id,
            "document_id": document_id,
            "storage_key": storage_key,
            "original_name": original_name,
            "content_type": content_type,
            "size_bytes": size_bytes,
        },
    )
