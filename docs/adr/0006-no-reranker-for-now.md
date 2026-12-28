# ADR 0006: No reranker for now
Status: Accepted | Date: 2026-12-28

## Context
ADR 0003 includes an open-source reranker run locally, for story 3.2: the expected section in the top 5 for 85% of
answerable questions. Merged search from story 3.1 already meets that without one.

| Sections searched per question | Merged, top 5 | Meaning only, top 5 |
|---|---|---|
| About 44 (the quality test) | 35 of 36 | 36 of 36 |
| About 87 (measured once, each asker given both departments) | 34 of 36 | 36 of 36 |

## Decision
Do not add a reranker. This replaces the reranker part of ADR 0003; the rest of ADR 0003 stands. The quality test
and `make eval-search` fail if the top 5 falls below 85%.

## Alternatives
A local reranker behind our own interface. Expected, not measured: a new dependency and model download, a larger
image to scan, a timeout with a fallback, and time on every answer. These questions could show no benefit.

## Consequences
Nothing new to run or keep up to date. The evidence is weak: the document set is small and the questions were
written together with the policies, so this does not show that real documents will never need a reranker.

Revisit if story 3.6 misses its accuracy target because the right passage was not among the
passages sent to the answer model, or if real pilot
documents miss the top 5 target.
