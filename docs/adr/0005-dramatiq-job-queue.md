# ADR 0005: Dramatiq on Redis for background jobs
Status: Accepted | Date: 2026-12-26

## Decision
Use Dramatiq with Redis for ingestion, with 3 retries and backoff. Each job carries `tenant_id`; the worker sets tenant context before any query. Job status is stored in PostgreSQL.

## Alternatives
Celery: more features and more configuration. A PostgreSQL-based queue: one service fewer, but we would maintain more of it.

## Consequences
Jobs can run twice, so every step must be safe to repeat. Redis is not exposed outside the Compose network.

## Amendment (story 2.2, 2026-12-27)
The API enqueues jobs, and the worker queues waiting or stalled versions again, because Redis keeps no
durable copy. PostgreSQL holds the truth. To find them across tenants the worker calls `pending_versions`,
a `SECURITY DEFINER` function that returns tenant and version ids only.

## Amendment (story 2.5, 2026-12-27)
`pending_versions` also returns versions to be removed: those of deleted documents, and those replaced by a
newer current version. It still returns ids only.

## Amendment (story 3.5, 2026-12-29)
Redis also holds each user's question counts for the rate limit. Without it questions get 503, because there
would be no limit on cost. The counts are not durable: recreating Redis can reset a user's daily count.
