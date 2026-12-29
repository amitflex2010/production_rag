"""The audit log. The application role can add to it and read it, never change it."""

from uuid import UUID

from sqlalchemy import Connection, text


def record(connection: Connection, tenant_id: UUID, actor: str, action: str, target: UUID) -> None:
    """In the transaction of the change itself, so neither exists without the other. actor is
    the subject of the verified token."""
    query = text(
        "INSERT INTO audit_log (tenant_id, actor, action, target) "
        "VALUES (:tenant, :actor, :action, :target)"
    )
    parameters = {"tenant": tenant_id, "actor": actor, "action": action, "target": str(target)}
    connection.execute(query, parameters)
