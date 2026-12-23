#!/bin/bash
# renovate-next.sh -- rebase the next Renovate pull request, and only that one.
#
# While main requires a strict `ci`, only an up-to-date pull request merges.
# Renovate rebases on conflicts only (`rebaseWhen: conflicted`); this script,
# run by .github/workflows/renovate-next.yaml after each push to main, after
# each finished `ci` or renovate-render run and every 30 minutes, ticks the
# rebase checkbox of one pull request at a time, so CI runs once per merge.
# Without strict, a pull request behind main merges as it is, and only one
# that GitHub cannot merge gets the tick
# (docs/decisions.md#merging-without-an-up-to-date-branch).
#
# Candidates: open, not draft, by Renovate, oldest first; auto-merge is turned
# on where Renovate did not (#837). Skipped: label `no-automerge`, label
# `automerge-weekdays` outside Monday-Friday 9:00-16:59 Europe/Zurich, a
# pending `renovate/stability-days` (one comment says so), and a head whose
# `ci` runs all completed without the `ci` check while no renovate-render run
# of its branch is left to approve them (a run left `action_required`, #2095).
#
#   1. A rebase is requested, or an up-to-date pull request's `ci` is queued
#      or running: do nothing.
#   2. Otherwise tick the oldest pull request behind main whose `ci` did not
#      fail and whose merge state is `behind` (strict) or `dirty` (a
#      conflict), or still `unknown` after MERGE_STATE_READS reads.
#
# Paused while RENOVATE_TRAIN_PAUSED (a manual pause, "<pr> <utc time>"; no
# time: until deleted) is younger than PAUSE_STALE_MIN
# (90) minutes; GitHub auto-merge stays as it is (#960). Held the same way
# while a pull request labelled `auto-rollback` is open (#1003), and while
# another pull request is in flight: not Renovate's, not a draft, auto-merge
# on, up to date, a check run of the `ci` workflow not completed.
#
# Prints one line per auto-merge turned on and per head skipped for its
# `ci`, then one line, what it did and why. Environment: REPO (owner/name),
# GH (default gh), DRY_RUN (1: decide, change nothing),
# RENOVATE_TRAIN_PAUSED (the variable's value), PAUSE_STALE_MIN,
# MERGE_STATE_READS (5), MERGE_STATE_WAIT (3 s between them),
# NOW (`<weekday 1-7> <hour>`, default the time in
# Europe/Zurich) and NOW_EPOCH (default now; both for tests). Needs gh and jq.
set -euo pipefail

: "${REPO:?}"
GH=${GH:-gh}
DRY_RUN=${DRY_RUN:-0}
BOX='- [ ] <!-- rebase-check -->'
TICKED='- [x] <!-- rebase-check -->'

NOW=${NOW:-$(TZ=Europe/Zurich date +'%u %H')}
read -r dow hour <<<"$NOW"
weekdays=false
if [ "$dow" -le 5 ] && [ "$((10#$hour))" -ge 9 ] && [ "$((10#$hour))" -le 16 ]; then weekdays=true; fi

prs=$($GH pr list --repo "$REPO" --author app/renovate --state open --limit 100 \
  --json number,isDraft,autoMergeRequest,createdAt,headRefName,headRefOid,body,statusCheckRollup,labels,comments)

behind() { # <sha>: commits on main that the head does not have
  $GH api "repos/$REPO/compare/main...$1" --jq .behind_by
}

# needs_update <number>: GitHub cannot merge the pull request as it is. The
# token cannot read branch protection; the merge state `behind` exists only
# while main is strict. GitHub computes the state on the first read.
MERGE_STATE_READS=${MERGE_STATE_READS:-5}
MERGE_STATE_WAIT=${MERGE_STATE_WAIT:-3}
needs_update() {
  local state=unknown i=0
  while [ "$i" -lt "$MERGE_STATE_READS" ]; do
    i=$((i + 1))
    state=$($GH api "repos/$REPO/pulls/$1" --jq '.mergeable_state // "unknown"') || state=unknown
    [ "$state" = unknown ] || break
    [ "$i" -ge "$MERGE_STATE_READS" ] || sleep "$MERGE_STATE_WAIT"
  done
  case "$state" in
    behind | dirty | unknown) return 0 ;;
  esac
  echo "#$1: behind main, GitHub can merge it as it is ($state); skipped"
  return 1
}

PAUSED=${RENOVATE_TRAIN_PAUSED:-}
PAUSE_STALE_MIN=${PAUSE_STALE_MIN:-90}
NOW_EPOCH=${NOW_EPOCH:-$(date +%s)}

# ci_dead <sha> <branch>: every `ci` run on the head completed, and no
# renovate-render run of the branch is still going; prints the newest
# conclusion. A render commit's runs wait as completed `action_required`
# until the renovate-render run that made it approves them; once that run
# has ended, nothing else will. A failed read is not dead: wait as before.
ci_dead() {
  local conclusion render
  conclusion=$($GH api "repos/$REPO/actions/workflows/ci.yaml/runs?head_sha=$1&per_page=20" \
    --jq '.workflow_runs | if length == 0 then "none"
      elif all(.[]; .status == "completed") then (max_by(.created_at) | .conclusion // "none")
      else "running" end') || return 1
  case "$conclusion" in none | running | "") return 1 ;; esac
  render=$($GH api "repos/$REPO/actions/workflows/renovate-render.yaml/runs?branch=$2&per_page=20" \
    --jq '[.workflow_runs[] | select(.status != "completed")] | length') || return 1
  [ "$render" = 0 ] || return 1
  echo "$conclusion"
}
if [ -n "$PAUSED" ]; then
  read -r pause_pr pause_at _ <<<"$PAUSED"
  # No parseable time (set by hand): paused until deleted.
  since=$(jq -rn --arg t "${pause_at:-}" 'try ($t | fromdateiso8601) catch empty')
  if [ -n "$since" ] && [ $((NOW_EPOCH - since)) -gt $((PAUSE_STALE_MIN * 60)) ]; then
    echo "pause by PR #$pause_pr since $pause_at is older than $PAUSE_STALE_MIN min; ignored"
  else
    echo "paused by pr-merge ($PAUSED); nothing rebased"
    exit 0
  fi
fi
# An open revert waits for its ci on main; moving main restarts it (#1003).
rollback=$($GH pr list --repo "$REPO" --label auto-rollback --state open --limit 10 \
  --json number --jq '[.[].number | "#\(.)"] | join(" ")')
if [ -n "$rollback" ]; then
  echo "held by open auto-rollback revert $rollback; nothing rebased"
  exit 0
fi
# Another pull request about to merge: a rebase now would move main under it.
inflight=$($GH pr list --repo "$REPO" --state open --limit 100 \
  --json number,author,isDraft,autoMergeRequest,headRefOid,statusCheckRollup \
  --jq '.[] | select(.author.login != "app/renovate" and (.isDraft | not) and .autoMergeRequest != null)
    | select([.statusCheckRollup[]? | select(.__typename == "CheckRun" and .workflowName == "ci" and .status != "COMPLETED")] | length > 0)
    | "\(.number)\t\(.headRefOid)"')
while IFS=$'\t' read -r n sha; do
  [ -n "$n" ] || continue
  b=$(behind "$sha")
  if [ "$b" = 0 ]; then
    echo "held by #$n (auto-merge on, up to date, ci running); nothing rebased"
    exit 0
  fi
done <<<"$inflight"
# Waiting for minimumReleaseAge: one comment, then left alone until it passes.
WAIT_MARK='<!-- renovate-next:release-age -->'
for n in $(jq -r --arg m "$WAIT_MARK" '.[]
    | select([.statusCheckRollup[]? | select(.context == "renovate/stability-days" and .state != "SUCCESS")] | length > 0)
    | select([.comments[]?.body | contains($m)] | any | not) | .number' <<<"$prs"); do
  if [ "$DRY_RUN" = 1 ]; then
    echo "#$n: would comment: waiting for its release age (dry run)"
  else
    $GH pr comment "$n" --repo "$REPO" --body "**[automation]** Not mergeable yet: the release is younger than \`minimumReleaseAge\` (.github/renovate.json5), so \`renovate/stability-days\` is pending. The Renovate train (scripts/ci/renovate-next.sh) turns auto-merge on and rebases it once that check passes.
$WAIT_MARK" >/dev/null
    echo "#$n: commented: waiting for its release age"
  fi
done
prs=$(jq '[.[] | select([.statusCheckRollup[]? | select(.context == "renovate/stability-days" and .state != "SUCCESS")] | length == 0)]' <<<"$prs")

prs=$(jq --argjson wd "$weekdays" '[.[] | select(.isDraft | not)
  | ([.labels[]?.name]) as $l
  | select($l | index("no-automerge") | not)
  | select($wd or ($l | index("automerge-weekdays") | not))]' <<<"$prs")

for n in $(jq -r '.[] | select(.autoMergeRequest == null) | .number' <<<"$prs"); do
  if [ "$DRY_RUN" = 1 ]; then
    echo "#$n: would turn auto-merge on (dry run)"
  else
    $GH pr merge "$n" --repo "$REPO" --auto --squash >/dev/null
    echo "#$n: auto-merge turned on"
  fi
done

# One line per candidate, oldest first: number, head SHA, ci state, ticked,
# head branch.
# The ci state is the conclusion when the check completed, else its status
# (QUEUED, IN_PROGRESS, ...), MISSING when there is no `ci` check yet.
rows=$(jq -r --arg ticked "$TICKED" '
  sort_by(.createdAt)[]
  | [ .number, .headRefOid,
      ([.statusCheckRollup[]? | select(.name == "ci")] | last
        | if . == null then "MISSING"
          elif (.conclusion // "") != "" then .conclusion
          else .status // "MISSING" end),
      ((.body // "") | contains($ticked)),
      .headRefName ]
  | @tsv' <<<"$prs")

if [ -z "$rows" ]; then
  echo "no Renovate pull request to merge"
  exit 0
fi

next=""
while IFS=$'\t' read -r n sha ci ticked branch; do
  if [ "$ticked" = true ]; then
    echo "#$n: rebase already requested; waiting"
    exit 0
  fi
  if [ "$ci" = MISSING ] && dead=$(ci_dead "$sha" "$branch"); then
    echo "#$n: ci ended without a result on its head ($dead); skipped"
    continue
  fi
  b=$(behind "$sha")
  if [ "$b" = 0 ]; then
    case "$ci" in
      QUEUED | IN_PROGRESS | PENDING | WAITING | REQUESTED | MISSING)
        echo "#$n: up to date, ci $ci; waiting"
        exit 0
        ;;
    esac
  elif [ -z "$next" ] && [ "$ci" != FAILURE ] && needs_update "$n"; then
    next=$n
  fi
done <<<"$rows"

if [ -z "$next" ]; then
  echo "nothing to rebase: every pull request is up to date, failed ci or merges as it is"
  exit 0
fi

body=$(jq -r --argjson n "$next" '.[] | select(.number == $n) | .body // ""' <<<"$prs")
case "$body" in
  *"$BOX"*) ;;
  *)
    echo "#$next: no rebase checkbox in the body; skipped"
    exit 0
    ;;
esac
if [ "$DRY_RUN" = 1 ]; then
  echo "#$next: would request a rebase (dry run)"
  exit 0
fi
# The first box only; jq, not ${body/.../...}, which bash 3.2 and 5 quote
# differently.
jq -n --arg b "$body" --arg box "$BOX" --arg t "$TICKED" \
  '($b | split($box)) as $p | {body: ($p[0] + $t + ($p[1:] | join($box)))}' |
  $GH api -X PATCH "repos/$REPO/pulls/$next" --input - >/dev/null
echo "#$next: rebase requested"
