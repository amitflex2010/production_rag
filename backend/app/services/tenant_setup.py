"""Creates a tenant and its users from one description. Safe to repeat.

It adds what is missing and changes nothing that exists, except to finish a user that an earlier
run left without a password.
"""

import secrets
from collections.abc import Callable
from typing import Annotated, Protocol, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import Engine

from app.repositories.setup import ensure_tenant, find_tenants

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# One spelling only, so that "hr" and "HR" cannot both be created.
Code = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_-]{0,31}$")]
Address = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]


class Person(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: Address
    departments: list[Code] = Field(min_length=1)
    admin: bool = False
    first_name: Annotated[str, StringConstraints(max_length=100)] = ""
    last_name: Annotated[str, StringConstraints(max_length=100)] = ""

    @property
    def roles(self) -> list[str]:
        return ["admin", "employee"] if self.admin else ["employee"]


class TenantFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    departments: list[Code] = Field(min_length=1)
    support_email: Address
    users: list[Person] = Field(min_length=1)

    @model_validator(mode="after")
    def users_fit_the_tenant(self) -> Self:
        if len({person.email for person in self.users}) != len(self.users):
            raise ValueError("the same email address appears twice")
        for person in self.users:
            unknown = sorted(set(person.departments) - set(self.departments))
            if unknown:
                raise ValueError(f"{person.email} is in departments that are not listed: {unknown}")
        return self


class Account(BaseModel):
    """A user as the identity provider holds them."""

    id: str
    email: str
    tenant_id: str | None
    departments: list[str]
    roles: list[str]
    has_password: bool


class Directory(Protocol):
    """The identity provider's users."""

    def find(self, email: str) -> list[Account]:
        """Every account that has this address as its email or its username."""
        ...

    def create(self, person: Person, tenant_id: str) -> str:
        """A new account with no role and no password. Returns its id."""
        ...

    def add_roles(self, user_id: str, roles: list[str]) -> None: ...

    def set_temporary_password(self, user_id: str, password: str) -> None:
        """The user must replace it at first sign-in."""
        ...


class DirectoryUnavailable(Exception):
    pass


class SetupRefused(Exception):
    """Nothing was written."""


def set_up_tenant(
    spec: TenantFile, directory: Directory, engine: Engine, say: Callable[[str], None]
) -> None:
    with engine.connect() as connection:
        matches = find_tenants(connection, spec.name)
    if len(matches) > 1:
        raise SetupRefused(f"More than one organisation is called {spec.name!r}.")
    tenant_id, support_email = matches[0] if matches else (uuid4(), None)

    # Every address is checked before the first write.
    accounts: dict[str, Account] = {}
    for person in spec.users:
        found = directory.find(person.email)
        if not found:
            continue
        if len(found) > 1 or found[0].tenant_id != str(tenant_id):
            raise SetupRefused(f"{person.email} already belongs to another account.")
        account = found[0]
        # Finishing it must not hand over access that the file no longer gives.
        if not account.has_password and (
            sorted(account.departments) != sorted(person.departments)
            or ("admin" in account.roles and not person.admin)
        ):
            raise SetupRefused(
                f"{person.email} was left unfinished with other access than the file gives; "
                "delete it in Keycloak and run again."
            )
        accounts[person.email] = account

    with engine.begin() as connection:
        ensure_tenant(connection, tenant_id, spec.name, spec.departments, spec.support_email)
    _report_tenant(say, spec, tenant_id, bool(matches), support_email)

    for person in spec.users:
        _set_up_user(person, accounts.get(person.email), str(tenant_id), directory, say)


def _report_tenant(
    say: Callable[[str], None],
    spec: TenantFile,
    tenant_id: UUID,
    existed: bool,
    support_email: str | None,
) -> None:
    if not existed:
        say(f"Created organisation {spec.name} ({tenant_id}).")
        return
    say(f"Organisation {spec.name} ({tenant_id}) already exists; adding what is missing.")
    if support_email and support_email != spec.support_email:
        say(f"Its support address stays {support_email}.")


def _set_up_user(
    person: Person,
    account: Account | None,
    tenant_id: str,
    directory: Directory,
    say: Callable[[str], None],
) -> None:
    if account and account.has_password:
        same = sorted(account.departments) == sorted(person.departments) and (
            ("admin" in account.roles) == person.admin
        )
        note = "" if same else " and differs from the file"
        say(f"{person.email} already exists{note}; left as it is.")
        return
    user_id = account.id if account else directory.create(person, tenant_id)
    directory.add_roles(user_id, person.roles)
    # Last, so that an account with a password is a finished one.
    password = secrets.token_urlsafe(12)
    directory.set_temporary_password(user_id, password)
    # At once: it cannot be shown again if a later user fails.
    say(f"{person.email}  temporary password: {password}")
