# Internal helpdesk assistant

Project documents are in `docs/`. Use sample data only.

## Run locally

Needs Docker with Compose.

1. Once: copy `.env.example` to `.env` and fill in every value.
2. Start everything: `docker compose up --build --wait`

| Service | Address |
|---|---|
| Web | http://127.0.0.1:3000 |
| API health | http://127.0.0.1:8000/health |
| Keycloak | http://127.0.0.1:8080 |
| PostgreSQL | 127.0.0.1:5432 |
| Redis | not published |

Stop with `docker compose down` (add `-v` to delete the database).

## Backend tests

    docker build --target test -t helpdesk-api-test backend
    docker run --rm helpdesk-api-test
