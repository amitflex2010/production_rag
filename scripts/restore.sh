#!/bin/sh
# "make restore FROM=backups/<name>": into an empty app only. It never overwrites anything.
set -eu
export MSYS_NO_PATHCONV=1
from=${1:?name the backup folder}
[ -f "$from/SHA256SUMS" ] || { echo "Refused: $from is not a backup." >&2; exit 1; }
case "$from" in
  /* | ./* | ../* | ?:*) ;;
  *) from="./$from" ;;
esac
export BACKUP_DIR="$from"

docker compose up -d --wait postgres
# Everything is checked before anything is written.
docker compose run --build --quiet-build --rm --no-deps backup check
# The database roles and the extension; their passwords come from the current .env.
docker compose run --build --quiet-build --rm --no-deps bootstrap
docker compose run --rm --no-deps backup load
docker compose up -d --build --quiet-build --wait --wait-timeout 420
echo "Restored from $from."
