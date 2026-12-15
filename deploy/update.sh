#!/usr/bin/env bash
# Pull new code; rebuild and restart only if something changed. Keeps .env and data-run untouched.
set -euo pipefail
cd /opt/constfix-leads
before="$(git rev-parse HEAD)"
git pull -q --ff-only
after="$(git rev-parse HEAD)"
if [ "$before" != "$after" ]; then
  echo "$(date -Is) updating $before -> $after"
  docker compose up -d --build
fi
