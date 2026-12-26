"""Initial schema, as in docs/DATA-MODEL.md. Roles and row-level security are story 1.2."""

from alembic import op

revision: str = "0001"
down_revision: str | None = None

UPGRADE = (
    """
    CREATE EXTENSION IF NOT EXISTS vector
    """,
    """
    CREATE TABLE tenants (id uuid PRIMARY KEY, name text NOT NULL, created_at timestamptz NOT
      NULL DEFAULT now())
    """,
    """
    CREATE TABLE users (
      tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, subject text NOT NULL, email
        text NOT NULL,
      PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, subject))
    """,
    """
    CREATE TABLE departments (
      tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, code text NOT NULL,
      PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, code))
    """,
    """
    CREATE TABLE documents (
      tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, title text NOT NULL,
      current_version_id uuid, deleted_at timestamptz,
      PRIMARY KEY (tenant_id, id))
    """,
    """
    CREATE TABLE document_departments (
      tenant_id uuid NOT NULL, document_id uuid NOT NULL, department_id uuid NOT NULL,
      PRIMARY KEY (tenant_id, document_id, department_id),
      FOREIGN KEY (tenant_id, document_id) REFERENCES documents ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, department_id) REFERENCES departments ON DELETE CASCADE)
    """,
    """
    CREATE TABLE document_versions (
      tenant_id uuid NOT NULL, id uuid NOT NULL, document_id uuid NOT NULL, storage_key text NOT
        NULL,
      status text NOT NULL CHECK (status IN ('queued','processing','ready','failed')), error text,
      created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, document_id, id),
      FOREIGN KEY (tenant_id, document_id) REFERENCES documents ON DELETE CASCADE)
    """,
    """
    ALTER TABLE documents ADD FOREIGN KEY (tenant_id, id, current_version_id)
      REFERENCES document_versions (tenant_id, document_id, id)
    """,
    """
    CREATE TABLE chunks (
      tenant_id uuid NOT NULL, id uuid NOT NULL, version_id uuid NOT NULL, position int NOT NULL,
      heading text, page int, content text NOT NULL, content_hash text NOT NULL,
      embedding vector(1536) NOT NULL, embedding_model text NOT NULL,
      search tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
      PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, version_id, position),
      FOREIGN KEY (tenant_id, version_id) REFERENCES document_versions ON DELETE CASCADE)
    """,
    """
    CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops)
    """,
    """
    CREATE INDEX ON chunks USING gin (search)
    """,
    """
    CREATE TABLE conversations (
      tenant_id uuid NOT NULL, id uuid NOT NULL, user_id uuid NOT NULL, created_at timestamptz
        NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id), FOREIGN KEY (tenant_id, user_id) REFERENCES users)
    """,
    """
    CREATE TABLE messages (
      tenant_id uuid NOT NULL, id uuid NOT NULL, conversation_id uuid NOT NULL,
      role text NOT NULL CHECK (role IN ('user','assistant')), content text NOT NULL,
      sources jsonb, answered boolean, tokens_in int, tokens_out int, latency_ms int,
      question_id uuid, CHECK (question_id IS NULL OR role = 'assistant'),
      created_at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, conversation_id, id),
      FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations ON DELETE CASCADE,
      FOREIGN KEY (tenant_id, conversation_id, question_id) REFERENCES messages (tenant_id,
        conversation_id, id) ON DELETE CASCADE)
    """,
    """
    CREATE TABLE feedback (
      tenant_id uuid NOT NULL, message_id uuid NOT NULL, rating smallint NOT NULL CHECK (rating
        IN (-1,1)), comment text,
      PRIMARY KEY (tenant_id, message_id), FOREIGN KEY (tenant_id, message_id) REFERENCES
        messages ON DELETE CASCADE)
    """,
    """
    CREATE TABLE tickets (
      tenant_id uuid NOT NULL, id uuid NOT NULL, message_id uuid NOT NULL,
      status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
      PRIMARY KEY (tenant_id, id), FOREIGN KEY (tenant_id, message_id) REFERENCES messages ON
        DELETE CASCADE)
    """,
    """
    CREATE TABLE audit_log (
      tenant_id uuid NOT NULL REFERENCES tenants, id bigint GENERATED ALWAYS AS IDENTITY, actor
        text NOT NULL,
      action text NOT NULL, target text, at timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (tenant_id, id))
    """,
)

# Children before parents.
TABLES = (
    "audit_log",
    "tickets",
    "feedback",
    "messages",
    "conversations",
    "chunks",
    "document_departments",
    "document_versions",
    "documents",
    "departments",
    "users",
    "tenants",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    # documents and document_versions reference each other; CASCADE drops that constraint.
    for table in TABLES:
        cascade = " CASCADE" if table == "document_versions" else ""
        op.execute(f"DROP TABLE {table}{cascade}")
    op.execute("DROP EXTENSION vector")
