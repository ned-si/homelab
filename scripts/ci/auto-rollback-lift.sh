#!/bin/bash
# auto-rollback-lift.sh -- lift the review gates in .github/renovate.json5
# that are done.
#
# An automatic revert of a Renovate update gates the reverted version and
# opens a review issue (scripts/lib/auto_rollback.sh, auto-rollback-act.sh).
# A gate is done when
#   - its review issue is closed, or
#   - a Renovate commit on main after the reverted one moved the same
#     package: the gated version merged by hand, or a later one. The issue
#     is then closed with a comment that names the commit.
# Done gates leave main through one pull request, branch
# auto-rollback/lift-gates, rebuilt on the current main on every run: blobs,
# tree and commit through the Git Data API with BOT_TOKEN and no author, so
# GitHub signs it; the branch and the pull request with PR_TOKEN, so ci runs;
# auto-merge (squash) on. A branch already built from this main with the
# same tree is left alone, so a run never restarts ci for nothing.
#
# Environment: REPO (owner/name), BOT_TOKEN, PR_TOKEN, MAIN_REF (default
# origin/main), DRY_RUN (1: read the issues, print, change nothing). Runs in
# a full clone of the repository (fetch-depth 0).
#
# The backticks in the printf formats below are Markdown code spans.
# shellcheck disable=SC2016
set -euo pipefail

: "${REPO:?}" "${BOT_TOKEN:?}"
MAIN_REF=${MAIN_REF:-origin/main}
DRY_RUN=${DRY_RUN:-0}

say() { echo "auto-rollback-lift: $*"; }
warn() { echo "::warning::auto-rollback-lift: $*" >&2; }
die() { echo "::error::auto-rollback-lift: $*" >&2; exit 1; }

[ "$DRY_RUN" = 1 ] || : "${PR_TOKEN:?}"
bot() { GH_TOKEN=$BOT_TOKEN gh "$@"; }
owner() { GH_TOKEN=$PR_TOKEN gh "$@"; }
# shellcheck source=scripts/lib/auto_rollback.sh
. "$(dirname "${BASH_SOURCE[0]}")/../lib/auto_rollback.sh"

branch=auto-rollback/lift-gates
title="chore(renovate): lift auto-rollback review gates"
main=$(git rev-parse --verify "$MAIN_REF^{commit}") || die "cannot resolve $MAIN_REF"
dir=$(mktemp -d)
trap 'rm -rf "$dir"' EXIT
git show "$main:$AR_CONFIG" > "$dir/old"
gates=$(ar_gates < "$dir/old")
if [ -z "$gates" ]; then
  say "no review gate on main ${main:0:12}"
  exit 0
fi

# moved <sha> <dep>: "<commit> <version>" of the first Renovate commit after
# <sha> on main that moved <dep>; fails when there is none.
moved() {
  local c dep v
  while read -r c; do
    while read -r dep v; do
      [ "$dep" = "$2" ] && { echo "$c $v"; return 0; }
    done <<<"$(ar_updates "$c")"
  done < <(git rev-list --reverse "$1..$main")
  return 1
}

drops=() lines=""
while read -r issue sha dep v <&3; do
  reason=""
  if ! state=$(bot issue view "$issue" --repo "$REPO" --json state --jq .state); then
    warn "cannot read #$issue; its gate stays"
    continue
  fi
  if [ "$state" = CLOSED ]; then
    reason="review #$issue is closed"
  elif ! git merge-base --is-ancestor "$sha" "$main" 2>/dev/null; then
    warn "the gate of $dep $v names ${sha:0:12}, not on main; it stays until #$issue is closed"
  elif m=$(moved "$sha" "$dep"); then
    read -r c nv <<<"$m"
    reason="\`$dep\` moved to \`$nv\` in ${c:0:12}"
    close="not planned"
    [ "$nv" = "$v" ] && close=completed
    if [ "$DRY_RUN" = 1 ]; then
      say "would close #$issue ($close): $reason"
    else
      bot issue close "$issue" --repo "$REPO" --reason "$close" \
        --comment "**[automation]** $reason: the review gate of \`$v\` is lifted by the pull request from \`$branch\`." >/dev/null
      say "closed #$issue: $dep moved to $nv"
    fi
  fi
  [ -n "$reason" ] || continue
  drops+=("$AR_GATE$dep $v, review #$issue'")
  lines=$(printf '%s\n- `%s` `%s` (#%s): %s.' "$lines" "$dep" "$v" "$issue" "$reason")
done 3<<<"$gates"
if [ "${#drops[@]}" -eq 0 ]; then
  say "no review gate is done on main ${main:0:12}"
  exit 0
fi

ar_drop_gates "${drops[@]}" < "$dir/old" > "$dir/new"
ar_set_config "$main" "$dir/new"
tree=$AR_TREE
body=$(printf 'Lifts the auto-rollback review gates that are done (docs/runbooks/auto-rollback-review.md):\n%s\n\nAuto-merge is on: this merges once CI is green.\n' "$lines")
if [ "$DRY_RUN" = 1 ]; then
  say "would open or update the pull request from $branch on ${main:0:12}:"
  git diff "$main" "$tree"
  printf '%s\n' "$body"
  echo "dry run: nothing is created"
  exit 0
fi

head=$(bot api "repos/$REPO/git/ref/heads/$branch" --jq .object.sha 2>/dev/null || true)
[[ "$head" =~ ^[0-9a-f]{40}$ ]] || head=""
if [ -n "$head" ] && [ "$(bot api "repos/$REPO/git/commits/$head" --jq '"\(.tree.sha) \(.parents[0].sha)"')" = "$tree $main" ]; then
  say "$branch is already this lift on ${main:0:12}"
  exit 0
fi
ar_push_tree "$(git rev-parse "$main^{tree}")" "$tree"
message=$(printf '%s\n%s\n' "$title" "$lines")
commit=$(jq -n --arg m "$message" --arg t "$tree" --arg p "$main" '{message: $m, tree: $t, parents: [$p]}' |
  bot api "repos/$REPO/git/commits" --input - --jq '.sha')
if [ -n "$head" ]; then
  jq -n --arg s "$commit" '{sha: $s, force: true}' |
    owner api -X PATCH "repos/$REPO/git/refs/heads/$branch" --input - >/dev/null
else
  jq -n --arg r "refs/heads/$branch" --arg s "$commit" '{ref: $r, sha: $s}' |
    owner api "repos/$REPO/git/refs" --input - >/dev/null
fi
pr=$(owner pr list --repo "$REPO" --head "$branch" --state open --json number --jq '.[0].number // empty')
if [ -z "$pr" ]; then
  pr=$(jq -n --arg t "$title" --arg h "$branch" --arg b "$body" '{title: $t, head: $h, base: "main", body: $b}' |
    owner api "repos/$REPO/pulls" --input - --jq '.number')
  owner pr merge "$pr" --repo "$REPO" --auto --squash
  say "pull request #$pr, auto-merge on"
else
  jq -n --arg b "$body" '{body: $b}' | owner api -X PATCH "repos/$REPO/pulls/$pr" --input - >/dev/null
  say "pull request #$pr rebuilt on ${main:0:12}"
fi
