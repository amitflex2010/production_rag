"""The two searches. Run inside tenant_transaction, which limits both to one tenant.

Both apply the same condition before ranking: the asker's departments, current versions of
documents that are not deleted, and vectors of the model in use.
"""

from typing import Any

from sqlalchemy import (
    ColumnElement,
    Connection,
    RowMapping,
    Select,
    Text,
    and_,
    cast,
    column,
    func,
    literal,
    literal_column,
    select,
    table,
    text,
)
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.types import UserDefinedType

from app.repositories.documents import documents, visible_to

chunks = table(
    "chunks",
    column("tenant_id"),
    column("id"),
    column("version_id"),
    column("position"),
    column("heading"),
    column("page"),
    column("content"),
    column("embedding"),
    column("embedding_model"),
    column("search"),
)


class _Vector(UserDefinedType[str]):
    cache_ok = True

    def get_col_spec(self, **_: Any) -> str:
        return "vector"


def _permitted(codes: list[str], model: str) -> ColumnElement[bool]:
    return and_(
        chunks.c.tenant_id == documents.c.tenant_id,
        chunks.c.version_id == documents.c.current_version_id,
        chunks.c.embedding_model == model,
        visible_to(codes),
    )


def _passages(*extra: ColumnElement[Any]) -> Select[Any]:
    return select(
        chunks.c.id.label("chunk_id"),
        documents.c.id.label("document_id"),
        documents.c.title,
        chunks.c.position,
        chunks.c.heading,
        chunks.c.page,
        chunks.c.content,
        *extra,
    )


def vector_query(codes: list[str], vector: list[float], model: str, limit: int = 50) -> Select[Any]:
    distance = chunks.c.embedding.op("<=>")(cast(literal(str(vector)), _Vector()))
    # Ordered by distance alone: a second key would stop PostgreSQL using the vector index.
    return (
        _passages(distance.label("distance"))
        .where(_permitted(codes, model))
        .order_by(distance)
        .limit(limit)
    )


def nearest(
    connection: Connection, codes: list[str], vector: list[float], model: str, limit: int
) -> list[RowMapping]:
    # Keep scanning the index until enough permitted rows are found (ADR 0002).
    connection.execute(text("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"))
    rows = connection.execute(vector_query(codes, vector, model, limit)).mappings()
    return sorted(rows, key=lambda row: (row["distance"], row["title"], row["position"]))


def matching(
    connection: Connection, codes: list[str], question: str, model: str, limit: int
) -> list[RowMapping]:
    # plainto_tsquery asks for every word; a question should match on any of them.
    every_word = func.plainto_tsquery(literal_column("'english'"), question)
    any_word = cast(func.replace(cast(every_word, Text), "&", "|"), TSQUERY)
    query = (
        _passages()
        .where(_permitted(codes, model), chunks.c.search.op("@@")(any_word))
        .order_by(
            func.ts_rank(chunks.c.search, any_word).desc(), documents.c.title, chunks.c.position
        )
        .limit(limit)
    )
    return list(connection.execute(query).mappings())
