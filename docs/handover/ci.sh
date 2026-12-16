#!/bin/bash
# Full test suite on GitHub's machines (.github/workflows/tests.yml) for a commit, instead of the 2-core workspace.
# usage: [REPO=<checkout>] bash docs/handover/ci.sh [ref]        (ref: default HEAD of the checkout)
#        CI_BRANCH=ci/<time> bash docs/handover/ci.sh               (no push: wait for / show that earlier run again)
#   1. pushes the commit to a NEW branch ci/<UTC time> (never main, never release/*: the VPS updater ignores ci/*)
#   2. waits for the 4 'suite I/4' jobs through the checks API (the session proxy refuses GitHub's /actions API paths;
#      the checks API works), printing a line a minute
#   3. prints each job's result + the failed tests (the job's annotation) and exits 0 only if all 4 passed.
# The run's full logs / JUnit XML are on the run page (link printed) as artifact 'tests-group-I' for 7 days.
# Needs: git remote 'github' (REMOTE=...) and gh (authenticated through the session proxy). ~45 min at most.
set -uo pipefail
repo=${REPO:-$(git rev-parse --show-toplevel)}
remote=${REMOTE:-github}
gh_repo=${GH_REPO:-Constfix/constfix-leads}
ref=${1:-HEAD}
wait_min=${CI_WAIT_MIN:-45}
cd "$repo" || exit 2
quiet() { grep -v "agent-proxy\|connect_rejected\|If a host\|Allowed domains\|Use the Read" || true; }
if [ -n "${CI_BRANCH:-}" ]; then
  br=$CI_BRANCH
  sha=$(timeout 90 git ls-remote "$remote" "refs/heads/$br" 2>/dev/null | cut -f1)
  [ -n "$sha" ] || { echo "no branch $br on $remote"; exit 2; }
  echo "waiting for $br (${sha:0:9})"
else
  sha=$(git rev-parse --verify "$ref^{commit}") || { echo "no such commit: $ref"; exit 2; }
  git cat-file -e "$sha:.github/workflows/tests.yml" 2>/dev/null || { echo "$sha has no .github/workflows/tests.yml"; exit 2; }
  br="ci/$(date -u +%Y%m%d-%H%M%S)"
  push() { timeout 180 git push -q "$remote" "$sha:refs/heads/$br" 2>&1 | quiet; return "${PIPESTATUS[0]}"; }
  if ! push; then echo "push failed once, retrying in 5 s"; sleep 5; push || { echo "PUSH FAILED: $br"; exit 3; }; fi
  echo "pushed ${sha:0:9} -> $br"
fi
api() { timeout 60 gh api "$@" 2>/dev/null; }
api "repos/$gh_repo" --jq .full_name >/dev/null || { echo "gh cannot reach the GitHub API (repos/$gh_repo)"; exit 4; }

suite=""
t0=$(date +%s); last=0
while :; do
  now=$(date +%s)
  (( now - t0 > wait_min * 60 )) && { echo "TIMEOUT after $wait_min min (branch $br)"; exit 5; }
  if [ -z "$suite" ]; then
    suite=$(api "repos/$gh_repo/commits/$sha/check-suites?per_page=100" \
      --jq ".check_suites[] | select(.head_branch==\"$br\" and .app.slug==\"github-actions\") | .id" | head -1)
  fi
  if [ -n "$suite" ]; then
    runs=$(api "repos/$gh_repo/check-suites/$suite/check-runs?per_page=50" \
      --jq '.check_runs[] | [.name, .status, (.conclusion // "-"), .id, .html_url] | @tsv')
    n=$(printf '%s\n' "$runs" | grep -c "^suite " || true)
    done_n=$(printf '%s\n' "$runs" | awk -F'\t' '$1 ~ /^suite / && $2=="completed"' | wc -l)
    if (( n >= 4 && done_n == n )); then break; fi
  fi
  if (( now - last >= 60 )); then
    last=$now
    echo "  $(( (now - t0) / 60 )) min: ${suite:+suite $suite, }${done_n:-0}/${n:-0} jobs done"
  fi
  sleep 20
done
printf '%s\n' "$runs" | grep "^suite " | sort | while IFS=$'\t' read -r name status concl id url; do
  echo "$name: $concl  $url"
  api "repos/$gh_repo/check-runs/$id/annotations" --jq '.[] | select(.annotation_level=="failure" or .annotation_level=="notice") | .message' \
    | sed 's/^/    /' | head -60
done
bad=$(printf '%s\n' "$runs" | awk -F'\t' '$1 ~ /^suite / && $3!="success"' | wc -l)
(( bad == 0 )) && { echo "CI PASSED ($br, ${sha:0:9})"; exit 0; }
echo "CI FAILED: $bad of 4 groups ($br, ${sha:0:9})"
exit 1
