#!/bin/bash
# publish-due.sh against a throwaway git repository and a fake gh.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
install_fake_gh "$tmp/bin"
export PATH="$tmp/bin:$PATH"
export GITHUB_REPOSITORY=ned-si/homelab
SCRIPT="$REPO_ROOT/scripts/ci/publish-due.sh"
RUNS='repos/ned-si/homelab/actions/workflows/site-publish.yaml/runs?branch=main&status=completed&per_page=30'
repo="$tmp/repo"
git init -q "$repo"
commit() { # file -> sha
  mkdir -p "$repo/$(dirname "$1")"
  echo "$RANDOM" >> "$repo/$1"
  git -C "$repo" add "$1"
  git -C "$repo" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q -m "$1"
  git -C "$repo" rev-parse HEAD
}
published=$(commit site/a.md)
other=$(commit docs/b.md)
due() { # [event] -> stdout of the script
  (cd "$repo" && GITHUB_EVENT_NAME=${1:-schedule} "$SCRIPT" site-publish.yaml site drumcharts 2>/dev/null)
}
runs_body() { # id conclusion sha ... -> workflow_runs JSON
  local out="" sep=""
  while [ "$#" -ge 3 ]; do
    out="$out$sep{\"id\":$1,\"conclusion\":\"$2\",\"head_sha\":\"$3\"}"
    sep=","
    shift 3
  done
  printf '{"workflow_runs":[%s]}' "$out"
}
setup() { export FAKE_GH_DIR="$tmp/$1"; mkdir -p "$FAKE_GH_DIR"; }
setup push
expect_eq "push -> due" due=true "$(due push)"
expect_eq "workflow_dispatch -> due" due=true "$(due workflow_dispatch)"
setup uptodate
api_resp "$RUNS" 200 "$(runs_body 2 success "$other" 1 success "$published")"
expect_eq "site inputs already published -> not due" due=false "$(due)"
expect_eq "workflow_run, site inputs already published -> not due" due=false "$(due workflow_run)"
setup cancelled
api_resp "$RUNS" 200 "$(runs_body 3 cancelled "$other" 1 success "$published")"
expect_eq "cancelled run skipped, older success -> not due" due=false "$(due)"
new=$(commit drumcharts/source.yaml)
setup behind
api_resp "$RUNS" 200 "$(runs_body 2 success "$other" 1 success "$published")"
expect_eq "site input newer than the last run -> due" due=true "$(due)"
# #1964: GitHub drops most scheduled runs; renovate-next's runs catch up.
expect_eq "workflow_run, site input newer than the last run -> due" due=true "$(due workflow_run)"
setup failedpublish
api_resp "$RUNS" 200 "$(runs_body 4 failure "$new" 1 success "$published")"
api_resp repos/ned-si/homelab/actions/runs/4/jobs 200 '{"jobs":[{"name":"due","conclusion":"success"},{"name":"publish","conclusion":"failure"}]}'
expect_eq "behind a failed publish -> not due" due=false "$(due)"
setup faileddue
api_resp "$RUNS" 200 "$(runs_body 4 failure "$new" 1 success "$published")"
api_resp repos/ned-si/homelab/actions/runs/4/jobs 200 '{"jobs":[{"name":"due","conclusion":"failure"},{"name":"publish","conclusion":"skipped"}]}'
expect_eq "behind a failed due job -> due" due=true "$(due)"
setup norun
api_resp "$RUNS" 200 '{"workflow_runs":[]}'
expect_eq "no completed run -> due" due=true "$(due)"
setup unknownsha
api_resp "$RUNS" 200 "$(runs_body 1 success 0123456789abcdef0123456789abcdef01234567)"
expect_eq "last run's commit not in history -> due" due=true "$(due)"
setup ghfail
api_resp "$RUNS" 500
rc=0; due >/dev/null || rc=$?
expect_eq "gh failing -> exit 1" 1 "$rc"
rc=0; "$SCRIPT" site-publish.yaml >/dev/null 2>&1 || rc=$?
expect_eq "no path -> usage" 64 "$rc"
finish
