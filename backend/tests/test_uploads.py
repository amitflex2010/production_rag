"""Acceptance for story 2.1: PDF, Word and text accepted; other types and files over
20 MB rejected."""

import asyncio
import io
import zipfile
from collections.abc import Iterator, MutableMapping
from pathlib import Path
from typing import IO, Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text

from app.api.auth import get_verifier
from app.api.documents import get_queue, get_storage
from app.api.upload_form import safe_name
from app.main import app
from app.repositories import documents as repository
from app.repositories.database import database_url, get_engine
from app.repositories.storage import LocalStorage
from app.services.auth import TokenVerifier
from tests.seed import World, seed_documents
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token

MAX_BYTES = 20 * 1024 * 1024
PDF = b"%PDF-1.7\n1 0 obj << >> endobj\n%%EOF\n"
ADMIN = {"departments": ["IT"], "roles": ["employee", "admin"]}


class NoQueue:
    def enqueue(self, tenant_id: UUID, version_id: UUID) -> None:
        pass


def docx(*extra: str, document: bool = True) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        if document:
            archive.writestr("word/document.xml", "<document/>")
        for name in extra:
            archive.writestr(name, "x")
    return buffer.getvalue()


def auth(**claims: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(**claims)}"}


@pytest.fixture
def admin_db(config: Config) -> Iterator[Engine]:
    command.upgrade(config, "head")
    engine = create_engine(database_url())
    yield engine
    engine.dispose()
    get_engine().dispose()
    get_engine.cache_clear()


@pytest.fixture
def world(admin_db: Engine) -> World:
    return seed_documents(admin_db, UUID(TENANT), UUID(OTHER_TENANT))


@pytest.fixture
def files(tmp_path: Path) -> Path:
    return tmp_path / "files"


@pytest.fixture
def client(files: Path) -> Iterator[TestClient]:
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    app.dependency_overrides[get_storage] = lambda: LocalStorage(files)
    app.dependency_overrides[get_queue] = lambda: NoQueue()
    yield TestClient(app)
    app.dependency_overrides.clear()


def upload(
    client: TestClient,
    name: str,
    content: bytes,
    headers: dict[str, str] | None = None,
    **fields: Any,
) -> Any:
    return client.post(
        "/admin/documents",
        files={"file": (name, content)},
        data=fields,
        headers=headers or auth(**ADMIN),
    )


def stored(files: Path) -> list[Path]:
    return sorted(path for path in files.rglob("*") if path.is_file())


def versions(engine: Engine) -> list[Any]:
    with engine.connect() as connection:
        query = text("SELECT * FROM document_versions")
        return list(connection.execute(query).mappings())


@pytest.mark.parametrize(
    ("name", "content", "content_type"),
    [
        ("policy.pdf", PDF, "application/pdf"),
        (
            "policy.DOCX",
            docx(),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ),
        ("policy.txt", "Leave: 25 days, café".encode(), "text/plain"),
        ("policy.md", b"\xef\xbb\xbf# Leave\n", "text/markdown"),
    ],
)
def test_accepted_types_are_stored_and_queued(
    client: TestClient,
    world: World,
    admin_db: Engine,
    files: Path,
    name: str,
    content: bytes,
    content_type: str,
) -> None:
    response = upload(client, name, content)

    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["title"], body["status"], body["departments"]) == ("policy", "queued", [])
    (version,) = versions(admin_db)
    assert (version["original_name"], version["content_type"], version["size_bytes"]) == (
        name,
        content_type,
        len(content),
    )
    assert version["status"] == "queued"
    assert version["storage_key"] == f"{TENANT}/{body['id']}/{version['id']}"
    assert stored(files) == [files / version["storage_key"]]
    assert stored(files)[0].read_bytes() == content


def test_title_and_departments_are_applied(client: TestClient, world: World) -> None:
    response = upload(client, "x.txt", b"text", title="Leave policy", departments=["HR", "IT"])

    assert response.status_code == 201, response.text
    assert response.json()["departments"] == ["HR", "IT"]
    seen = client.get("/documents", headers=auth(departments=["HR"])).json()
    assert "Leave policy" in {document["title"] for document in seen}


def test_without_a_department_only_admins_see_it(client: TestClient, world: World) -> None:
    created = upload(client, "secret.txt", b"text").json()

    everyone = auth(departments=["HR", "IT"])
    assert client.get(f"/documents/{created['id']}", headers=everyone).status_code == 404
    listed = client.get("/admin/documents", headers=auth(**ADMIN)).json()
    assert created["id"] in {document["id"] for document in listed}


def test_the_tenant_comes_from_the_token(client: TestClient, world: World) -> None:
    created = upload(client, "a.txt", b"text").json()
    other = auth(tenant_id=OTHER_TENANT, **ADMIN)

    listed = client.get("/admin/documents", headers=other).json()
    assert created["id"] not in {document["id"] for document in listed}


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("sheet.xlsx", docx(document=False)),
        ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"),
        ("program.exe", b"MZ\x90\x00"),
        ("page.html", b"<script>alert(1)</script>"),
        ("noextension", b"text"),
        ("disguised.pdf", b"MZ\x90\x00"),
        ("disguised.docx", PDF),
        ("zip.docx", docx(document=False)),
        ("macro.docx", docx("word/vbaProject.bin")),
        ("binary.txt", b"abc\x00def"),
        ("latin1.txt", b"caf\xe9"),
        ("utf16.txt", "text".encode("utf-16")),
    ],
)
def test_other_or_disguised_types_are_rejected(
    client: TestClient, world: World, admin_db: Engine, files: Path, name: str, content: bytes
) -> None:
    assert upload(client, name, content).status_code == 415
    assert (stored(files), versions(admin_db)) == ([], [])


def test_an_empty_file_is_rejected(client: TestClient, world: World, files: Path) -> None:
    assert upload(client, "empty.txt", b"").status_code == 422
    assert stored(files) == []


def test_a_file_of_exactly_20_mb_is_accepted(client: TestClient, world: World) -> None:
    assert upload(client, "big.txt", b"a" * MAX_BYTES).status_code == 201


def test_a_file_one_byte_over_20_mb_is_rejected(
    client: TestClient, world: World, admin_db: Engine, files: Path
) -> None:
    assert upload(client, "big.txt", b"a" * (MAX_BYTES + 1)).status_code == 413
    assert (stored(files), versions(admin_db)) == ([], [])


def call_app(
    headers: dict[str, str], body_chunks: int, path: str = "/admin/documents"
) -> tuple[int, int]:
    """Sends a chunked upload with no Content-Length. Returns (status, chunks the app read)."""
    opening = b'--b\r\nContent-Disposition: form-data; name="file"; filename="a.txt"\r\n\r\n'
    read = 0
    sent: list[MutableMapping[str, Any]] = []

    async def receive() -> MutableMapping[str, Any]:
        nonlocal read
        read += 1
        chunk = opening if read == 1 else b"a" * (1024 * 1024)
        return {"type": "http.request", "body": chunk, "more_body": read < body_chunks}

    async def send(message: MutableMapping[str, Any]) -> None:
        sent.append(message)

    all_headers = {"content-type": "multipart/form-data; boundary=b", **headers}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in all_headers.items()],
        "client": ("test", 1),
        "server": ("test", 80),
    }
    asyncio.run(app(scope, receive, send))
    return sent[0]["status"], read


@pytest.mark.parametrize(("claims", "status"), [(None, 401), ({"roles": ["employee"]}, 403)])
def test_nothing_is_read_from_a_caller_who_may_not_upload(
    client: TestClient, claims: dict[str, Any] | None, status: int
) -> None:
    headers = {} if claims is None else auth(**claims)

    assert call_app(headers, body_chunks=100) == (status, 0)


def test_reading_stops_at_the_limit_without_a_content_length(
    client: TestClient, world: World, files: Path
) -> None:
    status, read = call_app(auth(**ADMIN), body_chunks=100)

    assert status == 413
    assert read <= 23
    assert stored(files) == []


@pytest.mark.parametrize("name", ["../../etc/notes.txt", "..\\..\\notes.txt", "/tmp/notes.txt"])
def test_the_file_name_never_reaches_the_storage_path(
    client: TestClient, world: World, admin_db: Engine, files: Path, name: str
) -> None:
    response = upload(client, name, b"text")

    assert response.status_code == 201, response.text
    (version,) = versions(admin_db)
    assert version["original_name"] == "notes.txt"
    assert stored(files) == [files / version["storage_key"]]


def test_control_characters_are_removed_from_the_stored_name() -> None:
    assert safe_name("no\tt\x00es\r\n.txt\u202e") == "notes.txt"


def test_an_unknown_department_leaves_nothing_behind(
    client: TestClient, world: World, admin_db: Engine, files: Path
) -> None:
    response = upload(client, "a.txt", b"text", departments=["HR", "Nope"])

    assert response.status_code == 422
    assert (stored(files), versions(admin_db)) == ([], [])


def test_a_tenant_that_is_not_set_up_is_told_so(
    client: TestClient, admin_db: Engine, files: Path
) -> None:
    assert upload(client, "a.txt", b"text").status_code == 409
    assert stored(files) == []


@pytest.mark.parametrize(
    "fields",
    [
        {"title": "x" * 201},
        {"title": "  "},
        {"title": "a\x00b"},
        {"departments": ["x" * 65]},
        {"departments": ["a\x00b"]},
        {"surprise": "1"},
    ],
)
def test_bad_form_fields_are_rejected(
    client: TestClient, world: World, files: Path, fields: dict[str, Any]
) -> None:
    assert upload(client, "a.txt", b"text", **fields).status_code == 422
    assert stored(files) == []


def test_a_request_without_a_file_is_rejected(client: TestClient, world: World) -> None:
    response = client.post("/admin/documents", data={"title": "t"}, headers=auth(**ADMIN))

    assert response.status_code == 422


def test_storage_refuses_keys_that_leave_its_folder(tmp_path: Path) -> None:
    storage = LocalStorage(tmp_path / "files")

    with pytest.raises(ValueError):
        storage.save("../outside", io.BytesIO(b"x"))
    assert not (tmp_path / "outside").exists()


def nothing_was_kept(engine: Engine, files: Path, documents_before: int) -> None:
    assert (stored(files), versions(engine)) == ([], [])
    with engine.connect() as connection:
        count = connection.execute(text("SELECT count(*) FROM documents")).scalar_one()
    assert count == documents_before


def document_count(world: World) -> int:
    return len(world.documents)


def test_a_database_failure_after_the_file_is_saved_removes_it(
    client: TestClient,
    world: World,
    admin_db: Engine,
    files: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: Any, **kwargs: Any) -> None:
        assert stored(files), "the file is saved before this step"
        raise RuntimeError("database failed")

    monkeypatch.setattr(repository, "add_queued_version", fail)

    with pytest.raises(RuntimeError, match="database failed"):
        upload(client, "a.txt", b"text")

    nothing_was_kept(admin_db, files, document_count(world))


def test_a_storage_failure_leaves_no_rows(
    client: TestClient, world: World, admin_db: Engine, files: Path
) -> None:
    class FullDisk(LocalStorage):
        def save(self, key: str, content: IO[bytes]) -> None:
            raise OSError("disk full")

    app.dependency_overrides[get_storage] = lambda: FullDisk(files)

    with pytest.raises(OSError, match="disk full"):
        upload(client, "a.txt", b"text")

    nothing_was_kept(admin_db, files, document_count(world))


@pytest.mark.parametrize(("claims", "status"), [(None, 401), ({"roles": ["employee"]}, 403)])
def test_a_new_version_is_not_read_from_a_caller_who_may_not_upload(
    client: TestClient, claims: dict[str, Any] | None, status: int
) -> None:
    headers = {} if claims is None else auth(**claims)
    path = f"/admin/documents/{uuid4()}/versions"

    assert call_app(headers, body_chunks=100, path=path) == (status, 0)


@pytest.mark.parametrize(
    ("name", "content", "status"),
    [("big.txt", b"a" * (MAX_BYTES + 1), 413), ("page.html", b"<html>", 415)],
)
def test_a_new_version_keeps_the_upload_limits(
    client: TestClient,
    world: World,
    admin_db: Engine,
    files: Path,
    name: str,
    content: bytes,
    status: int,
) -> None:
    document = upload(client, "a.txt", b"text").json()["id"]

    response = client.post(
        f"/admin/documents/{document}/versions",
        files={"file": (name, content)},
        headers=auth(**ADMIN),
    )

    assert response.status_code == status
    assert (len(stored(files)), len(versions(admin_db))) == (1, 1)
