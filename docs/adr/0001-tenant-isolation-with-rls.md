# ADR 0001: Shared tables with row-level security
Status: Proposed | Date: 2026-12-26

## Context
Several companies share one system. A leak between them is the most serious failure.

## Decision
Shared schema. Every tenant-owned row has `tenant_id`, with forced PostgreSQL row-level security. The app role owns no tables and cannot bypass RLS. Tenant context is set per transaction. Composite foreign keys stop rows from linking across tenants.

## Alternatives
- Database per tenant: stronger isolation, more cost and operations. Kept as an option for regulated clients.
- Schema per tenant: migrations grow with tenant count.
- Application filters only: one missed filter leaks data.

## Consequences
Every transaction must set context. Leak tests run in every check. Department access is enforced in queries, not by RLS, so it needs its own tests.
