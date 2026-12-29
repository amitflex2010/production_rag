"""Story 4.1: each admin action is recorded in the audit log, with who and when."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.documents import admin_router
from app.repositories import audit
from tests.seed import World
from tests.test_uploads import ADMIN, admin_db, auth, client, files, stored, upload, world  # noqa: F401
from tests.tokens import OTHER_TENANT, TENANT


def entries(engine: Engine) -> list[tuple[str, str, str, str]]:
    query = text("SELECT tenant_id, actor, action, target, at FROM audit_log ORDER BY id")
    with engine.connect() as connection:
        rows = connection.execute(query).all()
    now = datetime.now(UTC)
    assert all(now - timedelta(minutes=1) < row.at <= now + timedelta(minutes=1) for row in rows)
    return [(str(row.tenant_id), row.actor, row.action, row.target) for row in rows]


def admin(subject: str = "admin-1", **claims: Any) -> dict[str, str]:
    return auth(sub=subject, **ADMIN, **claims)


def test_each_admin_action_is_recorded_with_who_and_when(
    client: TestClient,  # noqa: F811
    world: World,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    document = upload(client, "a.txt", b"text", admin()).json()["id"]
    path = f"/admin/documents/{document}"
    new = {"file": ("b.txt", b"new text")}

    assert client.post(f"{path}/versions", files=new, headers=admin()).status_code == 201
    body = {"departments": ["HR"]}
    other = admin("admin-2")
    assert client.put(f"{path}/departments", json=body, headers=other).status_code == 204
    assert client.delete(path, headers=admin()).status_code == 204

    assert entries(admin_db) == [
        (TENANT, "admin-1", "document.upload", document),
        (TENANT, "admin-1", "document.replace", document),
        (TENANT, "admin-2", "document.departments", document),
        (TENANT, "admin-1", "document.delete", document),
    ]


def test_every_changing_route_is_one_of_those() -> None:
    changing = {
        (method, route.path)
        for route in admin_router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or set()) - {"GET", "HEAD", "OPTIONS"}
    }

    assert changing == {
        ("POST", "/admin/documents"),
        ("POST", "/admin/documents/{document_id}/versions"),
        ("PUT", "/admin/documents/{document_id}/departments"),
        ("DELETE", "/admin/documents/{document_id}"),
    }


def test_a_refused_action_records_nothing(
    client: TestClient,  # noqa: F811
    world: World,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    mine, theirs = world.documents["hr"], world.documents["other tenant"]
    employee = auth(sub="someone", roles=["employee"])
    new = {"file": ("b.txt", b"text")}
    wrong = {"departments": ["NOPE"]}

    assert upload(client, "a.txt", b"text", employee).status_code == 403
    assert client.delete(f"/admin/documents/{mine}", headers=employee).status_code == 403
    assert upload(client, "a.exe", b"MZ", admin()).status_code == 415
    assert upload(client, "a.txt", b"text", admin(), departments=["NOPE"]).status_code == 422
    for document in (theirs, uuid4(), world.documents["deleted"]):
        path = f"/admin/documents/{document}"
        assert client.delete(path, headers=admin()).status_code == 404
        assert client.post(f"{path}/versions", files=new, headers=admin()).status_code == 404
    response = client.put(f"/admin/documents/{mine}/departments", json=wrong, headers=admin())
    assert response.status_code == 422

    assert entries(admin_db) == []


@pytest.mark.parametrize("action", ["upload", "replace", "departments", "delete"])
def test_an_action_that_cannot_be_recorded_does_not_happen(
    client: TestClient,  # noqa: F811
    world: World,  # noqa: F811
    admin_db: Engine,  # noqa: F811
    files: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    def state() -> list[Any]:
        with admin_db.connect() as connection:
            return [
                connection.execute(text(f"SELECT * FROM {table} ORDER BY 1, 2, 3")).all()
                for table in ("documents", "document_departments", "document_versions")
            ]

    def fail(*arguments: object) -> None:
        raise RuntimeError("no audit log")

    before = state()
    monkeypatch.setattr(audit, "record", fail)
    path = f"/admin/documents/{world.documents['hr']}"

    with pytest.raises(RuntimeError, match="no audit log"):
        if action == "upload":
            upload(client, "a.txt", b"text", admin())
        elif action == "replace":
            client.post(f"{path}/versions", files={"file": ("b.txt", b"x")}, headers=admin())
        elif action == "departments":
            client.put(f"{path}/departments", json={"departments": ["IT"]}, headers=admin())
        else:
            client.delete(path, headers=admin())

    assert state() == before
    assert stored(files) == []


def test_an_administrator_lists_their_tenants_departments(
    client: TestClient,  # noqa: F811
    world: World,  # noqa: F811
    admin_db: Engine,  # noqa: F811
) -> None:
    with admin_db.begin() as connection:
        connection.execute(
            text("INSERT INTO departments (tenant_id, id, code) VALUES (:t, :id, 'ONLYTHEIRS')"),
            {"t": OTHER_TENANT, "id": uuid4()},
        )

    assert client.get("/admin/departments", headers=admin()).json() == ["HR", "IT"]
    assert client.get("/admin/departments", headers=auth(roles=["employee"])).status_code == 403
    assert client.get("/admin/departments").status_code == 401
