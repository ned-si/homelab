#!/bin/bash
# ci-nightly.sh
#
# Dispatches a full `ci` run on main when no push or workflow_dispatch run of
# ci.yaml started there in the last 24 hours (docs/testing.md#2-static-ci).
# Any status counts: a queued or running full run is enough. A dispatch made
# with GITHUB_TOKEN starts a run, with every job.
#
# Env: GITHUB_REPOSITORY, NOW (epoch seconds, for tests). Exit 0, non-zero
# when gh or jq failed (the next trigger retries).
set -euo pipefail
repo=${GITHUB_REPOSITORY:?}
runs=$(gh api "repos/$repo/actions/workflows/ci.yaml/runs?branch=main&per_page=30")
n=$(jq --argjson now "${NOW:-$(date +%s)}" '[.workflow_runs[]
  | select((.event == "push" or .event == "workflow_dispatch")
    and ((.created_at | fromdateiso8601) > $now - 86400))] | length' <<<"$runs")
if [ "$n" -eq 0 ]; then
  gh api --method POST -f ref=main "repos/$repo/actions/workflows/ci.yaml/dispatches" >/dev/null
  echo "dispatched"
else
  echo "not due ($n full runs in 24 h)"
fi
