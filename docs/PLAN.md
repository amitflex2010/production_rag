# Sprint plan: internal helpdesk assistant

## Architecture
One FastAPI service; a question path and background ingestion workers; PostgreSQL + pgvector with row-level security; Redis queue; files behind a storage interface; React front end.
- Models: OpenAI GPT-6 Luna for answers, text-embedding-3-small (1,536 dimensions); no reranker for now (ADR 0006).
- Sign-in: OIDC, Keycloak locally.
- Development runs on Docker Compose with no cloud. OpenAI is the only hosted service, so use sample data only.
- Every table except tenants has tenant_id. The app role does not own tables or bypass RLS. Set context per transaction with set_config('app.tenant_id', <id>, true).
- Tenant and department come only from the verified token (or the job record for workers). Department filters apply before ranking.

## Sprint 0: Guardrails (3-5 days)

### 0.1 Project skeleton: backend, React app, Docker Compose
Acceptance: One command starts PostgreSQL, Redis, Keycloak and the app; health check returns 200

### 0.2 Quality checks
Acceptance: `make check` runs linting, type checks and tests; a type error fails it

### 0.3 Security checks and pre-commit hooks
Acceptance: A planted secret is blocked at commit; dependency, code and image scans run

### 0.4 Coding standards and tracker in the repository
Acceptance: CLAUDE.md, tracker and decision record template are committed

### 0.5 Continuous integration with GitHub Actions
Acceptance: A pull request to main runs `make check` and `make security`, and a failure shows on the pull request

### 0.7 Manual CI (added 2026-12-30, replaces the trigger in 0.5)
Acceptance: CI runs only when started by hand, and only on main; no push or pull request starts it

### 0.6 Secret-check hook fix (added after 3.1)
Acceptance: A secret is blocked when staged, with `commit -a`, with `commit <file>` and in a worktree; a scan that receives no files blocks the commit

## Sprint 1: Foundation (weeks 1-2)

### 1.1 Database schema and migrations
Acceptance: Migrations run up and down; every table except tenants has tenant_id

### 1.2 Row-level security and database roles
Acceptance: Tenant A cannot read or write tenant B; a query without tenant context fails

### 1.3 Sign-in with Keycloak
Acceptance: Missing, expired or forged tokens get 401; tenant and department come from the token

### 1.4 Roles and department permissions
Acceptance: HR users cannot see IT documents; non-admins get 403 on admin actions

### 1.5 Sample policies and 50 test questions
Acceptance: Two tenants with HR and IT policies; each question has an expected answer and source; unanswerable and cross-tenant cases included

## Sprint 2: Ingestion (weeks 3-4)

### 2.1 Document upload
Acceptance: PDF, Word and text accepted; other types and files over 20 MB rejected

### 2.2 Background processing
Acceptance: Upload returns at once; a failed job retries 3 times, then shows the reason

### 2.3 Parsing and chunking
Acceptance: Chunks keep heading and page; a file with no text is marked failed

### 2.4 Embeddings
Acceptance: 1,536-dimension vectors stored; unchanged chunks are not embedded again

### 2.5 Versions and deletion
Acceptance: A new version replaces the old in one step; deleted documents are never returned

## Sprint 3: Answers (weeks 5-6)

### 3.1 Hybrid search
Acceptance: Only permitted chunks returned; expected source in the top 20 for 90% of answerable questions

### 3.2 Reranking
Acceptance: Expected source in the top 5 for 85% of answerable questions

### 3.3 Cited answers and refusal
Acceptance: Every answer cites retrieved passages; unsupported questions get "I don't know"

### 3.4a Chat screen (3.4 split in two, 2026-12-28)
Acceptance: A user signs in from the browser; answers stream; sources open

### 3.4b Follow-ups and saved conversations
Acceptance: Follow-up questions work; a conversation is readable only by its owner

### 3.5 AI guardrails and rate limits
Acceptance: Planted instructions in documents are ignored; excess requests get 429

### 3.6 Evaluation command
Acceptance: One command reports accuracy; at least 80% correct with the right source

## Sprint 4: Admin and escalation (weeks 7-8)

### 4.1 Document management screen
Acceptance: Admin uploads, assigns departments, sees status and deletes; each admin action is recorded in the audit log with who and when

### 4.2 Unanswered questions screen
Acceptance: Admin sees only their tenant's questions and can mark them resolved

### 4.3 Answer feedback
Acceptance: Users rate answers; admin can filter poor ratings

### 4.4 Escalation by email or ticket
Acceptance: A ticket holds question and user; the email reaches a local test inbox

### 4.5 Tenant and user setup
Acceptance: A new tenant is created with one command and no code change

## Sprint 5: Hardening and pilot (weeks 9-10)

### 5.1 Monitoring and cost tracking
Acceptance: Latency, tokens and cost visible per tenant

### 5.2 Tenant quotas
Acceptance: A tenant over quota is refused with a clear message; others are unaffected

### 5.3 Load test
Acceptance: 20 concurrent users, 95% of answers within 8 seconds

### 5.4 Security review
Acceptance: Leak, injection and dependency tests show no open high-severity findings

### 5.5 Backup and restore
Acceptance: A backup restores into an empty environment and tests pass

### 5.6 Deployment and pilot
Acceptance: Cloud provider chosen, system deployed, 10-20 users active

### 5.7 UI refresh
Done before 5.5 and 5.6, which are deferred and still required before real data.
Acceptance: Every screen follows the approved layout (sidebar, source beside the answer, question box at the
bottom), works at phone and desktop widths and by keyboard, and the existing tests pass unweakened
