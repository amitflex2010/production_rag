#!/bin/sh
# Fails unless the web server refuses a burst of API requests from one address with 429, lets the
# load test's pace through, and never limits its own pages. The API itself is not needed.
set -eu
docker build -q --target runtime -t helpdesk-web-runtime frontend >/dev/null
name=helpdesk-web-limit-check
docker rm -f "$name" >/dev/null 2>&1 || true
# nginx looks the API's name up when it starts; nothing listens there.
docker run -d --name "$name" --add-host api:127.0.0.1 helpdesk-web-runtime >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1' EXIT
docker exec "$name" sh -c '
  for i in $(seq 1 30); do wget -q -O /dev/null http://127.0.0.1:8080/ && break; sleep 1; done
  # Prints how many of $2 requests to $1, all at once, were refused with 429.
  refused() {
    for i in $(seq 1 "$2"); do
      wget -S -q -O /dev/null "http://127.0.0.1:8080$1" 2>&1 | grep -c " 429 " &
    done | awk "{ n += \$1 } END { print n + 0 }"
    wait
  }
  status=0
  few=$(refused /api/health 40)
  [ "$few" = 0 ] || { echo "40 requests at once: $few refused, none expected."; status=1; }
  for path in /api/health /api/admin/documents; do
    sleep 3
    many=$(refused "$path" 300)
    [ "$many" -gt 0 ] || { echo "300 requests at once to $path: none refused."; status=1; }
  done
  sleep 3
  pages=$(refused / 300)
  [ "$pages" = 0 ] || { echo "Pages were limited: $pages of 300 refused."; status=1; }
  exit $status
'
echo "The web server limits API requests from one address."
