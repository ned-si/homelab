#!/bin/bash
# publish-due.sh <workflow file> <path>...
#
# Prints due=true or due=false for a publish workflow's catch-up
# (docs/website.md#publishing): a merge made with GITHUB_TOKEN starts no push
# workflow, so a workflow_run or scheduled run publishes what such a merge
# left behind (#1964).
#
# On push and workflow_dispatch: due=true. On workflow_run and schedule:
# due=false when the newest commit of HEAD touching <path>... is already in
# the newest counted run of <workflow file> on main; due=true otherwise or
# with no counted run.
# A run counts when it succeeded, or failed in its publish job: a failed
# publish is retried by hand, not every 30 minutes, while a failed `due`
# job published nothing.
#
# Env: GITHUB_EVENT_NAME, GITHUB_REPOSITORY. Exit 0, 1 = gh or git failed,
# 64 = usage.
set -euo pipefail
if [ "$#" -lt 2 ]; then
  echo "usage: $0 <workflow file> <path>..." >&2
  exit 64
fi
workflow=$1
shift
case "${GITHUB_EVENT_NAME:-}" in
  schedule | workflow_run) ;;
  *) echo "due=true"; exit 0 ;;
esac
repo=${GITHUB_REPOSITORY:?}
want=$(git log -1 --format=%H HEAD -- "$@")
[ -n "$want" ] || { echo "no commit touches $*" >&2; exit 1; }
runs=$(gh api "repos/$repo/actions/workflows/$workflow/runs?branch=main&status=completed&per_page=30" \
  --jq '.workflow_runs[] | select(.conclusion == "success" or .conclusion == "failure") | "\(.id) \(.conclusion) \(.head_sha)"')
last=""
while read -r id conclusion sha; do
  [ -n "$id" ] || continue
  if [ "$conclusion" = failure ]; then
    publish=$(gh api "repos/$repo/actions/runs/$id/jobs" \
      --jq '[.jobs[] | select(.name == "publish") | .conclusion][0] // ""')
    [ "$publish" = failure ] || continue
  fi
  last=$sha
  break
done <<EOF
$runs
EOF
if [ -n "$last" ] && git cat-file -e "$last^{commit}" 2>/dev/null \
  && git merge-base --is-ancestor "$want" "$last"; then
  echo "due=false"
else
  echo "due=true"
fi
echo "want ${want:0:7}, last published ${last:0:7}" >&2
