# Every check runs in a container, so results do not depend on host tools.
.PHONY: check lint typecheck test images

API = docker run --rm helpdesk-api-test
WEB = docker run --rm helpdesk-web-test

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
	$(API) pytest -p no:cacheprovider
	$(WEB) npm test
