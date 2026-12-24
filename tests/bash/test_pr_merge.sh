#!/bin/bash
# scripts/pr-merge.sh against the fake gh of lib.sh and a local git origin:
# the auto-merge flow, refusals, the freeze and its exemption, the revert
# wait (not for a revert whose ci failed), the rebase and its push errors
# (#2775), gh's stderr hints (#1793), and the rebase only on a conflict while
# main is not strict.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
install_fake_gh "$tmp/libbin"
export PR_MERGE_REPO=ned-si/homelab PR_MERGE_POLL=0
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid
export ORIGIN="$tmp/origin.git" LIBGH="$tmp/libbin/gh"
R=repos/ned-si/homelab

# A local "origin" with main at A and a PR branch at B (child of A).
git init -q --bare "$ORIGIN"
git init -q "$tmp/work"
git -C "$tmp/work" config commit.gpgsign false
echo a > "$tmp/work/a"
git -C "$tmp/work" add a
git -C "$tmp/work" commit -q -m "chore: a"
git -C "$tmp/work" branch -M main
git -C "$tmp/work" remote add origin "$ORIGIN"
git -C "$tmp/work" push -q origin main
git -C "$tmp/work" checkout -q -b feature
echo b > "$tmp/work/b"
git -C "$tmp/work" add b
git -C "$tmp/work" commit -q -m "ci: add b"
git -C "$tmp/work" push -q origin feature
HEAD_SHA=$(git -C "$tmp/work" rev-parse HEAD)
MERGE_SHA=f00df00df00df00df00df00df00df00df00df00d
OTHER_SHA=0123456789abcdef0123456789abcdef01234567
export HEAD_SHA MERGE_SHA

# gh wrapper: `compare` comes from the origin unless the test set the route;
# with $FAKE_GH_DIR/live, `pulls/7` follows the origin's feature head (merged
# on the live-merge-at-th read of a rebased head, default 2; the original
# head's merge state from live-mstate, default clean) and `ci` succeeds on any
# head (with live-ci-pending, a rebased head's first read is in progress).
mkdir -p "$tmp/bin"
cat > "$tmp/bin/gh" <<'FAKE'
#!/bin/bash
d=$FAKE_GH_DIR
key=$(printf '%s' "${2:-}" | tr '/?=&' '____')
# Like gh 2.106: an agent TERM_PROGRAM adds the polling hint on stderr.
if [ -n "${TERM_PROGRAM:-}" ]; then
  echo "TERM_PROGRAM=$TERM_PROGRAM $*" >> "$d/term.log"
  [ ! -f "$d/agent-hint" ] || cat "$d/agent-hint" >&2
fi
answer() { # <json>: as gh api --jq would
  echo "$*" >> "$d/calls.log"
  if [ -f "$d/stderr-hint" ]; then cat "$d/stderr-hint" >&2; fi
  printf '%s\n' "$1" | jq -r "$JQ"
  exit 0
}
if [ "$1" = api ] && [ "${3:-}" = --jq ]; then
  JQ=$4
  case "$2" in
    repos/ned-si/homelab/compare/main...*)
      if [ ! -e "$d/api/$key.status" ] && [ ! -d "$d/api/$key.seq" ]; then
        sha=${2##*...}
        answer "{\"behind_by\":$(git --git-dir="$ORIGIN" rev-list --count "$sha..main"),\"base_commit\":{\"sha\":\"$(git --git-dir="$ORIGIN" rev-parse main)\"}}"
      fi ;;
    repos/ned-si/homelab/pulls/7)
      if [ -f "$d/live" ]; then
        h=$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)
        n=$(( $(cat "$d/reads-$h" 2>/dev/null || echo 0) + 1 ))
        echo "$n" > "$d/reads-$h"
        if [ "$h" != "$HEAD_SHA" ] && [ "$n" -ge "$(cat "$d/live-merge-at" 2>/dev/null || echo 2)" ]; then
          answer "$(prj state=closed merged=true head="$h" am="$(cat "$d/live")")"
        fi
        ms=clean
        [ "$h" != "$HEAD_SHA" ] || ms=$(cat "$d/live-mstate" 2>/dev/null || echo clean)
        answer "$(prj head="$h" am="$(cat "$d/live")" mstate="$ms")"
      fi ;;
    repos/ned-si/homelab/actions/workflows/ci.yaml/runs*)
      if [ -f "$d/live" ]; then
        h=${2#*head_sha=}
        h=${h%%&*}
        if [ -f "$d/live-ci-pending" ] && [ "$h" != "$HEAD_SHA" ] && [ ! -e "$d/ci-seen-$h" ]; then
          touch "$d/ci-seen-$h"
          answer '{"workflow_runs":[{"status":"in_progress","conclusion":null}]}'
        fi
        answer '{"workflow_runs":[{"status":"completed","conclusion":"success"}]}'
      fi ;;
    repos/ned-si/homelab/commits/*/check-runs*)
      [ ! -f "$d/live" ] || answer '{"check_runs":[{"name":"ci","status":"completed","conclusion":"success","started_at":"2026-11-27T10:00:00Z"}]}' ;;
  esac
fi
exec "$LIBGH" "$@"
FAKE
chmod +x "$tmp/bin/gh"
export PATH="$tmp/bin:$PATH"

# prj [state=open] [am=off] [head=$HEAD_SHA] [draft=false] [base=main] [merged=false] [user=ned-si]
#     [mergeable=true] [mstate=clean]
prj() {
  local state=open am=off head=$HEAD_SHA draft=false base=main merged=false user=ned-si kv a
  local mergeable=true mstate=clean
  for kv in "$@"; do
    case "$kv" in
      state=*) state=${kv#*=} ;; am=*) am=${kv#*=} ;; head=*) head=${kv#*=} ;;
      draft=*) draft=${kv#*=} ;; base=*) base=${kv#*=} ;; merged=*) merged=${kv#*=} ;;
      user=*) user=${kv#*=} ;; mergeable=*) mergeable=${kv#*=} ;; mstate=*) mstate=${kv#*=} ;;
    esac
  done
  a=null
  [ "$am" = off ] || a='{"merge_method":"squash"}'
  printf '{"state":"%s","merged":%s,"draft":%s,"base":{"ref":"%s"},"head":{"ref":"feature","sha":"%s","repo":{"full_name":"ned-si/homelab"}},"user":{"login":"%s"},"auto_merge":%s,"merge_commit_sha":"%s","mergeable":%s,"mergeable_state":"%s"}\n' \
    "$state" "$merged" "$draft" "$base" "$head" "$user" "$a" "$MERGE_SHA" "$mergeable" "$mstate"
}
export -f prj

ci_runs() { echo "{\"workflow_runs\":[{\"status\":\"$1\",\"conclusion\":${2:-null}}]}"; }
ci_checks() { echo "{\"check_runs\":[{\"name\":\"ci\",\"status\":\"completed\",\"conclusion\":\"$1\",\"started_at\":\"2026-11-27T10:00:00Z\"}]}"; }
RUNS="$R/actions/workflows/ci.yaml/runs?head_sha=$HEAD_SHA&event=pull_request&per_page=1"
CHECKS="$R/commits/$HEAD_SHA/check-runs?check_name=ci&per_page=100"
FREEZE="$R/actions/variables/MERGE_FREEZE"
REVERTS="$R/issues?state=open&labels=auto-rollback&per_page=20"
PROT="$R/branches/main/protection/required_status_checks"
NOW_EPOCH=$(jq -rn '"2026-11-27T12:00:00Z" | fromdateiso8601')

setup() { # name: an open, up-to-date PR 7 with a green ci, auto-merge off
  export FAKE_GH_DIR="$tmp/$1"
  mkdir -p "$FAKE_GH_DIR"
  api_resp "$R/pulls/7" 200 "$(prj)"
  api_resp "$RUNS" 200 "$(ci_runs completed '"success"')"
  api_resp "$CHECKS" 200 "$(ci_checks success)"
  api_resp "$R/actions/variables?per_page=1" 200 '{"total_count":0,"variables":[]}'
  api_resp "$FREEZE" 404
  api_resp "$REVERTS" 200 '[]'
  api_resp user 200 '{"login":"ned-si"}'
  strict true
}
strict() { api_resp "$PROT" 200 "{\"strict\":$1,\"contexts\":[\"ci\"]}"; } # <true|false>
pulls() { # <prj args, one string per read>...: successive reads of pulls/7
  local a=() s
  for s in "$@"; do
    # shellcheck disable=SC2086
    a+=(200 "$(prj $s)")
  done
  api_seq "$R/pulls/7" "${a[@]}"
}
run_merge() { # args... -> sets rc and out
  rc=0
  out=$(cd "$tmp/work" && PR_MERGE_NOW_EPOCH=$NOW_EPOCH bash "$REPO_ROOT/scripts/pr-merge.sh" "$@" 2>&1) || rc=$?
}
calls() { cat "$FAKE_GH_DIR/calls.log" 2>/dev/null || true; }
ncalls() { calls | grep -c -- "$1" || true; }
AUTO="pr merge 7 --repo ned-si/homelab --auto --squash --match-head-commit $HEAD_SHA"
no() { # name needle haystack
  case "$3" in *"$2"*) bad "$1 (unexpected '$2')" ;; *) ok "$1" ;; esac
}

echo "flow"
setup enabled
pulls "" "" "am=on" "state=closed merged=true"
run_merge 7
expect_eq "auto-merge enabled, then merged -> exit 0" 0 "$rc"
expect_contains "auto-merge enabled -> logged" "pr-merge: auto-merge on for PR #7 at ${HEAD_SHA:0:7}" "$out"
expect_contains "auto-merge enabled -> merged" "pr-merge: merged PR #7 as $MERGE_SHA" "$out"
expect_eq "auto-merge enabled -> requested once" 1 "$(ncalls "$AUTO")"
expect_contains "lock taken and released" "released the merge lock" "$out"

setup atonce
pulls "" "" "state=closed merged=true"
run_merge 7
expect_eq "merged at once by --auto -> exit 0" 0 "$rc"
expect_contains "merged at once -> merge sha" "pr-merge: merged PR #7 as $MERGE_SHA" "$out"

setup already
api_resp "$R/pulls/7" 200 "$(prj state=closed merged=true)"
run_merge 7
expect_eq "already merged -> exit 0" 0 "$rc"
expect_contains "already merged -> said so" "pr-merge: PR #7 already merged as $MERGE_SHA" "$out"
expect_eq "already merged -> no merge call" 0 "$(ncalls 'pr merge')"

echo "refusals"
refused() { # name needle [args...]
  local name=$1 needle=$2
  shift 2
  run_merge "$@"
  expect_eq "$name -> exit 2" 2 "$rc"
  expect_contains "$name -> refused" "$needle" "$out"
  expect_contains "$name -> nothing merged" "REFUSED PR #" "$out"
}
setup closed; api_resp "$R/pulls/7" 200 "$(prj state=closed)"
refused closed "refused: mergeable: state is closed" 7
setup draft; api_resp "$R/pulls/7" 200 "$(prj draft=true)"
refused draft "refused: mergeable: PR is a draft" 7
setup base; api_resp "$R/pulls/7" 200 "$(prj base=release)"
refused "wrong base" "refused: mergeable: base is release, not main" 7
setup freeze; api_resp "$FREEZE" 200 '{"name":"MERGE_FREEZE","value":"history rewrite in progress"}'
refused "freeze set" "refused: merge-freeze: MERGE_FREEZE is set: history rewrite in progress" 7
setup freeze500; api_resp "$FREEZE" 500 '{"message":"Server Error"}'
refused "freeze unreadable" "refused: merge-freeze: MERGE_FREEZE unreadable" 7
setup vars500; api_resp "$R/actions/variables?per_page=1" 500 '{"message":"Server Error"}'
refused "variables API error" "refused: merge-freeze: MERGE_FREEZE unreadable" 7
setup cifail
api_resp "$RUNS" 200 "$(ci_runs completed '"failure"')"
api_resp "$CHECKS" 200 "$(ci_checks failure)"
refused "ci failed" "refused: checks: ci is failure on ${HEAD_SHA:0:7}" 7
setup ff
refused "--ff" "refused: ff-protected: main is protected; squash only" --ff 7
expect_eq "refusals -> no merge call" 0 "$(ncalls 'pr merge')"

echo "freeze exemption"
setup allow7
api_resp "$FREEZE" 200 '{"name":"MERGE_FREEZE","value":"netpol break-glass (allow #7)"}'
pulls "" "" "state=closed merged=true"
run_merge 7
expect_eq "(allow #7) -> PR 7 merges" 0 "$rc"
expect_contains "(allow #7) -> logged" "MERGE_FREEZE is set (netpol break-glass (allow #7)); PR #7 is allowed" "$out"
api_resp "$R/pulls/8" 200 "$(prj)"
run_merge 8
expect_eq "(allow #7) -> PR 8 refused" 2 "$rc"
expect_contains "(allow #7) -> PR 8 reason" "MERGE_FREEZE is set: netpol break-glass (allow #7)" "$out"

echo "ci rerun"
setup rerun
api_seq "$RUNS" 200 "$(ci_runs in_progress)" 200 "$(ci_runs completed '"success"')"
api_resp "$CHECKS" 200 "$(ci_checks failure)"
run_merge --dry-run 7
expect_contains "rerun in progress, old ci failure -> pending" "refused: checks: ci is pending" "$out"
no "rerun in progress -> not failed" "ci is failure" "$out"
setup rerun-merge
api_seq "$RUNS" 200 "$(ci_runs in_progress)" 200 "$(ci_runs completed '"success"')"
pulls "" "" "" "state=closed merged=true"
run_merge 7
expect_eq "rerun passes -> merged" 0 "$rc"
expect_contains "rerun -> waited outside the lock" "waiting for ci on ${HEAD_SHA:0:7}" "$out"

echo "requesting the merge fails"
setup rc1-on
pulls "" "" "am=on" "state=closed merged=true"
rc=0; out=$(cd "$tmp/work" && FAKE_MERGE_RC=1 bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "--auto fails, then on at the head -> exit 0" 0 "$rc"
expect_contains "--auto fails, then on -> merged" "merged PR #7 as $MERGE_SHA" "$out"
expect_eq "--auto fails, then on -> no direct merge" 0 "$(ncalls 'pr merge 7 --repo ned-si/homelab --squash')"
setup rc1-direct
pulls "" "" "" "state=closed merged=true"
rc=0; out=$(cd "$tmp/work" && FAKE_MERGE_RC=1 bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "--auto fails, green and up to date -> direct merge, exit 0" 0 "$rc"
expect_eq "direct merge -> called" 1 "$(ncalls "pr merge 7 --repo ned-si/homelab --squash --match-head-commit $HEAD_SHA")"

echo "while waiting"
setup amoff
pulls "" "" ""
run_merge 7
expect_eq "auto-merge turned off by someone else -> exit 1" 1 "$rc"
expect_contains "auto-merge off -> said so" "auto-merge was turned off on PR #7; nothing merged" "$out"
setup amoff-behind
pulls "" "" ""
api_seq "$R/compare/main...$HEAD_SHA" 200 '{"behind_by":0,"base_commit":{"sha":"'"$OTHER_SHA"'"}}' \
  200 '{"behind_by":0,"base_commit":{"sha":"'"$OTHER_SHA"'"}}' 200 '{"behind_by":2,"base_commit":{"sha":"'"$OTHER_SHA"'"}}'
run_merge 7
expect_eq "auto-merge off on a behind PR -> exit 1" 1 "$rc"
no "auto-merge off on a behind PR -> no rebase" "rebasing" "$out"
expect_eq "auto-merge off on a behind PR -> not requested again" 1 "$(ncalls "$AUTO")"
expect_eq "auto-merge off on a behind PR -> nothing pushed" "$HEAD_SHA" "$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)"
setup moved
pulls "" "" "am=on head=$OTHER_SHA"
run_merge 7
expect_eq "head moved by someone else -> exit 1" 1 "$rc"
expect_contains "head moved -> said so" "head moved to ${OTHER_SHA:0:7} by someone else" "$out"
setup freeze-wait
pulls "" "" "am=on"
api_seq "$FREEZE" 404 '{}' 404 '{}' 404 '{}' 200 '{"name":"MERGE_FREEZE","value":"stop"}'
run_merge 7
expect_eq "freeze set while waiting -> exit 2" 2 "$rc"
expect_contains "freeze set while waiting -> reason" "refused: merge-freeze: MERGE_FREEZE is set: stop" "$out"
expect_eq "freeze set while waiting -> auto-merge off" 1 "$(ncalls 'pr merge 7 --repo ned-si/homelab --disable-auto')"
setup freeze-wait-500
pulls "" "" "am=on"
api_seq "$FREEZE" 404 '{}' 404 '{}' 404 '{}' 500 '{"message":"Server Error"}'
run_merge 7
expect_eq "freeze unreadable while waiting -> exit 2" 2 "$rc"
expect_contains "freeze unreadable while waiting -> reason" "MERGE_FREEZE unreadable" "$out"
expect_eq "freeze unreadable while waiting -> auto-merge off" 1 "$(ncalls 'pr merge 7 --repo ned-si/homelab --disable-auto')"

echo "reverts"
revert() { # <number> <created_at> [state]
  echo "{\"number\":$1,\"state\":\"${3:-open}\",\"created_at\":\"$2\",\"pull_request\":{\"url\":\"x\"}}"
}
reverts() { echo "[$(paste -sd , -)]"; } # revert lines on stdin -> the issues list
revert_ci() { # <number> <head sha> <workflow run status> [conclusion]: the revert's head and ci
  api_resp "$R/pulls/$1" 200 "$(prj head="$2")"
  api_resp "$R/actions/workflows/ci.yaml/runs?head_sha=$2&event=pull_request&per_page=1" 200 "$(ci_runs "$3" "${4:-null}")"
  [ -z "${4:-}" ] || api_resp "$R/commits/$2/check-runs?check_name=ci&per_page=100" 200 "$(ci_checks "${4//\"/}")"
}
RED_SHA=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
PENDING_SHA=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
setup revert-young
api_seq "$REVERTS" 200 "$(revert 990 2026-11-27T11:50:00Z | reverts)" 200 '[]'
revert_ci 990 "$PENDING_SHA" in_progress
pulls "" "" "" "state=closed merged=true"
run_merge 7
expect_eq "young revert, ci running -> waited, then merged" 0 "$rc"
expect_contains "young revert, ci running -> logged" "waiting for the revert #990" "$out"
setup revert-red
api_resp "$REVERTS" 200 "$(revert 993 2026-11-27T11:50:00Z | reverts)"
revert_ci 993 "$RED_SHA" completed '"failure"'
pulls "" "" "state=closed merged=true"
run_merge 7
expect_eq "young revert, ci failed -> merged" 0 "$rc"
expect_contains "young revert, ci failed -> logged" "ignoring revert #993: ci is failure on ${RED_SHA:0:7}" "$out"
no "young revert, ci failed -> not waited for" "waiting for the revert" "$out"
setup revert-red-and-pending
api_seq "$REVERTS" 200 "$({ revert 993 2026-11-27T11:55:00Z; revert 990 2026-11-27T11:50:00Z; } | reverts)" 200 '[]'
revert_ci 993 "$RED_SHA" completed '"failure"'
revert_ci 990 "$PENDING_SHA" in_progress
pulls "" "" "" "state=closed merged=true"
run_merge 7
expect_eq "a failed and a running revert -> waited, then merged" 0 "$rc"
expect_contains "a failed and a running revert -> the failed one skipped" "ignoring revert #993: ci is failure" "$out"
expect_contains "a failed and a running revert -> waits for the running one" "waiting for the revert #990" "$out"
setup revert-rerun
api_seq "$REVERTS" 200 "$(revert 993 2026-11-27T11:50:00Z | reverts)" 200 '[]'
revert_ci 993 "$RED_SHA" in_progress '"failure"'
pulls "" "" "" "state=closed merged=true"
run_merge 7
expect_eq "failed revert, ci rerun running -> waited, then merged" 0 "$rc"
expect_contains "failed revert, ci rerun running -> waits" "waiting for the revert #993" "$out"
setup revert-head-unreadable
api_resp "$REVERTS" 200 "$(revert 993 2026-11-27T11:50:00Z | reverts)"
api_resp "$R/pulls/993" 500 '{"message":"Server Error"}'
rc=0; out=$(cd "$tmp/work" && PR_MERGE_NOW_EPOCH=$NOW_EPOCH PR_MERGE_READ_RETRIES=2 bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "revert head unreadable -> exit 1" 1 "$rc"
expect_contains "revert head unreadable -> said so" "cannot read the head of revert #993" "$out"
expect_eq "revert head unreadable -> no pr merge" 0 "$(ncalls 'pr merge')"
setup revert-stale
api_resp "$REVERTS" 200 "$(revert 991 2026-11-27T10:40:00Z | reverts)"
pulls "" "" "state=closed merged=true"
run_merge 7
expect_eq "stale revert -> merged" 0 "$rc"
expect_contains "stale revert -> logged" "ignoring stale revert #991 (opened 2026-11-27T10:40:00Z)" "$out"
setup revert-closed
api_resp "$REVERTS" 200 "$(revert 992 2026-11-27T11:50:00Z closed | reverts)"
pulls "" "" "state=closed merged=true"
run_merge 7
expect_eq "closed revert -> merged" 0 "$rc"
no "closed revert -> not waited for" "waiting for the revert" "$out"
setup revert-freeze
api_resp "$REVERTS" 200 "$(revert 990 2026-11-27T11:50:00Z | reverts)"
revert_ci 990 "$PENDING_SHA" in_progress
api_seq "$FREEZE" 404 '{}' 404 '{}' 200 '{"name":"MERGE_FREEZE","value":"stop"}'
run_merge 7
expect_eq "freeze set during the revert wait -> exit 2" 2 "$rc"
expect_contains "freeze set during the revert wait -> reason" "MERGE_FREEZE is set: stop" "$out"
expect_eq "freeze set during the revert wait -> no pr merge" 0 "$(ncalls 'pr merge')"

echo "dry run"
setup dry
run_merge --dry-run 7
expect_eq "dry run -> exit 0" 0 "$rc"
expect_contains "dry run -> would merge" "would merge (squash) PR #7 at $HEAD_SHA" "$out"
expect_eq "dry run -> no merge call" 0 "$(ncalls 'pr merge')"
no "dry run -> no lock" "merge lock" "$out"
setup dry-pending
api_resp "$RUNS" 200 '{"workflow_runs":[]}'
run_merge --dry-run 7
expect_contains "dry run, no ci run -> refused" "refused: checks: ci is missing" "$out"
run_merge --dry-run
expect_eq "no PR number -> usage" 64 "$rc"
rc=0; out=$(cd "$tmp/work" && PR_MERGE_POLL=x bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "bad PR_MERGE_POLL -> usage" 64 "$rc"
rc=0; out=$(cd "$tmp/work" && PR_MERGE_REPO='a b' bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "bad PR_MERGE_REPO -> usage" 64 "$rc"
rc=0; out=$(cd "$tmp/work" && PR_MERGE_REMOTE=nope bash "$REPO_ROOT/scripts/pr-merge.sh" --dry-run 7 2>&1) || rc=$?
expect_eq "unknown remote -> exit 1" 1 "$rc"

echo "gh hints (#1793)"
HINT='hint: use this instead of polling:
    gh event listen --resource x'
setup hint
printf '%s\n' "$HINT" > "$FAKE_GH_DIR/stderr-hint"
pulls "" "" "am=on" "state=closed merged=true"
run_merge 7
expect_eq "hint on every call -> merged" 0 "$rc"
expect_contains "hint on every call -> merge sha" "merged PR #7 as $MERGE_SHA" "$out"
run_merge --dry-run 7
expect_eq "hint on every call, dry run -> exit 0" 0 "$rc"
setup hint-stdout
api_resp "$R/pulls/7" nostatus 'hint: use this instead of polling'
rc=0; out=$(cd "$tmp/work" && PR_MERGE_READ_RETRIES=3 bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "malformed value -> exit 1" 1 "$rc"
expect_contains "malformed value -> read error" "cannot read PR #7: unexpected value 'hint: use this instead of polling'" "$out"
expect_eq "malformed value -> READ_RETRIES reads" 3 "$(ncalls "api $R/pulls/7 ")"
setup hint-404
printf '%s\n' "$HINT" > "$FAKE_GH_DIR/stderr-hint"
api_resp "$R/pulls/7" stderr 'gh: Not Found (HTTP 404)'
rc=0; out=$(cd "$tmp/work" && PR_MERGE_READ_RETRIES=2 bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "hint and 404 -> exit 1" 1 "$rc"
expect_contains "hint and 404 -> the real error" "cannot read PR #7: gh: Not Found (HTTP 404)" "$out"
setup hint-agent
cat > "$FAKE_GH_DIR/agent-hint" <<'EOF'
hint: if you need to wait for this pull request to be reviewed, merged, or closed before continuing, use this instead of polling:
    gh event listen --resource https://github.com/ned-si/homelab/pull/7 --event com.github.pull_request.state.changed.v1
  - It prints the first event as a JSON line on stdout and exits; run it again to wait for the next one.
EOF
cp "$FAKE_GH_DIR/agent-hint" "$FAKE_GH_DIR/stderr-hint"
pulls "" "" "am=on" "state=closed merged=true"
TERM_PROGRAM=kiro TERM_PROGRAM_VERSION=1 run_merge 7
expect_eq "gh 2.106 agent hint (#1968) -> merged" 0 "$rc"
expect_contains "gh 2.106 agent hint -> merge sha" "merged PR #7 as $MERGE_SHA" "$out"
no "gh 2.106 agent hint -> no hint in the output" "event listen" "$out"
expect_eq "gh never sees TERM_PROGRAM" "" "$(cat "$FAKE_GH_DIR/term.log" 2>/dev/null || true)"

echo "rebase"
# main moves ahead: the PR head no longer contains origin/main.
git -C "$tmp/work" checkout -q main
echo c > "$tmp/work/c"
git -C "$tmp/work" add c
git -C "$tmp/work" commit -q -m "chore: c"
git -C "$tmp/work" push -q origin main
git -C "$tmp/work" checkout -q feature
main_c=$(git --git-dir="$ORIGIN" rev-parse refs/heads/main)

setup dry-behind
api_resp "$R/pulls/7" 200 "$(prj)"
run_merge --dry-run 7
expect_eq "dry run, behind -> exit 2" 2 "$rc"
expect_contains "dry run, behind -> rebase first" "refused: up-to-date: head does not contain main ${main_c:0:7}; rebase first" "$out"

setup signing
echo off > "$FAKE_GH_DIR/live"
cat > "$tmp/sign-stub" <<'EOF'
#!/bin/sh
echo "error: agent refused operation" >&2
exit 1
EOF
chmod +x "$tmp/sign-stub"
git -C "$tmp/work" config gpg.format ssh
git -C "$tmp/work" config commit.gpgsign true
git -C "$tmp/work" config user.signingkey "key::ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFakeKeyForTests t@example.invalid"
git -C "$tmp/work" config gpg.ssh.program "$tmp/sign-stub"
run_merge 7
git -C "$tmp/work" config commit.gpgsign false
expect_eq "signing refused -> exit 2" 2 "$rc"
expect_contains "signing refused -> Bitwarden" "refused: up-to-date: signing failed (Bitwarden locked?)" "$out"
expect_eq "signing refused -> nothing pushed" "$HEAD_SHA" "$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)"

setup prepush
mkdir -p "$tmp/hooks"
cat > "$tmp/hooks/pre-push" <<'EOF'
#!/bin/sh
echo "WRONG RENDERER: kubectl embeds kustomize v0.0.0"
exit 3
EOF
chmod +x "$tmp/hooks/pre-push"
git -C "$tmp/work" config core.hooksPath "$tmp/hooks"
run_merge 7
git -C "$tmp/work" config --unset core.hooksPath
expect_eq "pre-push hook fails -> exit 1" 1 "$rc"
expect_contains "pre-push hook fails -> its output" "WRONG RENDERER: kubectl embeds kustomize v0.0.0" "$out"
expect_contains "pre-push hook fails -> push status" "git push exited 1 (a failing pre-push hook prints above)" "$out"
no "pre-push hook fails -> not blamed on origin" "changed on origin" "$out"
expect_eq "pre-push hook fails -> nothing pushed" "$HEAD_SHA" "$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)"

setup lease
git --git-dir="$ORIGIN" update-ref refs/heads/feature "$main_c"
run_merge 7
git --git-dir="$ORIGIN" update-ref refs/heads/feature "$HEAD_SHA"
expect_eq "branch moved on origin -> exit 1" 1 "$rc"
expect_contains "branch moved on origin -> said so" "cannot push the rebased feature: it changed on origin" "$out"

setup rebase
echo on > "$FAKE_GH_DIR/live"
run_merge 7
expect_eq "behind -> rebased and merged" 0 "$rc"
expect_contains "behind -> rebasing" "pr-merge: rebasing feature onto origin/main ${main_c:0:7}" "$out"
new=$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)
expect_contains "behind -> pushed" "pr-merge: pushed feature at $new" "$out"
expect_contains "behind -> auto-merge still on" "pr-merge: auto-merge already on for PR #7" "$out"
expect_eq "behind -> auto-merge not requested again" 0 "$(ncalls 'pr merge')"
expect_contains "behind -> merged" "merged PR #7 as $MERGE_SHA" "$out"
if git --git-dir="$ORIGIN" merge-base --is-ancestor "$main_c" refs/heads/feature; then
  ok "behind -> pushed branch contains main"
else
  bad "behind -> pushed branch contains main"
fi
expect_eq "behind -> rebase worktree removed" 1 "$(git -C "$tmp/work" worktree list | wc -l | tr -d ' ')"
expect_contains "strict -> rebase mode always" "pr-merge: rebase mode: always" "$out"

echo "not strict (docs/decisions.md#merging-without-an-up-to-date-branch)"
# The head is still one commit behind main.
git --git-dir="$ORIGIN" update-ref refs/heads/feature "$HEAD_SHA"
nostrict() { setup "$1"; strict false; }

nostrict green-behind
pulls "" "" "am=on" "state=closed merged=true"
run_merge 7
expect_eq "green, behind, no conflict -> merged" 0 "$rc"
expect_contains "not strict -> rebase mode conflict" "pr-merge: rebase mode: conflict" "$out"
no "green, behind -> no rebase" "rebasing" "$out"
expect_eq "green, behind -> auto-merge at the green head" 1 "$(ncalls "$AUTO")"
expect_eq "green, behind -> nothing pushed" "$HEAD_SHA" "$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)"
no "green, behind -> no wait for ci" "waiting for ci" "$out"

nostrict dry-green-behind
run_merge --dry-run 7
expect_eq "dry run, green, behind -> would merge" 0 "$rc"
expect_contains "dry run, green, behind -> at the head" "would merge (squash) PR #7 at $HEAD_SHA" "$out"
: > "$FAKE_GH_DIR/calls.log"
rc=0; out=$(cd "$tmp/work" && PR_MERGE_REBASE=always bash "$REPO_ROOT/scripts/pr-merge.sh" --dry-run 7 2>&1) || rc=$?
expect_eq "PR_MERGE_REBASE=always overrides protection -> exit 2" 2 "$rc"
expect_contains "PR_MERGE_REBASE=always -> rebase first" "refused: up-to-date: head does not contain main ${main_c:0:7}; rebase first" "$out"
no "PR_MERGE_REBASE set -> protection not read" "$PROT" "$(calls)"
rc=0; out=$(cd "$tmp/work" && PR_MERGE_REBASE=never bash "$REPO_ROOT/scripts/pr-merge.sh" 7 2>&1) || rc=$?
expect_eq "bad PR_MERGE_REBASE -> usage" 64 "$rc"

nostrict dry-dirty; api_resp "$R/pulls/7" 200 "$(prj mergeable=false mstate=dirty)"
refused "dry run, conflict" "refused: up-to-date: head conflicts with main ${main_c:0:7}; rebase first" --dry-run 7
nostrict dry-behind-state; api_resp "$R/pulls/7" 200 "$(prj mstate=behind)"
refused "dry run, merge state behind" "refused: up-to-date: GitHub requires the head to contain main ${main_c:0:7}; rebase first" --dry-run 7
nostrict dry-no-ci; api_resp "$RUNS" 200 '{"workflow_runs":[]}'
refused "dry run, behind without ci" "refused: up-to-date: no ci on the head, which does not contain main ${main_c:0:7}; rebase first" --dry-run 7
nostrict dry-unknown; api_resp "$R/pulls/7" 200 "$(prj mergeable=null mstate=unknown)"
run_merge --dry-run 7
expect_eq "dry run, mergeability not computed yet -> would merge" 0 "$rc"

nostrict pending-behind
api_seq "$RUNS" 200 "$(ci_runs in_progress)" 200 "$(ci_runs completed '"success"')"
pulls "" "" "" "am=on" "state=closed merged=true"
run_merge 7
expect_eq "ci running, behind, no conflict -> merged" 0 "$rc"
expect_contains "ci running, behind -> waited outside the lock" "waiting for ci on ${HEAD_SHA:0:7}" "$out"
no "ci running, behind -> no rebase" "rebasing" "$out"

nostrict foreign
pulls "user=renovate" "user=renovate" "user=renovate am=on" "user=renovate state=closed merged=true"
run_merge 7
expect_eq "someone else's branch, behind, no conflict -> merged" 0 "$rc"
no "someone else's branch -> not refused" "refused" "$out"
nostrict foreign-dirty
api_resp "$R/pulls/7" 200 "$(prj user=renovate mergeable=false mstate=dirty)"
refused "someone else's branch with a conflict" "refused: up-to-date: head conflicts with main ${main_c:0:7} and the branch is not ours to rebase (author renovate)" 7

nostrict conflict
echo on > "$FAKE_GH_DIR/live"
echo dirty > "$FAKE_GH_DIR/live-mstate"
echo 4 > "$FAKE_GH_DIR/live-merge-at"
touch "$FAKE_GH_DIR/live-ci-pending"
run_merge 7
new=$(git --git-dir="$ORIGIN" rev-parse refs/heads/feature)
expect_eq "conflict -> rebased and merged" 0 "$rc"
expect_contains "conflict -> rebasing, with the reason" "pr-merge: rebasing feature onto origin/main ${main_c:0:7} (head conflicts with main ${main_c:0:7})" "$out"
expect_contains "conflict -> pushed" "pr-merge: pushed feature at $new" "$out"
expect_contains "rebased head, ci running -> waits outside the lock" "waiting for ci on ${new:0:7} outside the merge lock; auto-merge stays on" "$out"
expect_eq "rebased head, ci running -> lock released before the merge" \
  "pr-merge: released the merge lock|pr-merge: merged PR #7 as $MERGE_SHA" \
  "$(grep -E '^pr-merge: (released the merge lock|merged PR)' <<<"$out" | paste -sd '|' -)"
check_lock=$(git -C "$tmp/work" rev-parse --git-common-dir)/pr-merge.lock
expect_eq "conflict -> no lock left" no "$([ -e "$check_lock" ] && echo yes || echo no)"
git --git-dir="$ORIGIN" update-ref refs/heads/feature "$HEAD_SHA"

nostrict prot-404; api_resp "$PROT" 404
refused "protection unreadable -> rebase whenever behind" "refused: up-to-date: head does not contain main ${main_c:0:7}; rebase first" --dry-run 7
expect_contains "protection unreadable -> said so" "cannot read whether main requires up-to-date branches" "$out"

echo "no porcelain"
expect_eq "no gh pr view or gh pr checks" "" \
  "$(grep -nE 'gh pr (view|checks)' "$REPO_ROOT/scripts/pr-merge.sh" "$REPO_ROOT/scripts/lib/merge_lock.sh" || true)"
expect_eq "no 2>&1 on a gh call" "" \
  "$(grep -nE '(^|[^A-Za-z0-9_])gh [^|]*2>&1' "$REPO_ROOT/scripts/pr-merge.sh" "$REPO_ROOT/scripts/lib/merge_lock.sh" || true)"

finish
