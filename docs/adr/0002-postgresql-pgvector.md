# ADR 0002: PostgreSQL with pgvector for search
Status: Accepted | Date: 2026-12-26

## Decision
Keep application data, vectors (pgvector 0.8+) and full-text search in one PostgreSQL database.

## Alternatives
A dedicated vector database (Qdrant, Weaviate, Pinecone): more search features, but a second store to secure per tenant and keep in sync.

## Consequences
One place for isolation and backups. Filtered HNSW search can miss results, so measure recall per tenant and use iterative index scans. Revisit if recall or latency targets fail.
