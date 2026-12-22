#!/bin/bash
# auto-rollback-act.sh -- carry out a decision of auto-rollback-decide.sh.
#
# ACTION=revert:
#   1. branch auto-revert/<sha12>; if it exists, another run handled it;
#   2. for a Renovate update, a review issue (labels area/delivery and
#      type/task, on the board when PR_TOKEN may): what was reverted, why,
#      the evidence, and what to decide (docs/runbooks/auto-rollback-review.md);
#   3. a commit on top of REVERT_PARENT (main when decided, default SHA)
#      whose tree is REVERT_TREE (SHA reverted on it, checked here) plus, for
#      a Renovate update, the review gate of the reverted version in
#      .github/renovate.json5 (scripts/lib/auto_rollback.sh); blobs, tree
#      and commit go through the Git Data API with BOT_TOKEN and no author,
#      so GitHub signs it;
#   4. a pull request titled PR_TITLE, label `auto-rollback`, opened with
#      PR_TOKEN (a pull request opened by GITHUB_TOKEN would not start CI),
#      with auto-merge (squash), linked from the issue;
#   5. `pr`, `commit` and `issue` in $GITHUB_OUTPUT, for auto-rollback-keep.sh.
# The pull request is the record; the failure itself is an alert.
# Any other ACTION is a no-op that prints the reason.
#
# DRY_RUN=1: build the revert locally and print the issue, the gate and the
# pull request; no token, no API call.
#
# Environment: ACTION, APP, TRIGGER, SHA, SUBJECT, PR_TITLE, REVERT_TREE,
# REVERT_PARENT, REASON, STATEFUL, REPO (owner/name), BOT_TOKEN, PR_TOKEN,
# RUN_URL, DRY_RUN. Runs in a full clone of the repository (fetch-depth 0).
#
# The backticks in the printf formats below are Markdown code spans.
# shellcheck disable=SC2016
set -euo pipefail

: "${ACTION:?}" "${APP:?}" "${TRIGGER:?}" "${REPO:?}" "${REASON:?}"
SHA=${SHA:-}
SUBJECT=${SUBJECT:-}
STATEFUL=${STATEFUL:-false}
RUN_URL=${RUN_URL:-}
DRY_RUN=${DRY_RUN:-0}

die() { echo "::error::auto-rollback-act: $*" >&2; exit 1; }

if [ "$ACTION" != revert ]; then
  echo "auto-rollback-act: $ACTION for $APP, nothing to do ($REASON)"
  exit 0
fi

if [ "$DRY_RUN" != 1 ]; then
  [ -n "${PR_TOKEN:-}" ] || die "the AUTO_ROLLBACK_TOKEN secret is not set; see platform/secrets/argocd-notifications.sops.yaml.example"
  : "${BOT_TOKEN:?}"
fi
[[ "$APP" =~ ^[a-z0-9-]+$ ]] || die "invalid app name"
: "${PR_TITLE:?}" "${REVERT_TREE:?}"
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || die "bad SHA"
[[ "$REVERT_TREE" =~ ^[0-9a-f]{40}$ ]] || die "bad REVERT_TREE"
REVERT_PARENT=${REVERT_PARENT:-$SHA}
[[ "$REVERT_PARENT" =~ ^[0-9a-f]{40}$ ]] || die "bad REVERT_PARENT"

bot() { GH_TOKEN=$BOT_TOKEN gh "$@"; }
owner() { GH_TOKEN=$PR_TOKEN gh "$@"; }
# shellcheck source=scripts/lib/auto_rollback.sh
. "$(dirname "${BASH_SOURCE[0]}")/../lib/auto_rollback.sh"

branch="auto-revert/${SHA:0:12}"
server=https://github.com/$REPO

# The decide job's trees are not in this clone: build the revert again.
out=$(git merge-tree --write-tree --no-messages --merge-base="$SHA" "$REVERT_PARENT" "$SHA^") ||
  die "the revert of ${SHA:0:12} does not apply on ${REVERT_PARENT:0:12}"
[ "${out%%$'\n'*}" = "$REVERT_TREE" ] || die "the revert of ${SHA:0:12} on ${REVERT_PARENT:0:12} is not REVERT_TREE"

if [ "$DRY_RUN" != 1 ] && bot api "repos/$REPO/git/ref/heads/$branch" >/dev/null 2>&1; then
  echo "auto-rollback-act: $branch already exists; no second pull request"
  exit 0
fi

updates=$(ar_updates "$SHA")
issue=""
# No marker, no gate (ar_gate_tree warns), and no issue that says there is.
config=$(git show "$REVERT_TREE:$AR_CONFIG" 2>/dev/null || true)
if [ -n "$updates" ] && [[ "$config" == *"$AR_MARKER"* ]]; then
  merged=$(git log -1 --format=%s "$SHA" | sed -nE 's/.*\(#([0-9]+)\)$/\1/p')
  versions=""
  while read -r dep v; do
    versions=$(printf '%s\n- `%s` `%s`' "$versions" "$dep" "$v")
  done <<<"$updates"
  ititle="Review the reverted update: ${SUBJECT:-${SHA:0:12}}"
  ibody=$(printf 'The auto-rollback reverted %s (`%s`): Argo CD reported `%s` for `%s` after it was deployed.\n\nRenovate opens these versions again without automerge (label `no-automerge`) until this issue is closed or a later version merges:\n%s\n\nEvidence:\n\n- Application: https://argo.lilalala.com/applications/argo/%s\n- Reverted commit: %s/commit/%s\n' \
    "${SHA:0:12}" "$SUBJECT" "$TRIGGER" "$APP" "$versions" "$APP" "$server" "$SHA")
  [ -n "$merged" ] && ibody=$(printf '%s\n- Its pull request: #%s\n' "$ibody" "$merged")
  [ -n "$RUN_URL" ] && ibody=$(printf '%s\n- Workflow run: %s\n' "$ibody" "$RUN_URL")
  ibody=$(printf '%s\n- Decision: %s.\n\nTo do: find why `%s` failed with this version, then merge Renovate'"'"'s pull request by hand, or close it to skip the version, and close this issue with the reason. Closing this issue lifts the gate. Steps: docs/runbooks/auto-rollback-review.md.\n' \
    "$ibody" "$REASON" "$APP")
  if [ "$DRY_RUN" = 1 ]; then
    issue=NEW
    printf 'auto-rollback-act: would open issue "%s" (labels area/delivery, type/task):\n%s\n\n' "$ititle" "$ibody"
  else
    issue=$(jq -n --arg t "$ititle" --arg b "$ibody" '{title: $t, body: $b, labels: ["area/delivery", "type/task"]}' |
      bot api "repos/$REPO/issues" --input - --jq '.number')
    echo "auto-rollback-act: review issue #$issue"
    owner project item-add 1 --owner "${REPO%%/*}" --url "$server/issues/$issue" >/dev/null 2>&1 ||
      echo "::warning::auto-rollback-act: could not add #$issue to the board"
  fi
fi

ar_gate_tree "$SHA" "$REVERT_TREE" "$issue"

message=$(printf '%s\n\nThis reverts commit %s.\n\nArgo CD reported %s for %s after this commit was deployed.\n' \
  "$PR_TITLE" "$SHA" "$TRIGGER" "$APP")
body=$(printf 'Automatic revert of %s (`%s`).\n\nArgo CD reported `%s` for `%s` after it was deployed. Auto-merge is on: this merges once CI is green.\n\n- Application: https://argo.lilalala.com/applications/argo/%s\n- Decision: %s.\n' \
  "$SHA" "$SUBJECT" "$TRIGGER" "$APP" "$APP" "$REASON")
[ -n "$RUN_URL" ] && body=$(printf '%s\n- Workflow run: %s\n' "$body" "$RUN_URL")
[ -n "$issue" ] && body=$(printf '%s\n- Review: #%s\n' "$body" "$issue")
while read -r dep v; do
  [ -n "$v" ] || continue
  echo "auto-rollback-act: Renovate gate $dep $v"
  body=$(printf '%s\n- Renovate: `%s` `%s` no longer automerges (`.github/renovate.json5`) until #%s is closed or a later version merges.\n' \
    "$body" "$dep" "$v" "$issue")
done <<<"$AR_GATED"
if [ "$STATEFUL" = true ]; then
  body=$(printf '%s\n\n`%s` keeps state in a database. Reverting the image does not undo a schema migration the new version may already have run: if the app still fails after the revert, restore its database from the latest backup (docs/backups.md).\n' \
    "$body" "$APP")
fi

if [ "$DRY_RUN" = 1 ]; then
  echo "auto-rollback-act: would commit on ${REVERT_PARENT:0:12}, tree $AR_TREE:"
  git diff --stat "$REVERT_PARENT^{tree}" "$AR_TREE"
  git diff "$REVERT_TREE" "$AR_TREE"
  printf '\nauto-rollback-act: would open pull request "%s" from %s, label auto-rollback, auto-merge on:\n%s\n' \
    "$PR_TITLE" "$branch" "$body"
  echo "dry run: nothing is created"
  exit 0
fi

ar_push_tree "$(git rev-parse "$REVERT_PARENT^{tree}")" "$AR_TREE"
commit=$(jq -n --arg m "$message" --arg t "$AR_TREE" --arg p "$REVERT_PARENT" \
    '{message: $m, tree: $t, parents: [$p]}' \
  | bot api "repos/$REPO/git/commits" --input - --jq '.sha')
echo "auto-rollback-act: revert commit $commit"

if ! jq -n --arg r "refs/heads/$branch" --arg s "$commit" '{ref: $r, sha: $s}' \
    | bot api "repos/$REPO/git/refs" --input - >/dev/null 2>&1; then
  echo "auto-rollback-act: $branch already exists; no second pull request"
  [ -n "$issue" ] && bot issue close "$issue" --repo "$REPO" --reason "not planned" \
    --comment "**[automation]** Duplicate: another run reverts ${SHA:0:12}." >/dev/null
  exit 0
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
if [ -n "$issue" ]; then
  bot issue comment "$issue" --repo "$REPO" --body "**[automation]** Revert pull request: #$pr." >/dev/null ||
    echo "::warning::auto-rollback-act: could not link #$pr from #$issue"
fi
# For auto-rollback-keep.sh, which keeps the pull request on top of main.
if [ -n "${GITHUB_OUTPUT:-}" ]; then
  { echo "pr=$pr"; echo "commit=$commit"; echo "issue=$issue"; } >> "$GITHUB_OUTPUT"
fi
