#!/bin/sh
# "make backup": stops the app, copies the database, uploaded files and sign-in accounts to
# backups/<time>, and starts what was running again. The last line printed is the folder.
set -eu
export MSYS_NO_PATHCONV=1
name="backups/$(date -u +%Y%m%dT%H%M%SZ)"
part="$name.partial"
export GIT_COMMIT="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"

running=$(docker compose ps --status running --services | grep -xE 'web|api|worker|keycloak' || true)
finish() {
  status=$?
  # Half a backup is no use, and holds private data.
  rm -rf "$part"
  # shellcheck disable=SC2086
  [ -z "$running" ] || docker compose start --wait $running >&2 || status=1
  exit "$status"
}
trap finish EXIT

mkdir -p "$part"
docker compose up -d --wait postgres >&2
# Keycloak's development database cannot be copied while it runs.
docker compose stop web api worker keycloak >&2
BACKUP_DIR="./$part" docker compose run --build --quiet-build --rm --no-deps backup dump >&2
mv "$part" "$name"
echo "Backed up. It is not encrypted and holds private data. Keep your .env separately." >&2
echo "$name"
