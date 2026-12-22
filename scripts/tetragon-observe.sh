#!/usr/bin/env bash
# tetragon-observe.sh -- put the enforcing Tetragon policies back in monitor
# mode: at once on every agent, then in git (area spec security,
# requirement 13.9; runbook docs/runbooks/tetragon-enforcement.md).
#
#   scripts/tetragon-observe.sh [<policy>]            roll back (all, or one)
#   scripts/tetragon-observe.sh [<policy>] --status   print the modes only
#   scripts/tetragon-observe.sh [<policy>] --dry-run  print the commands and the git diff
#
# The enforcing policies are the keys of platform/tetragon/enforce/exceptions.yaml
# at origin/main; none (or no file) means nothing to do, exit 0.
#
# 1. Runtime: `tetra tracingpolicy set-mode --domain k8s <policy> monitor` in
#    every Tetragon agent, all agents at once, then each node's modes. A
#    runtime mode wins over the spec's until the agent restarts; Argo CD does
#    not see it. Exit 1 when a node still reports enforce.
# 2. Git: a worktree from origin/main, `policy-mode: monitor` in the policy
#    files, `task render`, a signed commit, a pull request merged with
#    scripts/pr-merge.sh. Nothing to commit (git already says monitor): no PR.
#
# Allowed at any hour: it removes risk. Needs KUBECONFIG (the operator's,
# over the tailnet), the signing key in the SSH agent, `gh`, yq v4 and jq.
# Environment, for tests: KUBECTL, GH, TASK, PR_MERGE (default the
# worktree's scripts/pr-merge.sh), TETRAGON_OBSERVE_REPO
# (the checkout to work from), TETRAGON_OBSERVE_REMOTE (origin).
set -euo pipefail

usage() {
  echo "usage: $0 [<policy>] [--status | --dry-run]" >&2
  exit 64
}
policy="" mode=run
while [ "$#" -gt 0 ]; do
  case "$1" in
    --status) [ "$mode" = run ] || usage; mode=status ;;
    --dry-run) [ "$mode" = run ] || usage; mode=dry-run ;;
    -h | --help | -*) usage ;;
    *) [ -z "$policy" ] || usage; policy=$1 ;;
  esac
  shift
done
[ -z "$policy" ] || [[ "$policy" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || usage

ROOT=${TETRAGON_OBSERVE_REPO:-"$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"}
REMOTE=${TETRAGON_OBSERVE_REMOTE:-origin}
KUBECTL=${KUBECTL:-kubectl}
GH=${GH:-gh}
TASK=${TASK:-task}
EXCEPTIONS=platform/tetragon/enforce/exceptions.yaml
for t in git yq jq; do
  command -v "$t" >/dev/null 2>&1 || { echo "tetragon-observe: $t not found" >&2; exit 1; }
done
k() { "$KUBECTL" --request-timeout=20s -n tetragon "$@"; }

git -C "$ROOT" fetch --quiet "$REMOTE" main
excs=$(git -C "$ROOT" show "$REMOTE/main:$EXCEPTIONS" 2>/dev/null || true)
all=$(printf '%s\n' "$excs" | yq -r '(.policies // {}) | keys | .[]')
if [ -n "$policy" ]; then
  printf '%s\n' "$all" | grep -qxF "$policy" || { echo "tetragon-observe: $policy is not an enforcing policy in $EXCEPTIONS" >&2; exit 64; }
  names=$policy
else
  names=$all
fi
list=$(printf '%s\n' "$names" | paste -sd ' ' -)

pods=$(k get pods -l app.kubernetes.io/name=tetragon \
  -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.spec.nodeName}{"\n"}{end}')
[ -n "$pods" ] || { echo "tetragon-observe: no Tetragon agent pod found" >&2; exit 1; }

# One line per node and enforcing policy: node, policy, mode, state.
# Returns 1 when one still enforces or a node cannot be read.
status() {
  local pod node json rc=0
  printf 'node\tpolicy\tmode\tstate\n'
  while read -r pod node; do
    if [ -z "$names" ]; then
      printf '%s\t-\tno enforcing policy\t-\n' "$node"
      continue
    fi
    if ! json=$(k exec "$pod" -c tetragon -- tetra tracingpolicy list -o json 2>/dev/null </dev/null); then
      printf '%s\t-\tunreadable\t-\n' "$node"; rc=1; continue
    fi
    printf '%s\n' "$names" | jq -R . | jq -s . > "$work/names.json"
    printf '%s' "$json" | jq -r --arg node "$node" --slurpfile n "$work/names.json" '
      [.policies[]? | {(.name): .}] | add // {} | . as $p
      | $n[0][] | . as $name
      | ($p[$name] // {}) as $x
      | [$node, $name,
         (($x.mode // "TP_MODE_MISSING") | sub("^TP_MODE_"; "") | ascii_downcase),
         (($x.state // "TP_STATE_MISSING") | sub("^TP_STATE_"; "") | ascii_downcase)]
      | @tsv' > "$work/status"
    cat "$work/status"
    if cut -f3 "$work/status" | grep -qx enforce; then rc=1; fi
  done <<< "$pods"
  return "$rc"
}

work=$(mktemp -d)
wt=""
# shellcheck disable=SC2329 # invoked by the trap
cleanup() {
  if [ -n "$wt" ]; then
    git -C "$ROOT" worktree remove --force "$wt" >/dev/null 2>&1 || true
    git -C "$ROOT" branch -D "$branch" >/dev/null 2>&1 || true
  fi
  rm -rf "$work"
}
trap cleanup EXIT

if [ "$mode" = status ]; then
  status || true
  exit 0
fi
if [ -z "$names" ]; then
  echo "tetragon-observe: no enforcing policy in $EXCEPTIONS at $REMOTE/main, nothing to do"
  exit 0
fi

# 1. Runtime, every agent at once.
rc=0
while read -r pod node; do
  for p in $names; do
    cmd="tetra tracingpolicy set-mode --domain k8s $p monitor"
    if [ "$mode" = dry-run ]; then
      echo "would run on $node: kubectl -n tetragon exec $pod -c tetragon -- $cmd"
      continue
    fi
    # shellcheck disable=SC2086 # one argument per word of $cmd
    { k exec "$pod" -c tetragon -- $cmd > "$work/$pod.$p.log" 2>&1 </dev/null \
        || echo "tetragon-observe: $node: set-mode $p failed: $(tr '\n' ' ' < "$work/$pod.$p.log")" >&2; } &
  done
done <<< "$pods"
wait
if [ "$mode" = run ]; then
  status || { rc=1; echo "tetragon-observe: a node still enforces or cannot be read (above)" >&2; }
fi

# 2. Git.
branch="fix/tetragon-observe-$(date -u +%Y%m%d%H%M%S)"
wt="$work/wt"
git -C "$ROOT" worktree add --quiet -b "$branch" "$wt" "$REMOTE/main"
for p in $names; do
  file=$(printf '%s\n' "$excs" | yq -r ".policies[\"$p\"].file")
  yq -i '(.spec.options[] | select(.name == "policy-mode") | .value) = "monitor"' \
    "$wt/platform/tetragon/enforce/$file"
done
if git -C "$wt" diff --quiet; then
  echo "tetragon-observe: git already says monitor for $list, no pull request"
  exit "$rc"
fi
(cd "$wt" && "$TASK" render >/dev/null)
if [ "$mode" = dry-run ]; then
  git -C "$wt" --no-pager diff
  exit 0
fi
git -C "$wt" add -A
if ! git -C "$wt" commit --quiet -m "fix(security): Tetragon enforcement back to monitor mode" \
  -m "scripts/tetragon-observe.sh set $list to monitor on every agent; this keeps it so in git." \
  -m "No-spec: rollback to monitor mode (area spec security, requirement 13.9)"; then
  echo "tetragon-observe: signing failed (Bitwarden locked?). The runtime step has taken effect; unlock and run again for the pull request." >&2
  exit 1
fi
git -C "$wt" push --quiet -u "$REMOTE" "$branch"
# shellcheck disable=SC2016 # the backticks are Markdown
url=$("$GH" pr create --repo ned-si/homelab --base main --head "$branch" \
  --title "fix(security): Tetragon enforcement back to monitor mode" \
  --body "$(printf '## Summary\n\n`scripts/tetragon-observe.sh` set %s to `monitor` on every Tetragon agent. This keeps it so in git.\n\nNo-spec: rollback to monitor mode (area spec security, requirement 13.9)\n\n## Tested\n\nThe runtime step, per node:\n\n```\n%s\n```\n\n## Blocked\n\nNothing.\n' "$list" "$(status 2>/dev/null || true)")")
n=${url##*/}
[[ "$n" =~ ^[0-9]+$ ]] || { echo "tetragon-observe: no pull request number in: $url" >&2; exit 1; }
echo "tetragon-observe: $url"
(cd "$wt" && "${PR_MERGE:-$wt/scripts/pr-merge.sh}" "$n") || rc=1
exit "$rc"
