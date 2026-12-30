"""Creates tenants and their departments. For the role that bypasses row-level security only."""

from uuid import UUID, uuid4

from sqlalchemy import Connection, text


def ensure_tenant(
    connection: Connection,
    tenant_id: UUID,
    name: str,
    departments: list[str],
    support_email: str | None = None,
) -> None:
    """Adds whatever is missing and changes nothing that exists."""
    connection.execute(
        text("INSERT INTO tenants (id, name) VALUES (:id, :name) ON CONFLICT (id) DO NOTHING"),
        {"id": tenant_id, "name": name},
    )
    connection.execute(
        text("UPDATE tenants SET support_email = :email WHERE id = :id AND support_email IS NULL"),
        {"id": tenant_id, "email": support_email},
    )
    for code in departments:
        connection.execute(
            text(
                "INSERT INTO departments (tenant_id, id, code) VALUES (:tenant, :id, :code) "
                "ON CONFLICT (tenant_id, code) DO NOTHING"
            ),
            {"tenant": tenant_id, "id": uuid4(), "code": code},
        )
