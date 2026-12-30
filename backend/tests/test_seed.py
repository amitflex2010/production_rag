"""Development data: the sample tenants and departments, loaded by one repeatable command."""

import subprocess

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.repositories.database import database_url
from tests.samples import SAMPLES, load


def rows(query: str) -> set[tuple[str, ...]]:
    engine = create_engine(database_url())
    with engine.connect() as connection:
        found = {tuple(str(v) for v in row) for row in connection.execute(text(query))}
    engine.dispose()
    return found


def test_seeding_twice_loads_each_tenant_and_department_once(config: Config) -> None:
    command.upgrade(config, "head")
    for _ in range(2):
        result = subprocess.run(
            ["python", "-m", "app.seed", str(SAMPLES / "tenants.json")],
            cwd=SAMPLES.parent,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr

    tenants = load("tenants.json")["tenants"]
    assert rows("SELECT id, name FROM tenants") == {(t["id"], t["name"]) for t in tenants}
    assert rows("SELECT tenant_id, code FROM departments") == {
        (t["id"], code) for t in tenants for code in t["departments"]
    }
    assert rows("SELECT count(*) FROM departments") == {("4",)}
    assert rows("SELECT id, support_email FROM tenants") == {
        (t["id"], t["support_email"]) for t in tenants
    }


def test_seeding_fills_a_missing_support_address_and_keeps_an_existing_one(
    config: Config,
) -> None:
    command.upgrade(config, "head")
    first, second = load("tenants.json")["tenants"]
    engine = create_engine(database_url())
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, support_email) VALUES "
                "(:a, 'Already', NULL), (:b, 'Changed', 'chosen@tenant-b.example')"
            ),
            {"a": first["id"], "b": second["id"]},
        )
    engine.dispose()

    subprocess.run(
        ["python", "-m", "app.seed", str(SAMPLES / "tenants.json")], cwd=SAMPLES.parent, check=True
    )

    assert rows("SELECT id, support_email FROM tenants") == {
        (first["id"], first["support_email"]),
        (second["id"], "chosen@tenant-b.example"),
    }
