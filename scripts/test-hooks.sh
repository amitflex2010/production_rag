#!/bin/sh
# Proves the pre-commit hook blocks a planted secret however it is committed, using a throwaway
# repository.
set -eu
# make exports this for Docker; here git needs the normal path conversion.
unset MSYS_NO_PATHCONV
root=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

git init -q "$work/repo"
cd "$work/repo"
git config user.name hook-test
git config user.email hook-test@example.invalid
mkdir .githooks
if [ -f "$root/.githooks/pre-commit" ]; then
  cp "$root/.githooks/pre-commit" .githooks/
  chmod +x .githooks/pre-commit
fi
git config core.hooksPath .githooks

failed=0

# Generated at run time, so no secret-shaped text is ever stored in this repository.
secret() {
  fake=$(head -c 4096 /dev/urandom | LC_ALL=C tr -dc 'A-Za-z0-9' | head -c 36)
  printf 'token = "ghp_%s"\n' "$fake"
}

# allowed <label> <command...>
allowed() {
  label=$1
  shift
  if output=$("$@" 2>&1); then
    echo "PASS: $label"
  else
    echo "FAIL: $label: blocked"
    echo "$output"
    failed=1
  fi
}

# blocked <label> <expected message> <command...>; puts the repository back afterwards.
blocked() {
  label=$1
  expected=$2
  shift 2
  before=$(git rev-parse HEAD)
  if output=$("$@" 2>&1); then
    echo "FAIL: $label: committed"
    failed=1
  else
    case "$output" in
      *"$expected"*) echo "PASS: $label" ;;
      *)
        echo "FAIL: $label: blocked for another reason:"
        echo "$output"
        failed=1
        ;;
    esac
  fi
  git reset -q --hard "$before"
}

echo "nothing secret here" > clean.txt
git add clean.txt .githooks
allowed "a clean commit" git commit -q -m clean

echo "still nothing secret" > clean.txt
allowed "a clean commit -a" git commit -q -a -m clean

secret > planted.txt
git add planted.txt
blocked "a staged secret" "leaks found: 1" git commit -m planted

secret > clean.txt
blocked "a secret with commit -a" "leaks found: 1" git commit -a -m planted

secret > clean.txt
blocked "a secret committed by file name" "leaks found: 1" git commit -m planted clean.txt

git rm -q clean.txt
allowed "a commit that only deletes" git commit -q -m delete

git worktree add -q "$work/tree" -b side
cd "$work/tree"
echo "nothing secret here either" > other.txt
git add other.txt
allowed "a clean commit in a worktree" git commit -q -m clean
secret > planted.txt
git add planted.txt
blocked "a secret in a worktree" "leaks found: 1" git commit -m planted

# A scanner that is handed an empty folder must not report success.
mkdir "$work/shim" "$work/empty"
empty=$work/empty
if command -v cygpath > /dev/null; then empty=$(cygpath -m "$empty"); fi
cat > "$work/shim/docker" <<SHIM
#!/bin/sh
previous=""
count=\$#
while [ "\$count" -gt 0 ]; do
  argument=\$1
  shift
  if [ "\$previous" = "-v" ]; then
    case \$argument in
      *:/scan:ro) argument="$empty:/scan:ro" ;;
      *:/repo:ro) argument="$empty:/repo:ro" ;;
    esac
  fi
  set -- "\$@" "\$argument"
  previous=\$argument
  count=\$((count - 1))
done
exec "$(command -v docker)" "\$@"
SHIM
chmod +x "$work/shim/docker"
echo "clean again" > other.txt
git add other.txt
blocked "a scanner that receives nothing" "commit blocked" \
  env PATH="$work/shim:$PATH" git commit -m clean


echo "clean once more" > other.txt
git add other.txt
blocked "Docker cannot be reached" "connect" env DOCKER_HOST=tcp://127.0.0.1:1 git commit -m clean

exit "$failed"
