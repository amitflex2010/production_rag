#!/bin/sh
# Proves the pre-commit hook blocks a planted secret, using a throwaway repository.
set -eu
# make exports this for Docker; here git needs the normal path conversion.
unset MSYS_NO_PATHCONV
root=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

git init -q "$work"
cd "$work"
git config user.name hook-test
git config user.email hook-test@example.invalid
mkdir .githooks
if [ -f "$root/.githooks/pre-commit" ]; then
  cp "$root/.githooks/pre-commit" .githooks/
  chmod +x .githooks/pre-commit
fi
git config core.hooksPath .githooks

echo "nothing secret here" > clean.txt
git add clean.txt
git commit -q -m clean || { echo "FAIL: a clean commit was blocked"; exit 1; }

# Generated at run time, so no secret-shaped text is ever stored in this repository.
fake=$(head -c 4096 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9' | head -c 36)
printf 'token = "ghp_%s"\n' "$fake" > planted.txt
git add planted.txt
if output=$(git commit -m planted 2>&1); then
  echo "FAIL: a planted secret was committed"
  exit 1
fi
case "$output" in
  *"leaks found"*) echo "PASS: clean commit allowed, planted secret blocked" ;;
  *) echo "FAIL: blocked for another reason:"; echo "$output"; exit 1 ;;
esac
