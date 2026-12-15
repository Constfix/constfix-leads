#!/usr/bin/env bash
# Run the nightly housekeeping checks now (database, backup, disk, screenshots, cache, processes) and print them.
# Read-mostly: only expired cache pages are removed, and screenshots older than 30 days are re-saved as JPEG.
set -euo pipefail
cd "${APP:-/docker/constfix-leads}"
docker compose exec -T leadbot python - <<'PY'
import json
from leadbot.context import build_context
from leadbot.ops import run_nightly
print(json.dumps(run_nightly(build_context()), indent=1, default=str)[:6000])
PY
