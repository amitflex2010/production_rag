# Tracker

Status: Not started | In progress | Blocked | Done

| ID | Story | Status | Date | Commit | Notes |
|---|---|---|---|---|---|
| 0.1 | Project skeleton: backend, React app, Docker Compose | Done | 2026-12-26 | 67c62a0 | Branch story/0.1 reviewed; its commits are on main. Clean start healthy (5 services), /health 200, 1 test passes. |
| 0.2 | Quality checks | Done | 2026-12-26 | cdf09f5 | Merged by PR #1 (c7e3c4f). make check passes; planted backend and frontend type errors each fail it. |
| 0.3 | Security checks and pre-commit hooks | In progress | 2026-12-26 | fd222a3 | On branch story/0.3, awaiting review. Planted secret blocked; all scans run. make security fails on image findings in the API (Debian, no fix), Postgres, Redis and Keycloak; exceptions need approval. |
| 0.4 | Coding standards and tracker in the repository | Not started | | | |
| 0.5 | Continuous integration with GitHub Actions | Not started | | | Added 2026-12-26. |
| 1.1 | Database schema and migrations | Not started | | | |
| 1.2 | Row-level security and database roles | Not started | | | |
| 1.3 | Sign-in with Keycloak | Not started | | | |
| 1.4 | Roles and department permissions | Not started | | | |
| 1.5 | Sample policies and 50 test questions | Not started | | | |
| 2.1 | Document upload | Not started | | | |
| 2.2 | Background processing | Not started | | | |
| 2.3 | Parsing and chunking | Not started | | | |
| 2.4 | Embeddings | Not started | | | |
| 2.5 | Versions and deletion | Not started | | | |
| 3.1 | Hybrid search | Not started | | | |
| 3.2 | Reranking | Not started | | | |
| 3.3 | Cited answers and refusal | Not started | | | |
| 3.4 | Chat screen and follow-ups | Not started | | | |
| 3.5 | AI guardrails and rate limits | Not started | | | |
| 3.6 | Evaluation command | Not started | | | |
| 4.1 | Document management screen | Not started | | | |
| 4.2 | Unanswered questions screen | Not started | | | |
| 4.3 | Answer feedback | Not started | | | |
| 4.4 | Escalation by email or ticket | Not started | | | |
| 4.5 | Tenant and user setup | Not started | | | |
| 5.1 | Monitoring and cost tracking | Not started | | | |
| 5.2 | Tenant quotas | Not started | | | |
| 5.3 | Load test | Not started | | | |
| 5.4 | Security review | Not started | | | |
| 5.5 | Backup and restore | Not started | | | |
| 5.6 | Deployment and pilot | Not started | | | |

## Sprint log

(Add one entry at the end of each sprint: done, carried over, test results, decisions.)
