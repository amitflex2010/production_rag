#!/bin/sh
# Backs up a temporary app full of sample data, deletes it, restores it into an empty one and
# compares. Never touches your own app: it has its own project, volumes and no published ports.
# KEEP=1 leaves the restored app running, for checks by hand.
set -eu
export MSYS_NO_PATHCONV=1
export COMPOSE_PROJECT_NAME=helpdesk-restore-test
export COMPOSE_PATH_SEPARATOR=:
export COMPOSE_FILE=compose.yaml:compose.restore-test.yaml
export HELPDESK_SAMPLE_USER_PASSWORD=throwaway-only
# Only in the backup: the realm file could recreate the sample users, but not with this password.
export CHANGED_PASSWORD=changed-before-backup
work=$(mktemp -d)
backup=

cleanup() {
  status=$?
  if [ "${KEEP:-}" != 1 ]; then
    docker compose --profile tools down -v >/dev/null 2>&1 || true
  fi
  rm -rf "$work" ${backup:+"$backup" "$backup.damaged"}
  exit "$status"
}
trap cleanup EXIT

say() { echo "== $1"; }
fail() { echo "FAILED: $1" >&2; exit 1; }
check() {
  docker compose run --rm --no-deps -e CHANGED_PASSWORD load-test python -m app.restore_check "$@"
}
fingerprint() { docker compose run --rm --no-deps backup fingerprint; }

say "A temporary app with the sample documents and one chat"
docker compose --profile tools down -v >/dev/null 2>&1
docker compose up -d --build --quiet-build --wait --wait-timeout 420
docker compose run --rm --build --quiet-build -v "$PWD/backend/samples:/srv/samples:ro" \
  migrate python -m app.seed samples/tenants.json
docker compose run --rm --build --quiet-build upload-samples
docker compose build --quiet load-test backup
check before > "$work/chat"
chat=$(tail -n 1 "$work/chat")
docker compose exec -T -e CHANGED_PASSWORD keycloak sh -c '
  kcadm=/opt/keycloak/bin/kcadm.sh
  "$kcadm" config credentials --config /tmp/kcadm.config --server http://127.0.0.1:8080 \
    --realm master --user "$KC_BOOTSTRAP_ADMIN_USERNAME" \
    --password "$KC_BOOTSTRAP_ADMIN_PASSWORD" >/dev/null &&
  "$kcadm" set-password --config /tmp/kcadm.config -r helpdesk \
    --username hr.user@tenant-a.example --new-password "$CHANGED_PASSWORD"'

say "A backup that fails leaves no half copy, and starts the app again"
mkdir -p backups
held=$(ls -A backups)
if HELPDESK_ADMIN_DB_PASSWORD=wrong sh scripts/backup.sh; then fail "the backup should have failed"; fi
[ "$(ls -A backups)" = "$held" ] || fail "a failed backup left files behind"
docker compose ps --status running --services > "$work/running"
for service in web api worker keycloak; do
  grep -qx "$service" "$work/running" || fail "$service was not started again"
done

say "Back it up"
sh scripts/backup.sh > "$work/backup"
backup=$(tail -n 1 "$work/backup")
[ -f "$backup/SHA256SUMS" ] || fail "no backup was written"
fingerprint > "$work/before"
grep -q '^table chunks ' "$work/before" || fail "the fingerprint is empty"

say "Delete everything"
docker compose --profile tools down -v >/dev/null 2>&1

say "A damaged backup is refused"
cp -r "$backup" "$backup.damaged"
echo damaged >> "$backup.damaged/documents.tar"
if sh scripts/restore.sh "$backup.damaged"; then fail "a damaged backup was restored"; fi

say "Restore into the empty app"
sh scripts/restore.sh "$backup"
fingerprint > "$work/after"
diff "$work/before" "$work/after" || fail "the restored records or files differ"

say "A target that holds data is refused"
if sh scripts/restore.sh "$backup"; then fail "a restore overwrote data"; fi

say "Sign-in, the old chat, company separation and a new upload"
check after "$chat"

echo "PASSED: the backup restored into an empty app."
