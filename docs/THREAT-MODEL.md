# Threat model
Status: Accepted | Date: 2026-12-26

Protect: tenant documents, questions and answers, sign-in tokens, API keys.
Trust boundaries: browser to API; uploaded files to workers; app to database; app to OpenAI.

| ID | Threat | Control | Test | Story |
|---|---|---|---|---|
| T1 | One tenant reads or writes another's data | Forced RLS, composite keys | Cross-tenant read, write and link tests | 1.2 |
| T2 | User sees another department's documents | Department filter before ranking, also on source viewing | HR user requests IT content | 1.4, 3.1 |
| T3 | Forged or stale token | Signature, issuer, audience, expiry checks | Bad-token tests | 1.3 |
| T4 | Malicious upload (huge, disguised, path tricks) | Type and size limits, generated file names, parser time limit | Bad-file set | 2.1, 2.3 |
| T5 | Instructions hidden in a document | Text passed as data, no tools, citation check | Injection documents | 3.5 |
| T6 | Script injection through answers or documents | Render as sanitised text, no raw HTML or remote images | Script payload tests | 3.4 |
| T7 | Sensitive data sent to OpenAI | Sample data only in development; client consent before real data | Release checklist | 5.6 |
| T8 | Secrets or personal data leaked in code or logs | Secret scan, log masking | Planted secret, log test | 0.3, 5.1 |
| T9 | Cost or service abuse | Rate limits, length limits, quotas | Over-limit tests | 3.5, 5.2 |
| T10 | Cache, queue or file access crosses tenants | Tenant in every key, path and job | Key and path tests | 2.2 |
| T11 | A user reads a colleague's conversation | Conversations are readable only by their owner | Another user of the same tenant requests the conversation | 1.4, 3.4 |

Remaining risk: prompt injection cannot be fully prevented; limiting what the model can do reduces the impact. Review this file at the end of each sprint.

T11 exception (story 4.2, accepted 2026-12-29): a tenant's administrators read unanswered questions, without names.
The text itself can identify someone or be sensitive; the chat screen says administrators may read such questions.
A rewritten follow-up is built from earlier questions and answers, so it can carry a detail from a document of a
department the administrator is not in.

T11 exception (story 4.3, accepted 2026-12-30): administrators also read rated questions and comments, without names,
and the answer only where their departments allow every cited document. The buttons say so. The question and comment
are shown whatever the departments, so either can carry a detail from a document the administrator may not read.

Quotas (story 5.2, accepted 2026-12-31): each tenant has a monthly number of questions, counted from the usage
records, and a daily number of uploads, counted from the audit log. The application cannot change a limit. They bound
cost roughly: requests under way can pass a limit, a question whose usage record could not be written is not counted,
and callers who are not signed in are still not rate limited (5.4).

Security review (story 5.4, 2027-01-01): see [SECURITY-REVIEW.md](SECURITY-REVIEW.md). Added a per-address request
limit, a minimum password length and no API documentation pages. A document that states a false rule is believed (T5).

Logs (story 5.1, accepted 2026-12-31): a database message can quote what was sent, so PostgreSQL logs no errors or
statements, the API and worker log only the kind of a database error, Keycloak logs no sign-in events (they name the
user), and the web server logs paths without their query. So failed sign-ins and database errors can no longer be
looked up in those logs. `make check` plants values and looks for them in the PostgreSQL and Keycloak logs.

Tenant setup (story 4.5, accepted 2026-12-31): `make new-tenant` holds the database role that works across tenants
and the Keycloak admin login, in a one-off container; the API and worker have neither. Its input decides who is in
which tenant, so whoever runs it is trusted. An address already in another tenant is refused. Temporary passwords are
random, shown once on the operator's screen and must be replaced at first sign-in. Keycloak now keeps its users on a
local volume.

Escalation (story 4.4, accepted 2026-12-30): a person's verified address and question leave the app by email, to
their own tenant's support address, after they are shown both and confirm. The answer is not sent. A rewritten
follow-up question can carry a detail from an earlier answer. The local inbox has no encryption or sign-in:
a real mail server needs both (5.6).
