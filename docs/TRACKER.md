# Tracker

Status: Not started | In progress | Blocked | Done

| ID | Story | Status | Date | Commit | Notes |
|---|---|---|---|---|---|
| 0.1 | Project skeleton: backend, React app, Docker Compose | Done | 2026-12-26 | 67c62a0 | Branch story/0.1 reviewed; its commits are on main. Clean start healthy (5 services), /health 200, 1 test passes. |
| 0.2 | Quality checks | Done | 2026-12-26 | cdf09f5 | Merged by PR #1 (c7e3c4f). make check passes; planted backend and frontend type errors each fail it. |
| 0.3 | Security checks and pre-commit hooks | Done | 2026-12-26 | fd222a3, 3e7d1b5 | Merged by PR #2 (b7d69d1). Planted secret blocked; make security passes with no exceptions. Image policy: print all high/critical, fail on those with a fix. |
| 0.4 | Coding standards and tracker in the repository | Done | 2026-12-26 | 499f7b4 | Merged by PR #4 (e36bc60). |
| 0.5 | Continuous integration with GitHub Actions | Done | 2026-12-26 | 8b2d46c | Added 2026-12-26. Merged by PR #3 (43f2827). Passing run on Linux; a deliberate type error failed it and was reverted. |
| 0.6 | Secret-check hook fix (added after 3.1) | Done | 2026-12-28 | a7d6d1e, ee01d88, 9bde5f2 | Merged by PR #16 (8845c13). The hook passed secrets committed with `commit -a`, `commit <file>` or in a worktree; history scan of all 81 commits found none. |
| 0.7 | Manual CI | Done | 2026-12-30 | 11e983c | The monthly Actions limit was reached. CI is started by hand and runs on `main` only; pull requests are no longer checked automatically, so `make check` and `make security` are run locally. Merged by PR #27 (f72d7b5). |
| 1.1 | Database schema and migrations | Done | 2026-12-26 | 7eed4f7 | Merged by PR #5 (d0e8e4e). Migrations run up, down and up; tenant_id required on every table except tenants; 8 backend tests pass. Compose variables renamed to HELPDESK_POSTGRES_*. |
| 1.2 | Row-level security and database roles | Done | 2026-12-26 | 54bed0d | Merged by PR #6 (31d27fe). app_rw cannot read, change or insert another tenant's rows; queries without context fail; upgrade from a 1.1 database works; 74 backend tests pass. |
| 1.3 | Sign-in with Keycloak | Done | 2026-12-26 | ffd7432, 10f39bc | Merged by PR #7 (0cc23ab). Bad or missing tokens get 401; tenant and departments come from the token; verified against a real Keycloak; 110 backend tests pass. |
| 1.4 | Roles and department permissions | Done | 2026-12-26 | ccc9d4d, 4131e19 | Merged by PR #8 (20ce11e). Users see only their departments' documents; non-admins get 403; the API connects as app_rw with the token's tenant; 134 backend tests pass. |
| 1.5 | Sample policies and 50 test questions | Done | 2026-12-27 | db2f78e | Merged by PR #9 (24788b8). Two invented companies with HR and IT policies; 50 questions with expected answers and sources; make seed loads tenants and departments; 200 backend tests pass. |
| 2.1 | Document upload | Done | 2026-12-27 | 6ea3dc2, 34212e3 | Merged by PR #10 (ad25e61). Admins upload PDF, Word and text up to 20 MB; sign-in is checked before the file is read; files on a volume, versions queued until 2.2; make upload-samples loads the 24 policies; 242 backend tests pass. |
| 2.2 | Background processing | Done | 2026-12-27 | c6171c0, 9eca8d5 | Merged by PR #11 (9cf7d5a). A worker processes uploads; 4 attempts, then failed with a safe reason; waiting and stalled versions are queued again; ready means the file was checked, not searchable; 265 backend tests pass. |
| 2.3 | Parsing and chunking | Done | 2026-12-27 | e00ea11, 1a9699f | Merged by PR #12 (ac86a03). PDF, Word and text are parsed in a limited process and cut into chunks with heading and page; unreadable files fail at once; existing files are processed again; 320 backend tests pass. |
| 2.4 | Embeddings | Done | 2026-12-27 | c3ee200, 8743e6b | Merged by PR #13 (58ba67b). Each chunk is embedded with text-embedding-3-small; vectors are reused within a tenant; ready now means embedded and current; OpenAI problems leave files waiting instead of failing them; 352 backend tests pass; checked once against OpenAI: 174 vectors for the 24 policies, nothing sent again on reprocessing. |
| 2.5 | Versions and deletion | Done | 2026-12-27 | 09b4295, f3393ef | Merged by PR #14 (985848d). New versions switch in one step when ready; deletion is permanent; the worker removes deleted and replaced versions; 374 backend tests pass; checked once on a full stack with OpenAI: an updated policy sent one request, a deleted one was gone at once and then removed. |
| 3.1 | Hybrid search | Done | 2026-12-28 | f076485, 8761595 | Merged by PR #15 (eaf8da0). Meaning and keyword search, merged; expected section in the top 20 for 36 of 36 answerable questions and top 5 for 35; no hidden fact returned; 399 backend tests pass; upgrading from main embedded nothing again, and live search gave the same figures. |
| 3.2 | Reranking | Done | 2026-12-28 | 7d2fb75, 34efccb | No reranker added (ADR 0006): merged search already has the expected section in the top 5 for 35 of 36 (31 needed), and 34 with each asker given both departments. The quality test and make eval-search now fail below 85%. 404 backend tests pass. Merged by PR #17 (da57076). |
| 3.3 | Cited answers and refusal | Done | 2026-12-28 | d6937ed | POST /questions answers from the best 12 passages with sources, or "I don't know". One live run on a throwaway stack: all 36 answerable questions answered and citing the expected section; all 14 others refused; no hidden fact in an answer; median 1.4 s, 95th percentile 1.9 s. 442 backend tests pass. Merged by PR #18 (9824c94). |
| 3.4a | Chat screen | Done | 2026-12-28 | e878c16, 1967c63, f7bc278 | 3.4 was split in two. Browser sign-in (PKCE), streamed answers, sources open. 457 backend and 14 frontend tests pass. Checked once in a browser on a throwaway stack: sign-in, cited answer, refusal of an IT question for an HR user, source opens, token renewed after 5 minutes, sign-out; HR got 404 for an IT document. Merged by PR #19 (c47c42d). |
| 3.4b | Follow-ups and saved conversations | Done | 2026-12-28 | e16b8f0 | Saved chats readable only by their owner; follow-ups rewritten into standalone questions; a saved answer is hidden once its sources may not be seen; `users.email` optional. 481 backend and 23 frontend tests pass. Checked live on a throwaway stack with six HR policies, three follow-ups each asked in a chat and cold: in the chat all three cited the expected section; cold, the notice-period question drifted to resignation and "And during it?" got "I don't know" (the third, buying extra leave, was answered either way). Checked in a browser on the same throwaway stack: follow-up, new chat, reopening and continuing, a reopened source opens with no section marked, saved answers hidden after their policy was deleted, another user of the tenant sees no chats, earlier chats still listed after Keycloak was recreated. Merged by PR #20 (7aa05b7). |
| 3.5 | AI guardrails and rate limits | Done | 2026-12-29 | 03b4aaa | 10 questions a minute and 200 a day per user (429); request bodies capped at 16 KB except uploads. 510 backend and 25 frontend tests pass. One live run of `make check-injection`: 7 planted documents and 1 planted earlier answer, 5 runs each with and without the planted text, all 80 correct; prompts unchanged. Limit and cap checked through the web server on a throwaway stack. Merged by PR #21 (a6bcda5). |
| 3.6 | Evaluation command | Done | 2026-12-29 | 893c077 | `make eval-answers` scores the 50 sample questions: the fact and the expected section, at least 29 of 36, at least 12 of 14 refused, no hidden fact. One live run on a throwaway stack: 36 of 36, 14 of 14, none hidden, three also citing other sections; median 1.5 s, 95th percentile 3.1 s. 543 backend and 25 frontend tests pass. Merged by PR #22 (80a0f17). |
| 4.1 | Document management screen | Done | 2026-12-29 | 9cd7c29, b557dd1 | Admin screen for upload, departments, replace, status and delete; each change recorded in `audit_log` with the sign-in id. 551 backend and 44 frontend tests pass. Through the web server: 20 MB uploads, more gets 413, signed out gets 401. In a browser as an admin, with one sample policy: upload to ready, a textless replacement fails and keeps the old file, departments changed, deleted; all four logged; an employee sign-in was not checked there. Merged by PR #23 (50cbbee). |
| 4.2 | Unanswered questions screen | Done | 2026-12-29 | 7a9e351, b3894f8, 1c2acba | Admin screen of unanswered questions without names, mark resolved (audited), migration 0010. 560 backend and 51 frontend tests, code and dependency scans pass. In a browser as an admin, with made-up questions put straight into the database (nothing sent to OpenAI): own tenant only, resolved and logged. Merged by PR #24 (9554e00). |
| 4.3 | Answer feedback | Done | 2026-12-30 | ea73d3b, 5a391dd | Helpful / Not helpful with a comment on own answers; admin Ratings screen, migration 0011. 578 backend and 62 frontend tests, code and dependency scans pass. In a browser as an admin, with made-up data put straight into the database (nothing sent to OpenAI): rated and commented on an answer, saw it listed, and saw another answer's text withheld. Merged by PR #25 (ee18f6c). |
| 4.4 | Escalation by email or ticket | Done | 2026-12-30 | e276f6d | Ticket per answer after a preview, emailed by the worker to a per-tenant support address; local inbox (Mailpit); migration 0012. 600 backend and 69 frontend tests, code, dependency and Mailpit image scans pass. Live, with a made-up chat and no OpenAI key: preview, send, email in the inbox; with the inbox stopped the worker retried and delivered once it was back; no address in its log. Merged by PR #26 (d13e279). CI did not run for the merge (Actions limit); `make security` passed locally on the same code on 2026-12-30, with unfixed image findings unchanged (API 53, Postgres 86 with 1 critical, Keycloak 1). |
| 4.5 | Tenant and user setup | Done | 2026-12-31 | a5058b1, f92b99a | `make new-tenant FILE=...` creates a tenant, departments, support address and Keycloak users with temporary passwords; safe to repeat. Keycloak now has a volume. Last full `make check`: 620 backend tests passed and 1 failed, a timing test of the background worker (`test_a_real_worker_waits_for_openai_and_then_finishes`, untouched by this story) on a run that took 15 minutes instead of 6; it passed on the earlier run of 618. Lint and types passed. `make scan-code` passed; `make security` passed before the last small fix. Run once from PowerShell on a throwaway stack; the new user's password still worked after Keycloak was recreated. Merged by PR #28 (ee1809d). On story/5.1, which includes this code, 642 backend and 69 frontend tests passed (2026-12-31). |
| 4.5 | Tenant and user setup | Not started | | | |
| 5.1 | Monitoring and cost tracking | Done | 2026-12-31 | a342143 | Each model call and question is recorded per tenant; `make usage` shows latency, tokens and estimated cost. Service logs no longer quote values. Lint, types, 642 backend tests, the log check and 69 frontend tests passed, the frontend in a second run alone (6 tests timed out on the slow machine inside `make check`); `make scan-code` 0 findings. Then cache-write pricing was added: lint, types and the usage, migration, isolation and answer-model tests passed. `make usage` run from PowerShell on a throwaway stack with made-up rows; no planted value in that stack's logs. Merged by PR #29 (0bcebef). Token counts checked after merging with one real question: 1,037 in, 54 out, $0.0002, 7.2 s wait. |
| 5.2 | Tenant quotas | Done | 2026-12-31 | ef407ed | 5,000 questions a month and 100 uploads a day per tenant; `make quota` shows use and changes one tenant's limits. Migration 0014. Lint and types passed; 661 of 662 backend tests passed in one run (20 minutes on a loaded machine), and the one that timed out passed alone; 71 frontend tests passed; `make scan-code` 0 findings; `make quota` run from PowerShell on a throwaway database. The last `make check` stopped before the tests: the test Keycloak did not become healthy with the other stacks running. Merged by PR #30 (d89b403). |
| 5.3 | Load test | Done | 2026-12-31 | f4dd738 | With the other containers stopped, `make check` passed in one run (675 backend, 71 web tests). Load test (one run of 22 s on the development computer): 200 questions, 20 at once, 99.5% within 8 s, no failures, none unanswered; 95th percentile 4.6 s first questions, 4.7 s follow-ups; slowest 13.3 s (a search call took 10.9 s). Cost about $0.03. Then fixed: search timing out for a large tenant (below), and `make load-test` now counts "I don't know" to a new question as a miss. Second run on a freshly restarted app: 100% within 8 s, none failed or unanswered, 95th percentile 7.4 s first questions and 5.8 s follow-ups. `make check` passed in one run (679 backend, 71 web), including 5.2; `make scan-code` 0 findings. Merged by PR #31 (d6408ce). |
| 5.4 | Security review | Done | 2027-01-01 | dadd101 | Report in docs/SECURITY-REVIEW.md. No open high finding by the agreed rule; unfixed image findings accepted with reasons, and the libxml2 copy inside `lxml` checked by hand. API documentation pages off, 30 API requests a second per address, 12-character passwords. `make check` passed in one run (687 backend, 71 web); `make scan-code` 0 findings; dependency and image scans ran before these changes. Merged by PR #32 (62e9c34). |
| 5.5 | Backup and restore | In progress | 2027-01-01 | d0e27db | `make backup`, `make restore` and `make test-restore`. Backups are local and not encrypted; scheduling, encryption, off-machine copies and retention are left to 5.6. `make test-restore` passed, as did the 50 sample questions on a restored copy (36 of 36 and 14 of 14); `make check` passed (687 backend, 81 web) and `make scan-code` found nothing. On branch story/5.5. |
| 5.6 | Deployment and pilot | Not started | | | Deferred on 2027-01-01 in favour of 5.7. |
| 5.7 | UI refresh | Done | 2027-01-01 | 4fbffb1 | Sidebar with chats and admin pages, cited source beside the answer, question box fixed at the bottom; no new packages. Viewed in a browser with made-up data; I have not checked it against the running app. `make check` passed in one run (687 backend, 81 web). Merged by PR #33 (22d3eb5). |

## Sprint log

(Add one entry at the end of each sprint: done, carried over, test results, decisions.)

### Sprint 0: Guardrails (2026-12-26)

**Done:** 0.1, 0.2, 0.3 and 0.5 (0.5 was added during the sprint). 0.4 merged by PR #4; Sprint 0 is complete.

**Carried over:** nothing.

**Test results:** 1 backend and 1 frontend test pass. `make check` and `make security` pass locally and in GitHub Actions. A planted secret is refused at commit; a deliberate type error failed CI. The full stack starts healthy from empty volumes (last run during 0.3). Database persistence across a restart was confirmed later, during 1.1.

**Decisions made**
- Image scans fail only on high or critical findings that have a fix.
- Node 26, TypeScript 6.0.3 (lint tooling does not support 7 yet), web served by nginx mainline.
- Redis and Postgres are local images with OS updates; `gosu` is rebuilt with a current Go.
- Review by pull request.

**Open**
- Unfixed image findings at the 0.3 scan: API 53, Postgres 86 (1 critical), Keycloak 1.
- The repository is public.
- `main` has no branch protection, so a failing check does not block a merge.

**Needed before Sprint 1** (all accepted 2026-12-26)
1. ADRs 0001-0005, threat model and data model are still "Proposed". Accept them, with the changes below.
2. Row-level security (1.1, 1.2): use an explicit table list, so `alembic_version` is left out; add a test that every tenant table has forced RLS and a policy.
3. Privileged access (1.2): a separate role that bypasses RLS, used only by migrations, tenant setup and backups, never by the API or worker.
4. Conversations (1.4): only their owner can read them; add this to the threat model with a test.
5. Departments (1.4): a document with no department is visible to nobody in answers; admins manage all documents but get answers from their own departments only.
6. Deletion (2.5): deleting a document also removes its files and chunks; saved sources keep only the id and title.
7. Missing storage: add the question-to-answer link in 1.1; add the rest (resolved questions, quotas, embedding cost, upload details) in the stories that need it.
8. Streaming (3.4): check citations before showing the answer, then stream it to the screen.
9. Reranker speed (5.3): measure it in 3.2, before the load test depends on it. Not needed: no reranker (ADR 0006).

### Sprint 1: Foundation (2026-12-27)

**Done:** 1.1 to 1.5 are merged (PRs #5 to #9); Sprint 1 is complete.

**Carried over:** nothing.

**Test results:** 200 backend and 1 frontend test pass; `make check` and `make security` pass. A real Keycloak sign-in reaches only that user's tenant and departments. `make seed` was run twice on an empty stack.

**Decisions made**
- The API connects as `app_rw` and takes the tenant only from the verified token.
- Department access is one shared query filter (`visible_to`); row-level security covers tenants only.
- Sample policies are text files; they enter the database through upload (2.1), not through `make seed`.

**Decided at the review**
- 4.1 records each admin action in `audit_log` (no story wrote to it before).

**Open, for later stories**
- Meaning search alone does better than the merged ranking in the top 5 (36 against 35 of 36); check this in 3.2. Checked: kept merged; a gap this small is noise on this question set.
- The 3.2 target (85% in the top 5, 31 of 36) is already met without a reranker; decide in 3.2 whether to add one. Decided: none for now (ADR 0006).
- Search has no endpoint yet. The API will need the OpenAI key and a shorter timeout than the worker (3.3). Done in 3.3.
- Under row-level security PostgreSQL does not use the keyword index for `app_rw` (checked with EXPLAIN); measure in 5.3. Measured: at 30,000 made-up passages in one tenant, median 35 to 65 ms.
- A filtered vector search stops after pgvector's default 20,000 rows scanned; measure in 5.3. Not reached: at 30,000 passages the vector index is not used, so the search is exact (about 250 ms) and grows with the number of passages.
- **Bug (found and fixed in 5.3):** for a tenant with 30,000 passages, a search on a reused connection takes about 6 s once PostgreSQL switches to a generic plan for the prepared statement, and the 5 s limit turns it into a 503 (6 of 36 searches). With preparation off, now set on the app's connections: 36 of 36 succeed, median about 220 ms.
- Word parsing skips unaccepted tracked insertions and content controls (checked); text boxes and footnotes are probably skipped too (not checked). PDF headings are a best guess.
- Admin uploads are not rate limited, nor are callers who are not signed in (5.2, 5.4). Uploads: a daily quota since 5.2. Callers not signed in: a per-address limit since 5.4. Attacks written as ordinary policy text: tested in 5.4; a stated false rule is believed.
- Nothing creates `users` rows from sign-ins yet; needed by 3.4. Done in 3.4b, on the first saved question; no email is stored.
- Saved chats cannot be deleted and are kept for ever: decide retention before real data (5.6).
- While OpenAI is unavailable every waiting file is parsed again each minute, and nothing alerts anyone (5.1).
- Deleting and replacing documents must be in the audit log (4.1). Done in 4.1.
- A batch already on its way to OpenAI when a document is deleted cannot be recalled.
- A version whose file can never be deleted is retried each minute with only a log warning (5.1).
- Empty folders stay on the documents volume after removal.
- Embedding cost is not recorded yet (5.1). Done in 5.1.
- JSON request bodies are read before the sign-in check, so `PUT /admin/documents/{id}/departments` accepts any size from anyone; limit it in 3.5. `POST /questions` (3.3) is the same. Done in 3.5: 16 KB.
- The web server limits request bodies to 1 MB (nginx default): 4.1 must raise it for uploads through the web app. Done in 4.1.
- No browser sign-in yet (3.4). Done in 3.4a. `/docs` and `/openapi.json` are open (settle by 5.4). Off since 5.4.
- PostgreSQL error messages can still quote a value; log masking is 5.1. Done in 5.1.
- The development sign-in client and sample users must never be deployed (5.6).
- Unfixed image findings are unchanged since Sprint 0: API 53, Postgres 86 (1 critical), Keycloak 1.
- `main` has no branch protection.
- Only the seed file sets a tenant's support address: 4.5's tenant command must set it. Done in 4.5.
- Tenants and users cannot be edited or removed; do this before real data (5.6).
- Tests that start a real worker allow 30 s and fail when the machine is short of memory (both stacks running). Frontend tests allow 5 s and 6 timed out the same way; `make check` is the only gate while CI is manual.
- No alerts for waiting files or versions that cannot be deleted, and no usage screen for tenant administrators.
- Before real data: mail needs encryption and sign-in, and stored email addresses a retention rule (5.6).

**Threat model review:** no new threats or changes proposed. T1 to T3 are tested; T11 is tested at the query only until 3.4.

### Sprint 2: Ingestion (2026-12-27)

**Done:** 2.1 to 2.4 are merged (PRs #10 to #13). 2.5 merged by PR #14; Sprint 2 is complete.

**Carried over:** nothing.

**Test results:** 374 backend and 1 frontend test pass; `make check` and `make security` pass (unfixed image
findings unchanged). On a throwaway stack, upgrading removed nothing and sent nothing to OpenAI; a new version
of one policy sent one request and replaced the old one; a deleted policy gave 404 at once and its file, version
and chunks were removed.

**Decisions made**
- A problem with OpenAI leaves files waiting; only a problem with the file fails it.
- Embeddings are reused only within a tenant.
- Deletion is permanent, and replaced versions are removed: no history or rollback.
- `pending_versions` also returns removable versions (data model and ADR 0005 updated).

**Threat model review:** no new threats or changes proposed. T1, T3, T4 and T10 are tested; T2 and T11 are
tested at the query only until search and conversations exist (3.1, 3.4). T7 matters now that every upload
is sent to OpenAI: sample data only until the release checklist (5.6).

### Sprint 3: Answering (2026-12-29)

**Done:** 3.1 to 3.5 are merged (PRs #15 and #17 to #21), with the secret-check hook fix 0.6 (PR #16). 3.4 was
split into 3.4a and 3.4b. 3.6 merged by PR #22; Sprint 3 is complete.

**Carried over:** nothing.

**Test results:** 543 backend and 25 frontend tests pass. One live run of `make eval-answers` on the sample data:
36 of 36 answerable questions correct with the right source (80% needed), 14 of 14 refused, no hidden fact;
median 1.5 s, 95th percentile 3.1 s, one question at a time. Image scans passed in CI on PR #21.

**Decisions made**
- No reranker for now (ADR 0006).
- An answer is shown only if it cites a passage that was sent; it is checked before any of it is streamed.
- Follow-ups are rewritten into standalone questions; the answer model never sees the chat history.
- Saved answers are hidden once their owner may no longer see a cited document. `users.email` is optional.
- 10 questions a minute and 200 a day per user; questions are refused if Redis cannot count them.
- Correctness is the key fact plus the expected section, matched by a fixed rule, with no model as judge.

**Threat model review:** no new threats or changes proposed. T2, T6 and T11 are now tested at the endpoints, and
T5 by structural tests and one live run of `make check-injection`, which does not cover false statements written
as policy. T9 is partly covered: question limits and request sizes, but no tenant quotas (5.2), and uploads and
signed-out callers are not limited.

**Open:** saved chats are kept for ever and cannot be deleted (5.6); search speed under row-level security is
unmeasured (5.3); the web server's 1 MB limit blocks large uploads through the web app (4.1); `main` has no
branch protection.

### Sprint 4: Product features (2026-12-31)

**Done:** 4.1 to 4.4 are merged (PRs #23 to #26), with manual CI 0.7 (PR #27). 4.5 is built and awaits review on
story/4.5; merging it completes Sprint 4.

**Carried over:** nothing.

**Test results:** 620 of 621 backend tests passed on the last full run; the other is a worker timing test that
passed on the run before (see 4.5). Frontend tests (69) last ran on the earlier run. Unfixed image findings: API 54, Postgres 87 (1 critical), Keycloak 1; API and Postgres each gained one since the 4.4 scan.

**Decisions made**
- Administrators read unanswered and rated questions without names (two exceptions to T11).
- A ticket email holds the question and the user's verified address, not the answer.
- CI is started by hand, on `main` only: run `make check` and `make security` before merging.
- Tenants and users are added by an operator command, which only adds; Keycloak keeps them in a volume.

**Threat model review:** the changes are recorded in the threat model (the two T11 exceptions, escalation email,
tenant setup); no further change proposed. A tenant made by the command is tested to see none of another's documents.

**Open:** stored email addresses and saved chats are kept for ever; mail has no encryption or sign-in; tenants and
users cannot be edited or removed (all 5.6); `main` has no branch protection.

