# Data model
Status: Accepted | Date: 2026-12-26

Rules: every tenant-owned table has `tenant_id`; child rows link with `(tenant_id, id)`; departments for a user come from the token; `documents.current_version_id` switches versions in one update.

Access and lifecycle rules:
- A conversation is readable only by its owner. One exception (story 4.2, accepted 2026-12-29): administrators of
  the same tenant read the text and time of questions that could not be answered, never who asked or the rest of the
  conversation. Story 4.3 (accepted 2026-12-30) widens this to rated answers: the question and comment, the titles
  cited, and the answer text only if the administrator's own departments allow every document it cites. A follow-up is shown as
  rewritten from the earlier questions and answers, so it can carry details of either, including from documents of
  departments the administrator is not in.
- A saved answer is hidden from its owner once they may no longer see a document it cites (story 3.4b).
- A document with no department is visible to nobody in answers. Admins manage all documents, but their answers use only their own departments.
- Deleting a document also removes its files and chunks. Saved `sources` keep only the document id and title.
- Deletion is permanent. The document row stays with `deleted_at` set and no current version; the worker removes its versions (story 2.5).
- A version replaced by a newer current one is removed too: there is no history (story 2.5).
- The application role is subject to RLS. A separate role that bypasses RLS is used only by migrations, tenant setup, backups and the usage report (read only, story 5.1), never by the API or worker. A restore (story 5.5) loads the database as the superuser, as `bootstrap` does (story 1.2).
- A second exception (story 4.4, accepted 2026-12-30): `unsent_tickets` gives the worker the tenant and ticket ids of
  tickets not yet emailed, nothing else.
- A ticket is one per answer; its question and user are those of the answer. A user's email is stored only once
  they raise a ticket.
- One exception (story 2.2): `pending_versions` runs as that role and gives the worker the tenant and version ids of waiting, stalled or removable (deleted or replaced) versions, nothing else.
- Every tenant table has forced RLS and a policy, and a test checks this.
- Storage for resolved questions, embedding cost and upload details is added by the stories that need it.

```sql
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE tenants (id uuid PRIMARY KEY, name text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  support_email text, -- story 4.4
  -- story 5.2: empty means the default from settings, never unlimited. Only the admin role can write these.
  monthly_question_limit int CHECK (monthly_question_limit >= 0),
  daily_upload_limit int CHECK (daily_upload_limit >= 0));

CREATE TABLE users (
  tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, subject text NOT NULL, email text, -- optional since 3.4b: sign-in gives none we need
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, subject));

CREATE TABLE departments (
  tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, code text NOT NULL,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, code));

CREATE TABLE documents (
  tenant_id uuid NOT NULL REFERENCES tenants, id uuid NOT NULL, title text NOT NULL,
  current_version_id uuid, deleted_at timestamptz,
  PRIMARY KEY (tenant_id, id));

CREATE TABLE document_departments (
  tenant_id uuid NOT NULL, document_id uuid NOT NULL, department_id uuid NOT NULL,
  PRIMARY KEY (tenant_id, document_id, department_id),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, department_id) REFERENCES departments ON DELETE CASCADE);

CREATE TABLE document_versions (
  tenant_id uuid NOT NULL, id uuid NOT NULL, document_id uuid NOT NULL, storage_key text NOT NULL,
  status text NOT NULL CHECK (status IN ('queued','processing','ready','failed')), error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  original_name text, content_type text, size_bytes bigint CHECK (size_bytes > 0), -- story 2.1
  attempts int NOT NULL DEFAULT 0, updated_at timestamptz NOT NULL DEFAULT now(), -- story 2.2
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, document_id, id),
  FOREIGN KEY (tenant_id, document_id) REFERENCES documents ON DELETE CASCADE);

ALTER TABLE documents ADD FOREIGN KEY (tenant_id, id, current_version_id)
  REFERENCES document_versions (tenant_id, document_id, id);

CREATE TABLE chunks (
  tenant_id uuid NOT NULL, id uuid NOT NULL, version_id uuid NOT NULL, position int NOT NULL,
  heading text, page int, content text NOT NULL, content_hash text NOT NULL,
  embedding vector(1536), embedding_model text, -- set together (CHECK); filled before a version is ready
  search tsvector GENERATED ALWAYS AS (setweight(to_tsvector('english', coalesce(heading, '')), 'A')
    || setweight(to_tsvector('english', content), 'B')) STORED,
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, version_id, position),
  FOREIGN KEY (tenant_id, version_id) REFERENCES document_versions ON DELETE CASCADE);
CREATE INDEX ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX ON chunks USING gin (search);
CREATE INDEX chunks_reuse ON chunks (tenant_id, content_hash, embedding_model); -- vectors are reused within a tenant

CREATE TABLE conversations (
  tenant_id uuid NOT NULL, id uuid NOT NULL, user_id uuid NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id), FOREIGN KEY (tenant_id, user_id) REFERENCES users);

CREATE TABLE messages (
  tenant_id uuid NOT NULL, id uuid NOT NULL, conversation_id uuid NOT NULL,
  role text NOT NULL CHECK (role IN ('user','assistant')), content text NOT NULL,
  sources jsonb, answered boolean, tokens_in int, tokens_out int, latency_ms int,
  question_id uuid, CHECK (question_id IS NULL OR role = 'assistant'),
  searched_as text, resolved_at timestamptz, -- story 4.2; only an unanswered one is resolved (CHECK)
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, conversation_id, id),
  FOREIGN KEY (tenant_id, conversation_id) REFERENCES conversations ON DELETE CASCADE,
  FOREIGN KEY (tenant_id, conversation_id, question_id) REFERENCES messages (tenant_id, conversation_id, id) ON DELETE CASCADE);

CREATE TABLE feedback (
  tenant_id uuid NOT NULL, message_id uuid NOT NULL, rating smallint NOT NULL CHECK (rating IN (-1,1)), comment text,
  rated_at timestamptz NOT NULL DEFAULT now(), -- story 4.3
  PRIMARY KEY (tenant_id, message_id), FOREIGN KEY (tenant_id, message_id) REFERENCES messages ON DELETE CASCADE);

CREATE TABLE tickets (
  tenant_id uuid NOT NULL, id uuid NOT NULL, message_id uuid NOT NULL,
  status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved')),
  created_at timestamptz NOT NULL DEFAULT now(), emailed_at timestamptz, -- story 4.4
  PRIMARY KEY (tenant_id, id), UNIQUE (tenant_id, message_id),
  FOREIGN KEY (tenant_id, message_id) REFERENCES messages ON DELETE CASCADE);

CREATE TABLE audit_log (
  tenant_id uuid NOT NULL REFERENCES tenants, id bigint GENERATED ALWAYS AS IDENTITY, actor text NOT NULL,
  action text NOT NULL, target text, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id));

-- Roles are created before migrations by app.repositories.bootstrap; passwords come from the environment.
-- helpdesk_admin: BYPASSRLS, not a superuser; runs migrations and owns the tables.
-- app_rw: owns nothing, cannot bypass RLS.
GRANT SELECT, INSERT, UPDATE, DELETE ON tenants, users, departments, documents, document_departments,
  document_versions, chunks, conversations, messages, feedback, tickets, audit_log TO app_rw;
REVOKE UPDATE, DELETE ON audit_log FROM app_rw;

-- Story 5.1. One row per model call and one per question: no text and no user. app_rw may only
-- add and read; row-level security as for every tenant table.
CREATE TABLE usage_log (
  tenant_id uuid NOT NULL REFERENCES tenants, id bigint GENERATED ALWAYS AS IDENTITY,
  kind text NOT NULL CHECK (kind IN ('question','search','rewrite','answer','embedding')),
  model text, tokens_in int, tokens_out int, tokens_cached int, tokens_cache_write int, latency_ms int NOT NULL,
  failed boolean NOT NULL DEFAULT false, at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, id));
REVOKE INSERT, UPDATE, DELETE ON tenants FROM app_rw;

DO $$
DECLARE t text; col text;
BEGIN
  -- Explicit list: migration bookkeeping (alembic_version) has no tenant_id.
  FOREACH t IN ARRAY ARRAY['tenants','users','departments','documents','document_departments',
    'document_versions','chunks','conversations','messages','feedback','tickets','audit_log'] LOOP
    col := CASE WHEN t = 'tenants' THEN 'id' ELSE 'tenant_id' END;
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant_isolation ON %I USING (%I = current_setting(''app.tenant_id'')::uuid) WITH CHECK (%I = current_setting(''app.tenant_id'')::uuid)', t, col, col);
  END LOOP;
END $$;
```
