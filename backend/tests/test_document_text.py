"""Story 3.4a: opening a source shows the document's current text, to those who may see it."""

from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.api.auth import get_verifier
from app.main import app
from app.services.auth import TokenVerifier
from app.services.chunking import MAX_WORDS, chunk
from app.services.documents import joined
from app.services.parsing import Section
from tests.test_search import add, admin_db  # noqa: F401
from tests.tokens import AUDIENCE, ISSUER, OTHER_TENANT, TENANT, StaticKeys, token


@pytest.fixture
def client(admin_db: Engine) -> Iterator[TestClient]:  # noqa: F811
    app.dependency_overrides[get_verifier] = lambda: TokenVerifier(ISSUER, AUDIENCE, StaticKeys())
    yield TestClient(app)
    app.dependency_overrides.clear()


def read(client: TestClient, document: UUID, **claims: Any) -> Any:
    headers = {"Authorization": f"Bearer {token(**claims)}"}
    return client.get(f"/documents/{document}/text", headers=headers)


def words(count: int, prefix: str = "w") -> str:
    return " ".join(f"{prefix}{n}" for n in range(count))


def pieces(*sections: Section) -> list[tuple[str | None, int | None, str]]:
    return [(c.heading, c.page, c.content) for c in chunk(list(sections))]


def test_a_long_section_is_shown_once_without_its_overlaps() -> None:
    long = words(MAX_WORDS * 3)
    cut = pieces(Section("Entitlement", [(1, long)]))
    assert len(cut) > 2

    assert joined(cut) == [("Entitlement", 1, long)]


def test_sections_stay_apart_even_with_the_same_heading() -> None:
    cut = pieces(Section(None, [(1, "Same words.")]), Section(None, [(2, "Same words.")]))

    assert joined(cut) == [(None, 1, "Same words."), (None, 2, "Same words.")]


def test_the_text_of_a_visible_document_is_returned(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    document = add(admin_db, "Leave", "You get 25 days.", heading="Entitlement")

    response = read(client, document)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": str(document),
        "title": "Leave",
        "sections": [{"heading": "Entitlement", "page": None, "text": "You get 25 days."}],
    }


@pytest.mark.parametrize(
    "claims",
    [{"departments": ["IT"]}, {"departments": []}, {"tenant_id": OTHER_TENANT}],
    ids=["other department", "no department", "other tenant"],
)
def test_others_cannot_read_it(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
    claims: dict[str, Any],
) -> None:
    document = add(admin_db, "Leave")

    assert read(client, document, **claims).status_code == 404


def test_a_deleted_or_unknown_document_cannot_be_read(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    deleted = add(admin_db, "Old", deleted=True)

    assert read(client, deleted).status_code == 404
    assert read(client, uuid4()).status_code == 404
    assert client.get(f"/documents/{deleted}/text").status_code == 401


def test_only_the_current_version_is_shown(
    client: TestClient,
    admin_db: Engine,  # noqa: F811
) -> None:
    document = add(admin_db, "Leave", "current words")
    ids = {"t": TENANT, "d": document, "v": uuid4(), "c": uuid4()}
    with admin_db.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO document_versions (tenant_id, id, document_id, storage_key, status) "
                "VALUES (:t, :v, :d, 'key2', 'processing')"
            ),
            ids,
        )
        connection.execute(
            text(
                "INSERT INTO chunks (tenant_id, id, version_id, position, content, content_hash) "
                "VALUES (:t, :c, :v, 0, 'unreleased words', 'h')"
            ),
            ids,
        )

    assert [s["text"] for s in read(client, document).json()["sections"]] == ["current words"]
