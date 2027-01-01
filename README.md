# Internal helpdesk assistant

Project documents are in `docs/`. Use sample data only.

## Run locally

Needs Docker with Compose.

1. Once: copy `.env.example` to `.env` and fill in every value. `HELPDESK_OPENAI_API_KEY` may stay empty:
   the stack starts, and uploads wait until a key is set.
   Variables already set in your shell take priority over `.env`.
2. Start everything: `docker compose up --build --wait`
3. Open http://127.0.0.1:3000 and sign in as a sample user. Use `127.0.0.1`, not `localhost`: sign-in only returns
   to that address. The sample policies are loaded with `make upload-samples`.

Keycloak keeps its users and settings in a volume. It reads the realm file, `HELPDESK_SAMPLE_USER_PASSWORD` and the
`KEYCLOAK_ADMIN_*` login only while that volume is empty, so later changes to them are not applied. To start it again:
`docker compose down`, `docker volume rm helpdesk_keycloak-data`, then `docker compose up --build --wait`. This also
removes every user added with `make new-tenant`.

Passwords need at least 12 characters. That includes `HELPDESK_SAMPLE_USER_PASSWORD`: with a shorter one, Keycloak
does not start on an empty volume. A volume made before this rule keeps its old settings; to add the rule, open the
Keycloak admin console at http://127.0.0.1:8080, choose the `helpdesk` realm, then Authentication, Policies, Password
policy, add Minimum length 12 and save.

The web server takes up to 30 API requests a second from one network address, with bursts of 60; beyond that the
reply is 429. `make check` tests this.

| Service | Address |
|---|---|
| Web | http://127.0.0.1:3000 |
| API health | http://127.0.0.1:8000/health |
| Keycloak | http://127.0.0.1:8080 |
| PostgreSQL | 127.0.0.1:5432 |
| Redis | not published |

On start, `bootstrap` creates the database roles and `migrate` applies migrations. The API role (`app_rw`)
is limited by row-level security; set the tenant with `tenant_transaction`. Backend tests use their own throwaway database
(`compose.test.yaml`), so they never touch your data.

Sample users (development realm, `docker/keycloak/helpdesk-realm.json`): `hr.user@tenant-a.example`,
`it.admin@tenant-a.example`, `hr.user@tenant-b.example` and `it.admin@tenant-b.example`, all with `HELPDESK_SAMPLE_USER_PASSWORD`.
`GET /me` with a bearer token shows the identity the API reads from it.

| Endpoint | Who | What |
|---|---|---|
| `GET /documents`, `GET /documents/{id}` | any signed-in user | documents of their own departments only |
| `GET /admin/documents` | admin | all of the tenant's documents |
| `PUT /admin/documents/{id}/departments` | admin | assign departments |
| `POST /admin/documents` | admin | upload a file (form fields `file`, `title`, `departments`) |
| `POST /admin/documents/{id}/versions` | admin | upload a new version (form field `file` only) |
| `DELETE /admin/documents/{id}` | admin | delete a document; there is no undo |

Uploads accept PDF, Word (`.docx`, no macros) and text (`.txt`, `.md`) up to 20 MB. Files are kept on the
`documents-data` volume and marked `queued`. The `worker` service processes them; `GET /admin/documents`
shows `status` and the reason for a failure. Processing extracts the text and cuts it into chunks, keeping
the heading (and, for PDFs, the page). Each chunk is then embedded by OpenAI; identical text the same company
already has is not sent again. A version is `ready`, and the document's current one, once every chunk has a
vector. A file with no text, a password or damage fails at once; other errors are tried 4 times. Scanned PDFs
are not supported.

**The text of every uploaded file is sent to OpenAI: use sample data only.** If OpenAI cannot be used (no key,
a rejected key, no quota, an outage), files stay `queued` with the reason and are tried again every minute or so.
After changing the key, run `docker compose up -d worker`.

A new version replaces the old one in one step once it is `ready`; until then, and if it fails, the old one
stays in use (`in_use` in `GET /admin/documents`; `status` describes the latest upload). A deleted document
disappears at once. The worker then removes the files and text of deleted and replaced versions, normally
within a minute or two; only a deleted document's id and title remain. A batch already on its way to OpenAI
cannot be recalled. There is no version history.

The worker also looks for waiting versions every minute, so a restart of Redis loses nothing. A version
whose worker died is taken up again after 10 minutes.

## Search

Search combines meaning (vectors) and keywords over the current versions of the documents the asker's
departments may see. There is no reranker
(`docs/adr/0006-no-reranker-for-now.md`). The expected section must be in the top 20 for 90% of answerable questions
and in the top 5 for 85%.

- `make eval-search` measures it on 45 of the 50 sample questions (not the 5 unanswerable ones), after `make upload-samples`. It sends the
  questions to OpenAI.
- `make check` tests the same targets without a key, using vectors recorded in
  `backend/tests/fixtures/sample_vectors.bin`. Run `make record-vectors` after changing the samples or the
  chunking.

## Questions

`POST /questions` with `{"question": "..."}` answers any signed-in user from their departments' documents, and lists the
documents, headings and pages it used. If the passages do not state the answer, it says "I don't know".

- The best 12 passages of the search go to the answer model (`gpt-6-luna`) as data. It gets no tools, and
  OpenAI is asked not to store the response.
- An answer that cites nothing, or a passage that was not sent, is replaced by "I don't know". This proves a cited
  passage was retrieved, not that it supports the answer.
- If OpenAI cannot be used, the reply is an error (503), not "I don't know".
- The API needs `HELPDESK_OPENAI_API_KEY`. Every question costs money.

## Limits and planted instructions

- Each user may ask 10 questions a minute and 200 a day, counted together for both question endpoints and whether or
  not they succeed. Beyond that the reply is 429 with `Retry-After`. Change the numbers with
  `HELPDESK_QUESTIONS_PER_MINUTE` and `HELPDESK_QUESTIONS_PER_DAY`. If Redis cannot count, questions get 503.
- Request bodies over 16 KB get 413, before sign-in is checked. The two upload routes keep their 20 MB limit.
- `make check-injection` measures what instructions planted in documents do to the live answer model, using the
  invented cases in `backend/attacks`. It sends them to OpenAI. Run it after changing the model or the prompts.
- Passing it does not prove safety. A model that obeyed a planted instruction and cited that passage would pass the
  citation check, and a false statement written as ordinary policy is simply the document's content.

## Company quotas

- Each company may ask 5,000 questions a calendar month and upload 100 files or new versions a day, in UTC. Beyond
  that the reply is 429 with a message saying when it resets. Other companies are not affected. Reading documents and
  saved chats still works, and files already accepted are still processed.
- `make quota` shows each company's use. `make quota TENANT="Acme Ltd" QUESTIONS=20000 UPLOADS=default` changes one
  company's limits; `default` goes back to the standard one, and 0 allows none.
- The standard limits come from `HELPDESK_QUOTA_QUESTIONS_PER_MONTH` and `HELPDESK_QUOTA_UPLOADS_PER_DAY`.
- Requests already under way can take a company slightly past its limit. A question that failed after reaching
  OpenAI counts.

## Managing documents

Administrators see a Documents screen in the web app: upload a file with a title and departments, see its status,
change its departments, replace the file, or delete it. Uploaded text is sent to OpenAI, so use sample data only.

- A document with no department is used in nobody's answers.
- Deleting is permanent, and hides saved answers that cite the document.
- Each upload, replacement, department change and deletion is written to `audit_log` in the same transaction, with
  the time and the sign-in id of the administrator (look the id up in Keycloak). The log does not record which
  departments were chosen, or refused attempts, and there is no screen for reading it.

## Unanswered questions

Administrators also see the saved questions the assistant could not answer, newest 100, and can mark them resolved
(written to `audit_log`). They see all departments' questions in their tenant, with the date but no name. A follow-up
is shown as the full question it was searched as; ones saved before story 4.2 show what was typed.

## Rating answers

Users can rate their own answers Helpful or Not helpful, with an optional comment on a poor one. Administrators see
the newest 100 ratings in their tenant, poor ones unless they ask for all, without names. The answer text is shown
only if the administrator's departments allow every document it cites.

## Asking a person

On any of their own answers a user can choose "Ask a person". They are shown what will be sent, their email address
and the question (not the answer), and to which address. On confirming, a ticket is saved and the worker emails it,
retrying until it goes. Each tenant has its own support address: run `make seed` once to give the sample tenants
theirs. Locally every email is caught by a test inbox at http://127.0.0.1:8025 and none is delivered.

## Backup and restore

    make backup                            # writes backups/<time>
    make restore FROM=backups/<time>       # into an empty app only

A backup holds the database, the uploaded files and the sign-in accounts. It stops the app while copying, then starts
what was running again (the database stays running). **It is not encrypted** and holds chats, email addresses and documents: `backups/` is ignored
by git, but keep it as private as the data. Your `.env` is not included, so keep a copy somewhere safe. The database
passwords come from the `.env` used to restore; the Keycloak admin login and users' passwords come from the backup.
Queued work is not backed up: the worker queues unfinished uploads and unsent tickets again.

`restore` refuses a damaged backup, and an app that already holds data. To restore over your own app, first run
`make restore` on it as it is: it must refuse because the app holds data, not because the backup is damaged. Only
then delete its data with `docker compose --profile tools down -v`, which cannot be undone. Restoring an old backup brings back
whatever was deleted since, including removed users, and may send ticket emails again.

Restore with the same code as made the backup, or newer; `info.txt` in the backup records the commit. If a restore
fails partway, the app counts as holding data: delete it with `docker compose --profile tools down -v` and try again.

`make test-restore` checks all this on a temporary app of its own, beside yours. It sends sample data to OpenAI.

## Adding a tenant

Copy `backend/samples/new-tenant.example.json` to `tenants/<name>.json` (that folder is never committed), fill it in,
then, with the stack running:

    make new-tenant FILE=tenants/<name>.json

It creates the organisation, its departments and support address, and its users in Keycloak. Each new user gets a
temporary password, printed once, which they replace at first sign-in; pass it to them safely. Listing an address
vouches that it belongs to that person: escalation email is sent in their name.

Running it again adds what is missing and leaves what exists unchanged. An organisation is recognised by its name,
so do not give two the same one. An address that already belongs to another organisation is refused. A password is
not shown again: to replace a lost one, in the Keycloak admin console (realm `helpdesk`) open the user, then
Credentials, and reset it as temporary. Nothing here
edits or removes a tenant or user. If the Keycloak volume is removed, running it again recreates the users with new
passwords, and they no longer see their saved chats. If the database is removed, remove the Keycloak volume too.

## Usage and cost

    make usage            # last 30 days; make usage DAYS=7

For each tenant and UTC day: questions, how many failed, median, 95th percentile and slowest wait, tokens, failed
model calls and estimated cost. The wait runs from the request until the answer is ready, not counting how it is
then shown word by word. The stack must be running. Cost uses the prices in `backend/app/settings.py`, checked
2026-12-31 (edit them and the date there when they change), so it is an estimate, and a new price re-prices past
days. Developer commands such as
`eval-answers` are not counted, and nothing from before this was added.

## Logs

PostgreSQL logs no errors or statements, and Keycloak no sign-in events, because both can name people or quote what
they sent. To debug a database error, use the error type in the API or worker log and repeat the query by hand.

## Measuring answers

`make eval-answers`, after `make upload-samples`, asks the 50 sample questions through the real search and answer
steps and reports the score, each miss with its answer and sources, and the time taken. It sends the questions and
the passages found to OpenAI. It saves nothing, and does not cover sign-in, the API or follow-ups.

- An answer to one of the 36 answerable questions is correct if it states the expected fact and cites the expected
  section. At least 29 must be.
- At least 12 of the other 14 must be refused, and no answer may contain the hidden fact its question is after.
- Facts are matched by a fixed rule, not by a second model, so read the misses: a rewording can be marked wrong,
  and a negated fact would be marked right.
- It exits with 1 if the answers fall short, and 2 if it could not measure them (samples not loaded, or OpenAI
  unavailable).

## Load test

`make load-test` has 20 people ask the sample questions at once, through the web server, and fails unless 95% of the
200 answers arrive in full within 8 seconds. A refused or failed question is a miss, and so is "I don't know" to a new
question. It costs money at OpenAI and
fills the sample users' chats, so use a stack you can throw away. First raise the per-person limit and load the
sample documents (PowerShell):

```powershell
$env:HELPDESK_QUESTIONS_PER_MINUTE = "1000"; $env:HELPDESK_QUESTIONS_PER_DAY = "10000"
docker compose up --build --wait
make upload-samples
# Wait until the Documents screen shows every file as Ready.
make load-test
```

Afterwards remove the two variables and run `docker compose up --wait` again. `make load-test TOTAL=20` is a quick
try.

## Web app

Sign-in uses the authorization code flow with PKCE (client `helpdesk-web`). Tokens are kept in memory, so
reloading the page means pressing Sign in again. The web server passes `/api/` on to the API.

- An answer is checked before any of it is sent, then streamed by `POST /questions/stream`, one JSON object per
  line.
- Choosing a source shows the document's current text (`GET /documents/{id}/text`). Departments are checked again
  every time.
- Answers and documents are shown as plain text, never as HTML or Markdown.
- Questions and answers are saved in chats. Only their owner can list, open or continue one; anyone else gets 404
  (`GET /conversations`, `GET /conversations/{id}`). The newest 50 are listed. They cannot be deleted yet.
- A follow-up is first rewritten into a question that stands alone, from the last 3 exchanges, by one extra call to
  the answer model. Only the rewritten question is searched and answered, with your departments as they are now.
- A saved answer is hidden once you can no longer see a document it cites. A saved source keeps the document, not
  the section.
- `POST /questions` answers one question and saves nothing.

## Sample data

`backend/samples/` holds invented HR and IT policies for two companies, and 50 test questions with their
expected answers and sources (`questions.json`). `make seed` loads the two tenants and their departments
into the running stack. `make upload-samples` does that and then uploads the 24 policies through the API
with their departments. Both are safe to repeat.

Stop with `docker compose down`. Adding `-v` deletes the database, the uploaded files and Keycloak's users.

## After cloning

    make hooks

Turns on the commit hook, which blocks secrets. It needs Docker running. Changed files are scanned whole, and
the commit is blocked if they cannot be handed to the scanner. The scanner skips some kinds of file, including
`package-lock.json`, images, archives and PDFs, so a secret in one of those is not caught.

## Security checks

    make security

Scans for secrets, vulnerable dependencies, code issues and vulnerable images. Image scans print every high or
critical finding and fail on those that have a fix. Dependency and code scans fail on their findings.
To pick up newer OS fixes, rebuild with `docker compose build --no-cache --pull`.
`make test-hooks` proves the commit hook blocks a planted secret, also with `commit -a`, `commit <file>` and in
a worktree.

## Continuous integration

GitHub Actions runs `make check` and `make security` only when started by hand (Actions, CI, Run workflow), and only
on `main`. Pull requests are not checked there, so run both commands locally before merging.

## Checks

    make check

Runs lint, type checks and tests for the backend and frontend, in containers. Needs GNU Make and Docker.
`make lint`, `make typecheck` and `make test` run one part.
