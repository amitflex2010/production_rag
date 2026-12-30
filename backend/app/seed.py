"""Development data: loads tenants and departments from a JSON file. Safe to repeat.

Usage: python -m app.seed <file>, with DB_USER set to the admin role.
"""

import sys
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import create_engine

from app.repositories.database import database_url
from app.repositories.setup import ensure_tenant


class Tenant(BaseModel):
    id: UUID
    name: str
    departments: list[str]
    support_email: str | None = None


class SeedFile(BaseModel):
    tenants: list[Tenant]


def main() -> None:
    data = SeedFile.model_validate_json(Path(sys.argv[1]).read_bytes())
    engine = create_engine(database_url(), hide_parameters=True)
    with engine.begin() as connection:  # all or nothing
        for tenant in data.tenants:
            ensure_tenant(
                connection, tenant.id, tenant.name, tenant.departments, tenant.support_email
            )
    engine.dispose()
    print(f"Seeded {len(data.tenants)} tenants.")


if __name__ == "__main__":
    main()
