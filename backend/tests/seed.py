"""Sample departments and documents for two tenants."""

from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Engine, text


@dataclass
class World:
    documents: dict[str, UUID]


# title: (departments, deleted)
FIRST_TENANT = {
    "hr": (["HR"], False),
    "it": (["IT"], False),
    "shared": (["HR", "IT"], False),
    "no department": ([], False),
    "deleted": (["HR"], True),
}
SECOND_TENANT = {"other tenant": (["HR"], False)}


def seed_documents(engine: Engine, first: UUID, second: UUID) -> World:
    documents: dict[str, UUID] = {}
    with engine.begin() as connection:
        for tenant, specs in ((first, FIRST_TENANT), (second, SECOND_TENANT)):
            connection.execute(
                text("INSERT INTO tenants (id, name) VALUES (:t, 'Sample')"), {"t": tenant}
            )
            departments = {code: uuid4() for code in ("HR", "IT")}
            for code, department in departments.items():
                connection.execute(
                    text("INSERT INTO departments (tenant_id, id, code) VALUES (:t, :id, :code)"),
                    {"t": tenant, "id": department, "code": code},
                )
            for title, (codes, deleted) in specs.items():
                documents[title] = uuid4()
                row = {"t": tenant, "id": documents[title], "title": title, "deleted": deleted}
                connection.execute(
                    text(
                        "INSERT INTO documents (tenant_id, id, title, deleted_at) "
                        "VALUES (:t, :id, :title, CASE WHEN :deleted THEN now() END)"
                    ),
                    row,
                )
                for code in codes:
                    connection.execute(
                        text("INSERT INTO document_departments VALUES (:t, :d, :p)"),
                        {"t": tenant, "d": documents[title], "p": departments[code]},
                    )
    return World(documents)
