#!/bin/sh
# Fails if a value planted by the tests (backend/tests/test_logs.py) reached the PostgreSQL or
# Keycloak log. Run while the test services are still up.
set -eu
logs=$(docker compose -f compose.test.yaml logs --no-color postgres keycloak)
case "$logs" in
  *postgres-1*) ;;
  *) echo "No logs to check: are the test services running?" >&2; exit 1 ;;
esac
if printf '%s\n' "$logs" | grep -F planted-in-logs; then
  echo "A planted value reached a service log." >&2
  exit 1
fi
echo "No planted value in the PostgreSQL or Keycloak logs."
