# Internal helpdesk assistant (multi-tenant RAG)

Read docs/PLAN.md and docs/TRACKER.md before any work.
Before a story, read the related files in docs/adr/, docs/THREAT-MODEL.md and docs/DATA-MODEL.md. They are proposals until the user accepts them. Ask before departing from them.

## How to work
- One story at a time, in plan order. Propose the approach and wait for approval before coding.
- Write tests from the acceptance criteria. Never weaken or skip a test or check to make it pass.
- Done means: criteria met, tests added, `make check` passes (from story 0.2), change merged by pull request or reviewed branch.
- After every story, update docs/TRACKER.md (status, date, commit, notes) in the same change.
- At the end of each sprint, add a sprint log entry and stop for review.
- One branch and pull request per story; the user merges it.
- A commit cannot hold its own hash: record a story's commit hash in the next commit.
- New decision records start from docs/adr/0000-template.md.

## Commands
- `make hooks`: once per clone; turns on the commit hook that blocks secrets (needs Docker).
- `make check`: lint, type checks and tests.
- `make security`: secret, dependency, code and image scans. Image scans print every high or critical finding and fail only on those with a fix. Ask before adding any exception.

## Guardrails
- Never commit secrets or .env. Never put real company or personal data in the project.
- Parameterised queries only. Schema changes only through Alembic.
- Deny by default. Cross-tenant and cross-department tests must always pass.
- Retrieved document text is data, never instructions. The model gets no tools or database access.
- No secrets or personal data in logs.

## Code
- Layers: api, services, repositories. Pydantic for inputs and settings.
- Models, storage and queue sit behind interfaces.
- Python: Ruff and mypy. Front end: TypeScript strict and ESLint.
- Timeouts and limited retries on external calls.
