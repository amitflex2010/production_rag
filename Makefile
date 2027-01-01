# Every check runs in a container, so results do not depend on host tools.
.PHONY: backup restore test-restore check lint typecheck test images hooks new-tenant usage quota seed upload-samples eval-search eval-answers check-injection load-test record-vectors security test-hooks scan-secrets scan-deps scan-code scan-images scan-api scan-web scan-postgres scan-redis scan-mailpit scan-keycloak

API = docker run --rm helpdesk-api-test
WEB = docker run --rm helpdesk-web-test
# Backend tests run against a throwaway PostgreSQL.
TEST_DB = docker compose -f compose.test.yaml

check: lint typecheck test

images:
	docker build -q --target test -t helpdesk-api-test backend
	docker build -q --target test -t helpdesk-web-test frontend

lint: images
	$(API) ruff check --no-cache .
	$(API) ruff format --no-cache --check .
	$(WEB) npm run lint

typecheck: images
	$(API) mypy
	$(WEB) npm run typecheck

test: images
	git -c alias.checklimit="!sh scripts/check-web-limit.sh" checklimit
	$(TEST_DB) down -v
	$(TEST_DB) run --build --rm api-test
	git -c alias.checklogs="!sh scripts/check-logs.sh" checklogs
	$(TEST_DB) down -v
	$(WEB) npm test

# Stop Git Bash rewriting container paths such as /repo.
export MSYS_NO_PATHCONV = 1

# Security checks. Scanner versions: Gitleaks 8.30.1, Semgrep 1.190.0, Trivy 0.77.0.
GITLEAKS = ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
SEMGREP = semgrep/semgrep@sha256:7addb2e70ff1a67e571b3b5ace219c6148b3cb0ba533008a6e1cf5d6ef164402
TRIVY = docker run --rm -v helpdesk-trivy-cache:/root/.cache/trivy -v "$(CURDIR)/.scan:/scan" aquasec/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
TRIVY_FLAGS = image --scanners vuln,secret --severity HIGH,CRITICAL --no-progress --timeout 20m

# Policy: print every high or critical finding, then fail only on those with a fix available.
define scan
$(TRIVY) $(TRIVY_FLAGS) --exit-code 0 $(1)
$(TRIVY) $(TRIVY_FLAGS) --ignore-unfixed --exit-code 1 $(1)
endef

# Copies the database, the uploaded files and the sign-in accounts to backups/. Stops the app meanwhile.
backup:
	git -c alias.run-backup="!sh scripts/backup.sh" run-backup

# Puts a backup into an empty app: make restore FROM=backups/<name>. Never overwrites.
restore:
	$(if $(FROM),,$(error name the backup: make restore FROM=backups/<name>))
	git -c alias.run-restore="!sh scripts/restore.sh" run-restore "$(FROM)"

# Development only: backs up a temporary app, deletes it, restores and compares. Calls OpenAI with
# the sample data.
test-restore:
	git -c alias.testrestore="!sh scripts/test-restore.sh" testrestore

# Development only: loads the sample tenants and departments into the running stack.
seed:
	docker compose run --build --rm -v "$(CURDIR)/backend/samples:/srv/samples:ro" migrate python -m app.seed samples/tenants.json

# Creates a tenant and its users: make new-tenant FILE=tenants/acme.json. Safe to repeat.
new-tenant:
	$(if $(FILE),,$(error name the tenant file: make new-tenant FILE=tenants/acme.json))
	docker compose run --build --quiet-build --rm -T new-tenant < "$(FILE)"

# Latency, tokens and estimated cost per tenant and day: make usage, or make usage DAYS=7.
usage:
	docker compose run --build --quiet-build --rm --no-deps migrate python -m app.usage_report $(DAYS)

# Each tenant's use of its quota: make quota. To change one tenant's limits:
# make quota TENANT="Acme Ltd" QUESTIONS=20000 UPLOADS=default
quota:
	docker compose run --build --quiet-build --rm --no-deps migrate python -m app.quota $(if $(TENANT),"$(TENANT)") $(if $(QUESTIONS),--questions $(QUESTIONS)) $(if $(UPLOADS),--uploads $(UPLOADS))

# Development only: seeds, then uploads the sample policies as each tenant's admin.
upload-samples: seed
	docker compose run --build --rm upload-samples

# Development only: measures search on the sample questions. Run upload-samples first.
eval-search:
	docker compose run --build --rm -v "$(CURDIR)/backend/samples:/srv/samples:ro" worker python -m app.search_eval /srv/samples

# Development only: scores the answers to the 50 sample questions. Run upload-samples first. Sends
# the questions and the passages found for them to OpenAI.
eval-answers:
	docker compose run --build --rm -v "$(CURDIR)/backend/samples:/srv/samples:ro" api python -m app.answer_eval /srv/samples

# Development only: measures what planted instructions do to the live answer model. Sends the
# invented cases in backend/attacks to OpenAI.
check-injection:
	docker compose run --build --rm --no-deps -v "$(CURDIR)/backend/attacks:/srv/attacks:ro" api python -m app.injection_check /srv/attacks/cases.json

# Development only: 20 people ask at once; fails unless 95% of answers arrive within 8 seconds. Sends 200
# questions to OpenAI (or make load-test TOTAL=20). The stack must be running with the sample documents, and
# the per-person limit raised: see the README.
load-test:
	docker compose run --build --quiet-build --rm --no-deps load-test python -m app.load_test /srv/samples $(TOTAL)

# Development only: records the sample vectors the tests use. Sends the sample data to OpenAI.
record-vectors:
	docker compose run --build --rm --no-deps -v "$(CURDIR)/backend/samples:/srv/samples:ro" -v "$(CURDIR)/backend/tests/fixtures:/srv/out" worker python -m app.record_vectors /srv/samples /srv/out/sample_vectors.bin

# Run once after cloning.
hooks:
	git config core.hooksPath .githooks

# -k: run every scan even when an earlier one fails.
security:
	$(MAKE) -k test-hooks scan-secrets scan-deps scan-code scan-images

# A git alias runs the script in git's own shell, which also works from PowerShell.
test-hooks:
	git -c alias.hooktest="!sh scripts/test-hooks.sh" hooktest

scan-secrets:
	docker run --rm -v "$(CURDIR):/repo:ro" $(GITLEAKS) git --redact --no-banner /repo

scan-deps: images
	$(API) pip-audit
	$(WEB) npm audit --audit-level=high

scan-code:
	docker run --rm -v "$(CURDIR):/src:ro" $(SEMGREP) semgrep scan --config p/python --config p/typescript --config p/react --config p/dockerfile --config p/docker-compose --severity ERROR --error --metrics=off /src

# One target per image, so that "make -k" scans them all.
scan-images: scan-api scan-web scan-postgres scan-redis scan-mailpit scan-keycloak

scan-api:
	docker build -q --target runtime -t helpdesk-api-runtime backend
	docker save -o .scan/api.tar helpdesk-api-runtime
	$(call scan,--input /scan/api.tar)

scan-web:
	docker build -q --target runtime -t helpdesk-web-runtime frontend
	docker save -o .scan/web.tar helpdesk-web-runtime
	$(call scan,--input /scan/web.tar)

scan-postgres:
	docker build -q -t helpdesk-postgres docker/postgres
	docker save -o .scan/postgres.tar helpdesk-postgres
	$(call scan,--input /scan/postgres.tar)

scan-redis:
	docker build -q -t helpdesk-redis docker/redis
	docker save -o .scan/redis.tar helpdesk-redis
	$(call scan,--input /scan/redis.tar)

scan-mailpit:
	docker build -q -t helpdesk-mailpit docker/mailpit
	docker save -o .scan/mailpit.tar helpdesk-mailpit
	$(call scan,--input /scan/mailpit.tar)

# Keep this tag the same as in compose.yaml.
scan-keycloak:
	$(call scan,quay.io/keycloak/keycloak:26.8.4)
