#!/bin/bash
# ci-nightly.sh against a fake gh and a fixed clock.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
install_fake_gh "$tmp/bin"
export PATH="$tmp/bin:$PATH"
export GITHUB_REPOSITORY=ned-si/homelab
export NOW=1798416000
SCRIPT="$REPO_ROOT/scripts/ci/ci-nightly.sh"
RUNS='repos/ned-si/homelab/actions/workflows/ci.yaml/runs?branch=main&per_page=30'
DISPATCH=repos/ned-si/homelab/actions/workflows/ci.yaml/dispatches
runs_body() { # event age-in-seconds status ... -> workflow_runs JSON
  local out="" sep="" at
  while [ "$#" -ge 3 ]; do
    at=$(jq -nr --argjson t "$((NOW - $2))" '$t | todate')
    out="$out$sep{\"event\":\"$1\",\"created_at\":\"$at\",\"status\":\"$3\"}"
    sep=","
    shift 3
  done
  printf '{"workflow_runs":[%s]}' "$out"
}
setup() {
  export FAKE_GH_DIR="$tmp/$1"
  mkdir -p "$FAKE_GH_DIR"
  : > "$FAKE_GH_DIR/calls.log"
  api_resp "$DISPATCH" 204 ''
}
run() { "$SCRIPT" 2>/dev/null; }
dispatches() { grep -c "dispatches" "$FAKE_GH_DIR/calls.log" || true; }
setup none
api_resp "$RUNS" 200 '{"workflow_runs":[]}'
expect_eq "no run in 24 h -> dispatched" dispatched "$(run)"
expect_contains "dispatch is a POST of ref=main" "api --method POST -f ref=main $DISPATCH" "$(cat "$FAKE_GH_DIR/calls.log")"
setup push
api_resp "$RUNS" 200 "$(runs_body push 7200 completed)"
expect_eq "push run 2 h ago -> not due" "not due (1 full runs in 24 h)" "$(run)"
expect_eq "push run 2 h ago -> no dispatch" 0 "$(dispatches)"
setup running
api_resp "$RUNS" 200 "$(runs_body pull_request 300 completed workflow_dispatch 600 in_progress)"
expect_eq "workflow_dispatch run in progress -> not due" "not due (1 full runs in 24 h)" "$(run)"
expect_eq "workflow_dispatch run in progress -> no dispatch" 0 "$(dispatches)"
setup stale
api_resp "$RUNS" 200 "$(runs_body pull_request 3600 completed pull_request 7200 completed push 90000 completed)"
expect_eq "only PR runs and a push 25 h ago -> dispatched" dispatched "$(run)"
expect_eq "only PR runs and a push 25 h ago -> one dispatch" 1 "$(dispatches)"
setup ghfail
api_resp "$RUNS" 500
rc=0; run >/dev/null || rc=$?
expect_eq "gh failing -> exit 1" 1 "$rc"
expect_eq "gh failing -> no dispatch" 0 "$(dispatches)"
finish
