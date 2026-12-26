# ADR 0005: Dramatiq on Redis for background jobs
Status: Accepted | Date: 2026-12-26

## Decision
Use Dramatiq with Redis for ingestion, with 3 retries and backoff. Each job carries `tenant_id`; the worker sets tenant context before any query. Job status is stored in PostgreSQL.

## Alternatives
Celery: more features and more configuration. A PostgreSQL-based queue: one service fewer, but we would maintain more of it.

## Consequences
Jobs can run twice, so every step must be safe to repeat. Only the API may enqueue jobs; Redis is not exposed outside the Compose network.
