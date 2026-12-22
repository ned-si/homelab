#!/bin/bash
# auto-rollback-act.sh -- carry out a decision of auto-rollback-decide.sh.
#
# ACTION=revert:
#   1. a commit on top of REVERT_PARENT (main when decided, default SHA)
#      whose tree is REVERT_TREE (SHA reverted on it, checked here) plus, for
#      a Renovate update, the block of the reverted version in
#      .github/renovate.json5 (scripts/lib/auto_rollback.sh); blobs, tree
#      and commit go through the Git Data API with BOT_TOKEN and no author,
#      so GitHub signs it;
#   2. branch auto-revert/<sha12>; if it exists, another run handled it;
#   3. a pull request titled PR_TITLE, label `auto-rollback`, opened with
#      PR_TOKEN (a pull request opened by GITHUB_TOKEN would not start CI),
#      with auto-merge (squash);
#   4. `pr` and `commit` in $GITHUB_OUTPUT, for auto-rollback-keep.sh.
# The pull request is the record; the failure itself is an alert.
# Any other ACTION is a no-op that prints the reason.
#
# Environment: ACTION, APP, TRIGGER, SHA, SUBJECT, PR_TITLE, REVERT_TREE,
# REVERT_PARENT, REASON, STATEFUL, REPO (owner/name), BOT_TOKEN, PR_TOKEN, RUN_URL.
# Runs in a full clone of the repository (fetch-depth 0).
#
# The backticks in the printf formats below are Markdown code spans.
# shellcheck disable=SC2016
set -euo pipefail

: "${ACTION:?}" "${APP:?}" "${TRIGGER:?}" "${REPO:?}" "${REASON:?}"
SHA=${SHA:-}
SUBJECT=${SUBJECT:-}
STATEFUL=${STATEFUL:-false}
RUN_URL=${RUN_URL:-}

die() { echo "::error::auto-rollback-act: $*" >&2; exit 1; }

if [ "$ACTION" != revert ]; then
  echo "auto-rollback-act: $ACTION for $APP, nothing to do ($REASON)"
  exit 0
fi

[ -n "${PR_TOKEN:-}" ] || die "the AUTO_ROLLBACK_TOKEN secret is not set; see platform/secrets/argocd-notifications.sops.yaml.example"
[[ "$APP" =~ ^[a-z0-9-]+$ ]] || die "invalid app name"
: "${BOT_TOKEN:?}" "${PR_TITLE:?}" "${REVERT_TREE:?}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "bad SHA"
[[ "$REVERT_TREE" =~ ^[0-9a-f]{40}$ ]] || die "bad REVERT_TREE"
REVERT_PARENT=${REVERT_PARENT:-$SHA}
[[ "$REVERT_PARENT" =~ ^[0-9a-f]{40}$ ]] || die "bad REVERT_PARENT"

bot() { GH_TOKEN=$BOT_TOKEN gh "$@"; }
owner() { GH_TOKEN=$PR_TOKEN gh "$@"; }
# shellcheck source=scripts/lib/auto_rollback.sh
. "$(dirname "${BASH_SOURCE[0]}")/../lib/auto_rollback.sh"

branch="auto-revert/${SHA:0:12}"

# The decide job's trees are not in this clone: build the revert again.
out=$(git merge-tree --write-tree --no-messages --merge-base="$SHA" "$REVERT_PARENT" "$SHA^") ||
  die "the revert of ${SHA:0:12} does not apply on ${REVERT_PARENT:0:12}"
[ "${out%%$'\n'*}" = "$REVERT_TREE" ] || die "the revert of ${SHA:0:12} on ${REVERT_PARENT:0:12} is not REVERT_TREE"
ar_block_tree "$SHA" "$REVERT_TREE"
ar_push_tree "$(git rev-parse "$REVERT_PARENT^{tree}")" "$AR_TREE"

message=$(printf '%s\n\nThis reverts commit %s.\n\nArgo CD reported %s for %s after this commit was deployed.\n' \
  "$PR_TITLE" "$SHA" "$TRIGGER" "$APP")
commit=$(jq -n --arg m "$message" --arg t "$AR_TREE" --arg p "$REVERT_PARENT" \
    '{message: $m, tree: $t, parents: [$p]}' \
  | bot api "repos/$REPO/git/commits" --input - --jq '.sha')
echo "auto-rollback-act: revert commit $commit"

if ! jq -n --arg r "refs/heads/$branch" --arg s "$commit" '{ref: $r, sha: $s}' \
    | bot api "repos/$REPO/git/refs" --input - >/dev/null 2>&1; then
  echo "auto-rollback-act: $branch already exists; no second pull request"
  exit 0
fi

body=$(printf 'Automatic revert of %s (`%s`).\n\nArgo CD reported `%s` for `%s` after it was deployed. Auto-merge is on: this merges once CI is green.\n\n- Application: https://argo.lilalala.com/applications/argo/%s\n- Decision: %s.\n' \
  "$SHA" "$SUBJECT" "$TRIGGER" "$APP" "$APP" "$REASON")
[ -n "$RUN_URL" ] && body=$(printf '%s\n- Workflow run: %s\n' "$body" "$RUN_URL")
while read -r dep v; do
  [ -n "$v" ] || continue
  echo "auto-rollback-act: Renovate block $dep $v"
  body=$(printf '%s\n- Renovate: `%s` `%s` is blocked in `.github/renovate.json5`, so it is not merged again.\n' "$body" "$dep" "$v")
done <<<"$AR_BLOCKED"
if [ "$STATEFUL" = true ]; then
  body=$(printf '%s\n\n`%s` keeps state in a database. Reverting the image does not undo a schema migration the new version may already have run: if the app still fails after the revert, restore its database from the latest backup (docs/backups.md).\n' \
    "$body" "$APP")
fi
pr=$(jq -n --arg t "$PR_TITLE" --arg h "$branch" --arg b "$body" \
    '{title: $t, head: $h, base: "main", body: $b}' \
  | owner api "repos/$REPO/pulls" --input - --jq '.number')
# The label is for finding these later; a failure to set it must not stop the
# revert from merging.
jq -n '{labels: ["auto-rollback"]}' \
  | owner api "repos/$REPO/issues/$pr/labels" --input - >/dev/null ||
  echo "::warning::auto-rollback-act: could not label #$pr"
owner pr merge "$pr" --repo "$REPO" --auto --squash
echo "auto-rollback-act: pull request #$pr, auto-merge on"
# For auto-rollback-keep.sh, which keeps the pull request on top of main.
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  { echo "pr=$pr"; echo "commit=$commit"; } >> "$GITHUB_OUTPUT"
fi
