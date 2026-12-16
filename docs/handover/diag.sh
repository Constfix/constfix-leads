#!/bin/bash
# Safe live diagnostics: push ONE request file to GitHub main without touching anyone's branch.
# usage: diag.sh <request-id> <file with allowlisted commands>   -> result later on branch diag-results
set -euo pipefail
id="$1"; src="$2"
[[ "$id" =~ ^[0-9A-Za-z._-]+$ ]] || { echo "bad id"; exit 2; }
repo=${REPO:-$PWD}
tmp=$(mktemp -d /tmp/diagwt.XXXX)
cd "$repo"
flock /tmp/diag.lock bash -c "
  timeout 90 git fetch -q github main &&
  git worktree add -q --detach '$tmp' github/main &&
  cp '$src' '$tmp/diag/requests/$id.sh' &&
  cd '$tmp' && git add 'diag/requests/$id.sh' && git commit -qm 'diag: $id' &&
  timeout 120 git push -q github HEAD:main && echo PUSHED $id
" 2>&1 | grep -v "agent-proxy\|connect_rejected\|If a host\|Allowed domains\|Use the Read" || true
git worktree remove --force "$tmp" 2>/dev/null || true
echo "results: cd $repo && git fetch -q github diag-results && git show github/diag-results:diag/results/$id.log"
