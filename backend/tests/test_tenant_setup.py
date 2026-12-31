"""Story 4.5: a new tenant is created from one file, by one command."""

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import Engine, create_engine, text

from app.repositories.database import database_url
from app.services.tenant_setup import (
    Account,
    DirectoryUnavailable,
    Person,
    SetupRefused,
    TenantFile,
    set_up_tenant,
)
from tests.samples import SAMPLES

SPEC: dict[str, Any] = {
    "name": "Fernhollow Studios",
    "departments": ["HR", "IT"],
    "support_email": "support@fernhollow.example",
    "users": [
        {"email": "Ana.Admin@fernhollow.example", "departments": ["IT"], "admin": True},
        {"email": "ed@fernhollow.example", "departments": ["HR"]},
    ],
}


class FakeDirectory:
    """Holds accounts in memory, as the identity provider would."""

    def __init__(self) -> None:
        self.accounts: dict[str, Account] = {}
        self.passwords: dict[str, str] = {}
        self.fail_on_password: str | None = None

    def find(self, email: str) -> list[Account]:
        return [a.model_copy(deep=True) for a in self.accounts.values() if a.email == email]

    def create(self, person: Person, tenant_id: str) -> str:
        assert not self.find(person.email), "the provider refuses a second account"
        user_id = str(uuid4())
        self.accounts[user_id] = Account(
            id=user_id,
            email=person.email,
            tenant_id=tenant_id,
            departments=person.departments,
            roles=[],
            has_password=False,
        )
        return user_id

    def add_roles(self, user_id: str, roles: list[str]) -> None:
        account = self.accounts[user_id]
        account.roles = sorted({*account.roles, *roles})

    def set_temporary_password(self, user_id: str, password: str) -> None:
        if self.accounts[user_id].email == self.fail_on_password:
            raise DirectoryUnavailable("stopped here")
        self.accounts[user_id].has_password = True
        self.passwords[self.accounts[user_id].email] = password


@pytest.fixture
def engine(config: Config) -> Iterator[Engine]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    yield engine
    engine.dispose()


def run(spec: dict[str, Any], directory: FakeDirectory, engine: Engine) -> str:
    lines: list[str] = []
    set_up_tenant(TenantFile.model_validate(spec), directory, engine, lines.append)
    return "\n".join(lines)


def rows(engine: Engine, query: str) -> list[tuple[str, ...]]:
    with engine.connect() as connection:
        return sorted(tuple(str(v) for v in row) for row in connection.execute(text(query)))


def account(directory: FakeDirectory, email: str) -> Account:
    (found,) = directory.find(email)
    return found


def test_the_example_file_is_accepted() -> None:
    example = TenantFile.model_validate_json((SAMPLES / "new-tenant.example.json").read_bytes())

    assert [person.admin for person in example.users] == [True, False]


def test_creates_the_tenant_its_departments_and_its_users(engine: Engine) -> None:
    directory = FakeDirectory()

    output = run(SPEC, directory, engine)

    ((tenant_id, name, support),) = rows(engine, "SELECT id, name, support_email FROM tenants")
    assert (name, support) == ("Fernhollow Studios", "support@fernhollow.example")
    assert rows(engine, "SELECT code FROM departments") == [("HR",), ("IT",)]
    admin = account(directory, "ana.admin@fernhollow.example")
    employee = account(directory, "ed@fernhollow.example")
    assert (admin.tenant_id, admin.departments, admin.roles) == (
        tenant_id,
        ["IT"],
        ["admin", "employee"],
    )
    assert (employee.tenant_id, employee.departments, employee.roles) == (
        tenant_id,
        ["HR"],
        ["employee"],
    )
    for email, password in directory.passwords.items():
        assert len(password) >= 16 and f"{email}  temporary password: {password}" in output
    assert len(set(directory.passwords.values())) == 2


def test_running_again_changes_nothing_and_shows_no_password(engine: Engine) -> None:
    directory = FakeDirectory()
    run(SPEC, directory, engine)
    before = (rows(engine, "SELECT id FROM tenants"), dict(directory.passwords))

    output = run(SPEC, directory, engine)

    assert (rows(engine, "SELECT id FROM tenants"), directory.passwords) == before
    assert len(directory.accounts) == 2
    assert "temporary password" not in output
    assert "already exists" in output


def test_running_again_adds_what_is_missing_and_keeps_what_differs(engine: Engine) -> None:
    directory = FakeDirectory()
    run(SPEC, directory, engine)
    changed = {
        **SPEC,
        "name": "fernhollow studios",  # the same organisation
        "departments": ["HR", "IT", "OPS"],
        "support_email": "other@fernhollow.example",
        "users": [
            {"email": "ed@fernhollow.example", "departments": ["OPS"], "admin": True},
            {"email": "new@fernhollow.example", "departments": ["OPS"]},
        ],
    }

    output = run(changed, directory, engine)

    assert rows(engine, "SELECT name, support_email FROM tenants") == [
        ("Fernhollow Studios", "support@fernhollow.example")
    ]
    assert rows(engine, "SELECT code FROM departments") == [("HR",), ("IT",), ("OPS",)]
    kept = account(directory, "ed@fernhollow.example")
    assert (kept.departments, kept.roles) == (["HR"], ["employee"])
    assert account(directory, "new@fernhollow.example").departments == ["OPS"]
    assert "support@fernhollow.example" in output
    assert "ed@fernhollow.example already exists and differs from the file" in output


@pytest.mark.parametrize("tenant_id", [str(uuid4()), None])
def test_an_address_belonging_elsewhere_is_refused_before_anything_is_written(
    engine: Engine, tenant_id: str | None
) -> None:
    directory = FakeDirectory()
    directory.accounts["x"] = Account(
        id="x",
        email="ed@fernhollow.example",
        tenant_id=tenant_id,
        departments=["HR"],
        roles=["employee"],
        has_password=True,
    )

    with pytest.raises(SetupRefused, match="ed@fernhollow.example"):
        run(SPEC, directory, engine)

    assert rows(engine, "SELECT id FROM tenants") == []
    assert list(directory.accounts) == ["x"]


def test_two_organisations_with_the_same_name_are_refused(engine: Engine) -> None:
    with engine.begin() as connection:
        for _ in range(2):
            connection.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, 'Fernhollow Studios')"),
                {"id": uuid4()},
            )
    directory = FakeDirectory()

    with pytest.raises(SetupRefused, match="More than one"):
        run(SPEC, directory, engine)

    assert directory.accounts == {}


def test_a_run_that_stopped_part_way_is_completed_by_running_again(engine: Engine) -> None:
    directory = FakeDirectory()
    directory.fail_on_password = "ed@fernhollow.example"
    lines: list[str] = []
    with pytest.raises(DirectoryUnavailable):
        set_up_tenant(TenantFile.model_validate(SPEC), directory, engine, lines.append)
    first = directory.passwords["ana.admin@fernhollow.example"]
    # Shown as soon as it was set, so it is not lost with the run.
    assert any(first in line for line in lines)
    directory.fail_on_password = None

    output = run(SPEC, directory, engine)

    assert account(directory, "ed@fernhollow.example").has_password
    assert directory.passwords["ana.admin@fernhollow.example"] == first
    assert directory.passwords["ed@fernhollow.example"] in output
    assert len(directory.accounts) == 2


@pytest.mark.parametrize(
    "narrowed",
    [
        {"email": "ana.admin@fernhollow.example", "departments": ["IT"]},  # no longer admin
        {"email": "ana.admin@fernhollow.example", "departments": ["HR"], "admin": True},
    ],
)
def test_an_unfinished_user_with_more_access_than_the_file_is_refused(
    engine: Engine, narrowed: dict[str, Any]
) -> None:
    directory = FakeDirectory()
    directory.fail_on_password = "ana.admin@fernhollow.example"
    with pytest.raises(DirectoryUnavailable):
        run(SPEC, directory, engine)
    directory.fail_on_password = None

    with pytest.raises(SetupRefused, match="delete it in Keycloak"):
        run({**SPEC, "users": [narrowed]}, directory, engine)

    assert not account(directory, "ana.admin@fernhollow.example").has_password


@pytest.mark.parametrize(
    "change",
    [
        {"name": "  "},
        {"departments": []},
        {"departments": ["hr", "IT"]},
        {"support_email": "not an address"},
        {"users": [{"email": "a@x.example", "departments": ["FINANCE"]}]},
        {"users": [{"email": "a@x.example", "departments": []}]},
        {"users": [{"email": "a@x.example", "departments": ["HR"], "admn": True}]},
        {
            "users": [
                {"email": "a@x.example", "departments": ["HR"]},
                {"email": "A@x.example", "departments": ["IT"]},
            ]
        },
    ],
)
def test_a_mistake_in_the_file_is_rejected(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TenantFile.model_validate({**SPEC, **change})
