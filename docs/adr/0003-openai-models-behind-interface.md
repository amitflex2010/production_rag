# ADR 0003: OpenAI models behind our own interface
Status: Accepted | Date: 2026-12-26
The reranker is not being built: see ADR 0006.

## Decision
GPT-6 Luna for answers, text-embedding-3-small (1,536 dimensions) for embeddings, an open-source reranker run locally. All are called through our own interfaces; model names are configuration.

## Alternatives
Self-hosted LLM and embeddings: no data leaves the machine, but needs stronger hardware.

## Consequences
Questions and document text are sent to OpenAI: sample data only until a client agrees to this. Changing the embedding model means re-embedding everything, so each chunk records its model. If accuracy is below 80%, evaluate GPT-6.1 Terra.
