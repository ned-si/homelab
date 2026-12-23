#!/bin/bash
# test_renovate_next.sh -- scripts/ci/renovate-next.sh against a fake `gh`:
# the pull request list comes from $FAKE/prs.json (open `auto-rollback`
# pull requests from $FAKE/rollback.json, every author's from
# $FAKE/all.json), `behind_by` from $FAKE/behind/<sha>, the `ci` runs of a
# head from $FAKE/runs/<sha> and the renovate-render runs of a branch from
# $FAKE/render/<branch, / as _> (none by default), the merge state of a pull
# request from $FAKE/mstate/<n> (one line per read, the last repeats;
# `behind` by default, as under strict), and a PATCH writes its JSON input to
# $FAKE/patch-<n>.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=tests/bash/lib.sh
. "$HERE/lib.sh"
NEXT="$REPO_ROOT/scripts/ci/renovate-next.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
FAKE="$tmp/fake"
mkdir -p "$FAKE/behind" "$FAKE/runs" "$FAKE/render" "$FAKE/mstate"
echo '{"workflow_runs":[]}' >"$FAKE/runs/none"
echo '{"workflow_runs":[]}' >"$FAKE/render/none"
cat >"$tmp/gh" <<'EOF'
#!/bin/bash
set -euo pipefail
case "$1 $2" in
  "pr list")
    case "$*" in
      *"--label auto-rollback"*) jq -r "${@: -1}" "$FAKE/rollback.json" ;;
      *"--author app/renovate"*) cat "$FAKE/prs.json" ;;
      *) jq -r "${@: -1}" "$FAKE/all.json" ;;
    esac
    ;;
  "api repos/o/r/compare/"*) sha=${2##*...}; cat "$FAKE/behind/$sha" ;;
  "api repos/o/r/pulls/"*)
    n=${2##*/}
    f="$FAKE/mstate/$n"
    st=behind
    if [ -e "$f" ]; then
      i=$(( $(cat "$f.n" 2>/dev/null || echo 0) + 1 ))
      echo "$i" >"$f.n"
      st=$(sed -n "${i}p" "$f")
      [ -n "$st" ] || st=$(tail -n 1 "$f")
    fi
    jq -n --arg s "$st" '{mergeable_state: $s}' | jq -r "${@: -1}"
    ;;
  "api repos/o/r/actions/workflows/ci.yaml/runs?"*)
    q=${2#*head_sha=}
    f="$FAKE/runs/${q%%&*}"
    [ -e "$f" ] || f="$FAKE/runs/none"
    jq -r "${@: -1}" "$f"
    ;;
  "api repos/o/r/actions/workflows/renovate-render.yaml/runs?"*)
    q=${2#*branch=}
    q=${q%%&*}
    f="$FAKE/render/${q//\//_}"
    [ -e "$f" ] || f="$FAKE/render/none"
    jq -r "${@: -1}" "$f"
    ;;
  "pr merge") echo "$*" >"$FAKE/merge-$3" ;;
  "pr comment") echo "$*" >"$FAKE/comment-$3" ;;
  "api -X")
    n=${4##*/}
    cat >"$FAKE/patch-$n"
    echo '{}'
    ;;
  *) echo "fake gh: unexpected $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$tmp/gh"
export FAKE

BOX='- [ ] <!-- rebase-check -->If you want to rebase/retry this PR, check this box'
TICKED='- [x] <!-- rebase-check -->If you want to rebase/retry this PR, check this box'

# pr <number> <created> <sha> <ci: SUCCESS|FAILURE|IN_PROGRESS|none> [ticked] [draft] [manual] [label]
pr() {
  local body draft=false am='{"enabledAt":"x"}' checks
  case "$4" in
    none) checks='[]' ;;
    SUCCESS | FAILURE) checks="[{\"name\":\"ci\",\"status\":\"COMPLETED\",\"conclusion\":\"$4\"}]" ;;
    *) checks="[{\"name\":\"ci\",\"status\":\"$4\",\"conclusion\":\"\"}]" ;;
  esac
  body=$BOX
  [ "${5:-}" = ticked ] && body=$TICKED
  [ "${6:-}" = draft ] && draft=true
  [ "${7:-}" = manual ] && am=null
  local labels='[]'
  [ -n "${8:-}" ] && labels="[{\"name\":\"$8\"}]"
  jq -n --argjson n "$1" --arg c "$2" --arg s "$3" --arg b "intro
$body
outro" --argjson d "$draft" --argjson a "$am" --argjson k "$checks" --argjson l "$labels" \
    '{number: $n, createdAt: $c, headRefName: "renovate/pr-\($n)", headRefOid: $s, body: $b, isDraft: $d, autoMergeRequest: $a, statusCheckRollup: $k, labels: $l}'
}
setup() { # <pr json>...
  rm -f "$FAKE"/patch-* "$FAKE"/merge-* "$FAKE"/comment-* "$FAKE"/mstate/*
  jq -s . <<<"$*" >"$FAKE/prs.json"
  echo '[]' >"$FAKE/rollback.json"
  echo '[]' >"$FAKE/all.json"
}
# agent <n> <sha> <login> <draft> <am:on|off> <checks-json>: an open pull
# request as the all-authors list returns it.
agent() {
  local am=null
  [ "$5" = on ] && am='{"enabledAt":"x"}'
  jq -n --argjson n "$1" --arg s "$2" --arg l "$3" --argjson d "$4" --argjson a "$am" --argjson k "$6" \
    '{number: $n, author: {login: $l}, isDraft: $d, autoMergeRequest: $a, headRefOid: $s, statusCheckRollup: $k}'
}
agents() { jq -s . <<<"$*" >"$FAKE/all.json"; } # <agent json>...
cr() { # <workflow> <name> <status>: one check run
  jq -n --arg w "$1" --arg n "$2" --arg s "$3" '{__typename: "CheckRun", workflowName: $w, name: $n, status: $s}'
}
behind() { echo "$2" >"$FAKE/behind/$1"; }
run() { REPO=o/r GH="$tmp/gh" NOW="${NOW:-3 10}" MERGE_STATE_WAIT=0 "$NEXT" 2>&1; }
mstate() { printf '%s\n' "${@:2}" >"$FAKE/mstate/$1"; } # <n> <state per read>...

echo "renovate-next"

behind a1 3
behind b2 2
behind c3 0

setup "$(pr 12 2026-10-02 b2 SUCCESS)" "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "the oldest behind pull request gets the rebase" "#11: rebase requested" "$(run)"
expect_contains "its box is ticked" "$TICKED" "$(jq -r .body "$FAKE/patch-11")"
expect_eq "the rest of the body is kept" "intro" "$(jq -r '.body | split("\n")[0]' "$FAKE/patch-11")"
expect_eq "no other pull request is touched" "no" "$([ -e "$FAKE/patch-12" ] && echo yes || echo no)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 13 2026-10-03 c3 IN_PROGRESS)"
expect_eq "an up-to-date pull request with ci running holds the train" "#13: up to date, ci IN_PROGRESS; waiting" "$(run)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 13 2026-10-03 c3 none)"
expect_eq "an up-to-date pull request without ci yet holds the train" "#13: up to date, ci MISSING; waiting" "$(run)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 12 2026-10-02 b2 SUCCESS ticked)"
expect_eq "a requested rebase holds the train" "#12: rebase already requested; waiting" "$(run)"

setup "$(pr 11 2026-10-01 a1 FAILURE)" "$(pr 12 2026-10-02 b2 SUCCESS)"
expect_eq "a failed ci is skipped, the next one goes" "#12: rebase requested" "$(run)"

setup "$(pr 11 2026-10-01 a1 SUCCESS x draft)"
expect_eq "drafts are left alone" "no Renovate pull request to merge" "$(run)"

setup "$(pr 10 2026-09-30 a1 SUCCESS x x manual)"
expect_eq "auto-merge turned on, then rebased" "#10: auto-merge turned on
#10: rebase requested" "$(run)"
expect_eq "squash auto-merge" "pr merge 10 --repo o/r --auto --squash" "$(cat "$FAKE/merge-10")"

setup "$(pr 10 2026-09-30 a1 SUCCESS x x manual no-automerge)" "$(pr 12 2026-10-02 b2 SUCCESS)"
expect_eq "no-automerge is left alone" "#12: rebase requested" "$(run)"
expect_eq "no-automerge gets no auto-merge" "no" "$([ -e "$FAKE/merge-10" ] && echo yes || echo no)"

setup "$(pr 10 2026-09-30 a1 SUCCESS x x x automerge-weekdays)" "$(pr 12 2026-10-02 b2 SUCCESS)"
expect_eq "automerge-weekdays waits outside the window" "#12: rebase requested" "$(NOW='6 10' run)"
expect_eq "automerge-weekdays goes inside the window" "#10: rebase requested" "$(NOW='2 16' run)"
expect_eq "automerge-weekdays waits in the evening" "#12: rebase requested" "$(NOW='2 17' run)"

setup "$(pr 13 2026-10-03 c3 FAILURE)"
expect_eq "nothing behind and nothing running: nothing to do" \
  "nothing to rebase: every pull request is up to date, failed ci or merges as it is" "$(run)"

# Without strict (docs/decisions.md#merging-without-an-up-to-date-branch):
# a pull request behind main that GitHub can merge as it is gets no tick.
setup "$(pr 12 2026-10-02 b2 SUCCESS)" "$(pr 11 2026-10-01 a1 SUCCESS)"
mstate 11 clean
mstate 12 clean
expect_eq "not strict: behind and clean, no tick" "#11: behind main, GitHub can merge it as it is (clean); skipped
#12: behind main, GitHub can merge it as it is (clean); skipped
nothing to rebase: every pull request is up to date, failed ci or merges as it is" "$(run)"
expect_eq "not strict: no patch" "no" "$([ -e "$FAKE/patch-11" ] || [ -e "$FAKE/patch-12" ] && echo yes || echo no)"
setup "$(pr 12 2026-10-02 b2 SUCCESS)" "$(pr 11 2026-10-01 a1 IN_PROGRESS)"
mstate 11 blocked
mstate 12 dirty
expect_eq "not strict: ci running is left alone, a conflict gets the tick" "#11: behind main, GitHub can merge it as it is (blocked); skipped
#12: rebase requested" "$(run)"
setup "$(pr 11 2026-10-01 a1 SUCCESS)"
mstate 11 unknown unknown clean
expect_eq "merge state read until GitHub knows it" "#11: behind main, GitHub can merge it as it is (clean); skipped
nothing to rebase: every pull request is up to date, failed ci or merges as it is" "$(run)"
setup "$(pr 11 2026-10-01 a1 SUCCESS)"
mstate 11 unknown
expect_eq "merge state still unknown after the reads: ticked as under strict" "#11: rebase requested" "$(run)"
expect_eq "merge state read MERGE_STATE_READS times" 5 "$(cat "$FAKE/mstate/11.n")"

setup "$(pr 13 2026-10-03 c3 SUCCESS)" "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "an up-to-date green pull request does not block (auto-merge owns it)" "#11: rebase requested" "$(run)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "dry run changes nothing" "#11: would request a rebase (dry run)" "$(DRY_RUN=1 run)"
expect_eq "dry run wrote no patch" "no" "$([ -e "$FAKE/patch-11" ] && echo yes || echo no)"

# #2095: a head whose `ci` runs all completed without the `ci` check (a run
# left `action_required`) never gets one once the renovate-render run that
# made it has ended; waiting for it stalled the train. Offsets of #1958 on
# 2026-12-02: render commit and its held `ci` run at 19:42:53Z (t0), the
# renovate-render run that made it failed at t0+2, next trigger at t0+9.
ci_runs() { # <sha> <status> <conclusion>...: one run per conclusion, the first the newest
  local sha=$1 status=$2 c i=0 out=
  shift 2
  for c in "$@"; do
    out="$out${out:+,}{\"status\":\"$status\",\"conclusion\":\"$c\",\"created_at\":\"2026-12-02T19:4$((2 - i)):53Z\"}"
    i=$((i + 1))
  done
  echo "{\"workflow_runs\":[$out]}" >"$FAKE/runs/$sha"
}
render_runs() { # <pr> <status> <conclusion>: the renovate-render run of its branch
  echo "{\"workflow_runs\":[{\"status\":\"$2\",\"conclusion\":\"$3\",\"created_at\":\"2026-12-02T19:42:20Z\"}]}" \
    >"$FAKE/render/renovate_pr-$1"
}
skipped="#13: ci ended without a result on its head (action_required); skipped"
ci_runs c3 completed action_required
setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 13 2026-10-03 c3 none)"
render_runs 13 in_progress ""
expect_eq "t0+1: ci held, renovate-render still approving: waiting" \
  "#13: up to date, ci MISSING; waiting" "$(run)"
render_runs 13 completed failure
expect_eq "t0+9: ci held, renovate-render failed at t0+2: skipped, the next one rebased" "$skipped
#11: rebase requested" "$(run)"
render_runs 13 completed success
expect_eq "renovate-render ended without approving: skipped" "$skipped
#11: rebase requested" "$(run)"
render_runs 13 queued ""
expect_eq "renovate-render queued on the branch: waiting" "#13: up to date, ci MISSING; waiting" "$(run)"
rm -f "$FAKE/render/renovate_pr-13"
ci_runs c3 completed action_required cancelled
expect_eq "the newest run names the conclusion" "$skipped
#11: rebase requested" "$(run)"
ci_runs c3 in_progress x
expect_eq "approved, ci running: waiting" "#13: up to date, ci MISSING; waiting" "$(run)"
behind f6 2
ci_runs f6 completed action_required
setup "$(pr 13 2026-10-03 f6 none)" "$(pr 14 2026-10-04 a1 none)"
expect_eq "behind with a dead ci: skipped like a failure, not rebased" "$skipped
#14: rebase requested" "$(run)"
rm -f "$FAKE/runs/c3" "$FAKE/runs/f6"

# Release age pending: commented once, no auto-merge, no rebase.
young() { # <pr json> <state> [commented]: add the stability status (and the comment)
  local c='[]'
  [ "${3:-}" = commented ] && c='[{"body":"x <!-- renovate-next:release-age -->"}]'
  jq --arg s "$2" --argjson c "$c" '.statusCheckRollup += [{"context":"renovate/stability-days","state":$s}] | .comments = $c' <<<"$1"
}
setup "$(young "$(pr 10 2026-09-30 a1 SUCCESS x x manual)" PENDING)" "$(pr 12 2026-10-02 b2 SUCCESS)"
expect_eq "release age pending: comment, then the next one" "#10: commented: waiting for its release age
#12: rebase requested" "$(run)"
expect_eq "release age pending: no auto-merge" "no" "$([ -e "$FAKE/merge-10" ] && echo yes || echo no)"
expect_contains "the comment says why" "minimumReleaseAge" "$(cat "$FAKE/comment-10")"
setup "$(young "$(pr 10 2026-09-30 a1 SUCCESS x x manual)" PENDING commented)"
expect_eq "commented once" "no Renovate pull request to merge" "$(run)"
setup "$(young "$(pr 10 2026-09-30 a1 SUCCESS x x manual)" SUCCESS commented)"
expect_eq "release age passed: it joins the train" "#10: auto-merge turned on
#10: rebase requested" "$(run)"

# Paused by pr-merge (RENOVATE_TRAIN_PAUSED): no tick, auto-merge left as it
# is (the workflow token cannot turn it off, #960), exit 0.
pause_at=2026-11-02T10:00:00Z
pause_epoch=$(jq -rn --arg t "$pause_at" '$t | fromdateiso8601')
paused_run() { # <minutes since the pause>
  RENOVATE_TRAIN_PAUSED="907 $pause_at" NOW_EPOCH=$((pause_epoch + $1 * 60)) run
}
setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 12 2026-10-02 b2 SUCCESS x x manual)"
expect_eq "paused: nothing rebased" "paused by pr-merge (907 $pause_at); nothing rebased" "$(paused_run 5)"
rc=0
paused_run 5 >/dev/null || rc=$?
expect_eq "paused: exits 0" 0 "$rc"
expect_eq "paused: auto-merge not turned off" "no" "$([ -e "$FAKE/merge-11" ] && echo yes || echo no)"
expect_eq "paused: no rebase requested" "no" "$([ -e "$FAKE/patch-11" ] && echo yes || echo no)"
expect_eq "paused: no auto-merge turned on" "no" "$([ -e "$FAKE/merge-12" ] && echo yes || echo no)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "paused at 90 min: still paused" "paused by pr-merge (907 $pause_at); nothing rebased" "$(paused_run 90)"

setup "$(pr 11 2026-10-01 a1 SUCCESS x x manual)"
expect_eq "stale pause: ignored, the train runs" "pause by PR #907 since $pause_at is older than 90 min; ignored
#11: auto-merge turned on
#11: rebase requested" "$(paused_run 91)"
expect_eq "stale pause: auto-merge back on" "pr merge 11 --repo o/r --auto --squash" "$(cat "$FAKE/merge-11")"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "pause without a time: paused" "paused by pr-merge (by hand); nothing rebased" \
  "$(RENOVATE_TRAIN_PAUSED='by hand' run)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
expect_eq "paused dry run: changes nothing" "paused by pr-merge (907 $pause_at); nothing rebased" \
  "$(DRY_RUN=1 paused_run 5)"
expect_eq "paused dry run: no call" "no" "$([ -e "$FAKE/merge-11" ] && echo yes || echo no)"

setup "$(pr 11 2026-10-01 a1 SUCCESS x x manual)"
expect_eq "resumed (no variable): auto-merge back on" "#11: auto-merge turned on
#11: rebase requested" "$(RENOVATE_TRAIN_PAUSED='' run)"

# Open auto-rollback revert (#1003): no tick, no auto-merge, exit 0.
setup "$(pr 11 2026-10-01 a1 SUCCESS)" "$(pr 12 2026-10-02 b2 SUCCESS x x manual)"
echo '[{"number":990}]' >"$FAKE/rollback.json"
expect_eq "open revert: held" "held by open auto-rollback revert #990; nothing rebased" "$(run)"
rc=0
run >/dev/null || rc=$?
expect_eq "open revert: exits 0" 0 "$rc"
expect_eq "open revert: no rebase requested" "no" "$([ -e "$FAKE/patch-11" ] && echo yes || echo no)"
expect_eq "open revert: no auto-merge turned on" "no" "$([ -e "$FAKE/merge-12" ] && echo yes || echo no)"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
echo '[{"number":990},{"number":991}]' >"$FAKE/rollback.json"
expect_eq "two open reverts: both named" "held by open auto-rollback revert #990 #991; nothing rebased" "$(run)"

# Another pull request in flight: auto-merge on, up to date, a `ci` workflow
# check run unfinished (the aggregate `ci` job does not exist yet).
behind d4 0
behind e5 2
lint_running="[$(cr ci lint IN_PROGRESS)]"
any() { local f; for f in "$FAKE/$1"-*; do [ -e "$f" ] && { echo yes; return; }; done; echo no; } # <prefix>
held="held by #20 (auto-merge on, up to date, ci running); nothing rebased"
setup "$(young "$(pr 10 2026-09-30 a1 SUCCESS x x manual)" PENDING)" "$(pr 11 2026-10-01 a1 SUCCESS)"
agents "$(agent 20 d4 nedsi false on "$lint_running")"
expect_eq "in flight: held" "$held" "$(run)"
rc=0
run >/dev/null || rc=$?
expect_eq "in flight: exits 0" 0 "$rc"
expect_eq "in flight: no rebase requested" "no" "$(any patch)"
expect_eq "in flight: no auto-merge turned on" "no" "$(any merge)"
expect_eq "in flight: no comment" "no" "$(any comment)"

not_held() { # <name> <agent json>
  setup "$(pr 11 2026-10-01 a1 SUCCESS)"
  agents "$2"
  expect_eq "not held: $1" "#11: rebase requested" "$(run)"
}
not_held "every ci check run completed" \
  "$(agent 20 d4 nedsi false on "[$(cr ci lint COMPLETED), $(cr ci ci COMPLETED)]")"
not_held "behind main" "$(agent 20 e5 nedsi false on "$lint_running")"
not_held "a draft" "$(agent 20 d4 nedsi true on "$lint_running")"
not_held "auto-merge off" "$(agent 20 d4 nedsi false off "$lint_running")"
not_held "a Renovate pull request" "$(agent 20 d4 app/renovate false on "$lint_running")"
not_held "another workflow's check run" \
  "$(agent 20 d4 nedsi false on "[$(cr scorecard analysis IN_PROGRESS), $(cr ci ci COMPLETED)]")"

setup "$(pr 11 2026-10-01 a1 SUCCESS)"
agents "$(agent 20 d4 nedsi false on "$lint_running")"
echo '[{"number":990}]' >"$FAKE/rollback.json"
expect_eq "open revert and in flight: the revert hold wins" \
  "held by open auto-rollback revert #990; nothing rebased" "$(run)"

finish
