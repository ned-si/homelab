#!/bin/bash
# auto-rollback-decide.sh -- decide what to do about an Argo CD failure report.
#
# Argo CD Notifications sends a `repository_dispatch` (event type
# `argo-degraded`) when an Application's sync fails, its health turns
# Degraded, or it stays Progressing after a sync (bootstrap/argocd-values.yaml). .github/workflows/auto-rollback.yaml
# runs this script on a full checkout of main. It picks one action:
#
#   revert  an auto-merged revert pull request (label `auto-rollback`)
#   skip    nothing; the reason is in the run summary. The failure itself is
#           an alert (PrometheusRule homelab-argocd, Alertmanager -> ntfy),
#           not a GitHub issue.
#
# A revert needs every guard rail to pass:
#   1. REVISION names a commit on main, and no later commit on main changed a
#      file of the app or its namespace switch (as in 5): such a merge may already have changed or
#      fixed it. Later merges of other apps stay: the revert is `git revert`
#      of that commit applied to main, and a conflict is a skip (#1467);
#   2. that commit landed less than MAX_AGE seconds ago (default 1 h);
#   3. the app is not in NO_REVERT_APPS (default: cilium democratic-csi
#      tuppr). A revert of the CNI or the CSI driver is itself a risky deploy
#      that can take the network or every volume down, and a revert of a
#      tuppr version would downgrade the nodes (Kubernetes cannot go back a
#      minor; it is fixed forward), so a person decides. One exception: a
#      commit that only moves the `cilium` chart within one minor (a patch
#      update) is reverted like any app, since a patch downgrade is safe and
#      is the fix (postmortem 2026-10-23, gitops-delivery 5.6);
#   4. no two automatic reverts in a row: the commit is not itself a revert,
#      and the commit before it is not an automatic revert (subject ending in
#      `(auto)`) from the last LOOP_WINDOW seconds (default 24 h). Except,
#      once, the same change merged again: the automatic revert names the
#      commit it reverted, that commit has the same patch-id, and it did not
#      follow an automatic revert itself (Renovate re-merging the version a
#      revert took back, #2708);
#   5. the commit changed a file of that app: a path segment `<app>/`, a file
#      `<app>.yaml` or `application-<app>.yaml`, and `<layer>/secrets/` for
#      `secrets-<layer>`. So the failure is pinned on the merge that deployed
#      it, not on whatever merged last. A change to the `enforce-default-deny`
#      switch of the app's namespace (its Application's destination) counts
#      too: the flip belongs to `network-policies`, which never degrades, and
#      breaks the app (#1012);
#   6. the outage guard: after GUARD_WAIT seconds (so the outage alerts have
#      time to fire), OUTAGE_CHECK (scripts/ci/auto-rollback-guard.sh in the
#      workflow) prints nothing. It prints a reason when several apps fail at
#      once, a node is NotReady or has DiskPressure, or the NAS is
#      unreachable: then the failure is the cluster, not the merge.
# Anything else is a skip, with the reason. Apps in STATEFUL_APPS get a note
# in the revert pull request that a revert does not undo a schema migration.
# A revert of a Renovate update lists the versions it gates in Renovate
# (scripts/lib/auto_rollback.sh; auto-rollback-act.sh opens the review issue
# and adds the gates).
#
# Environment: APP, TRIGGER (on-sync-failed | on-health-degraded |
# on-health-progressing), REVISION
# (tokens separated by spaces or commas; only 40-hex SHAs of this repository
# count, chart versions are ignored), DRY_RUN (true = report only), MAIN_REF
# (default origin/main), NOW (epoch seconds, default now), MAX_AGE,
# LOOP_WINDOW, NO_REVERT_APPS, STATEFUL_APPS, OUTAGE_CHECK (default none),
# GUARD_WAIT (default 0).
# Writes key=value lines to $GITHUB_OUTPUT when set; prints a summary.
# Exit 0 with a decision, 1 on invalid input.
set -euo pipefail

APP=${APP:-}
TRIGGER=${TRIGGER:-}
REVISION=${REVISION:-}
DRY_RUN=${DRY_RUN:-false}
MAIN_REF=${MAIN_REF:-origin/main}
NOW=${NOW:-$(date +%s)}
MAX_AGE=${MAX_AGE:-3600}
LOOP_WINDOW=${LOOP_WINDOW:-86400}
NO_REVERT_APPS=${NO_REVERT_APPS:-cilium democratic-csi tuppr}
STATEFUL_APPS=${STATEFUL_APPS:-immich keycloak mealie paperless theater}
OUTAGE_CHECK=${OUTAGE_CHECK:-}
GUARD_WAIT=${GUARD_WAIT:-0}

die() { echo "auto-rollback-decide: $*" >&2; exit 1; }
# shellcheck source=scripts/lib/auto_rollback.sh
. "$(dirname "${BASH_SOURCE[0]}")/../lib/auto_rollback.sh"

# The payload is data from outside the workflow: accept only what an Argo CD
# Application name and the two triggers can be.
[[ "$APP" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || die "invalid app name: '$APP'"
case "$TRIGGER" in
  on-sync-failed | on-health-degraded | on-health-progressing) ;;
  *) die "invalid trigger: '$TRIGGER'" ;;
esac
[ "$DRY_RUN" = true ] || DRY_RUN=false
[[ "$GUARD_WAIT" =~ ^[0-9]+$ ]] || die "invalid GUARD_WAIT: '$GUARD_WAIT'"
# One line of revision-like characters, so nothing in it can add an output.
REVISION=$(printf '%s' "$REVISION" | tr -c 'A-Za-z0-9 ,._+-' ' ' | cut -c1-300)
main=$(git rev-parse --verify "$MAIN_REF^{commit}") || die "cannot resolve $MAIN_REF"

in_list() { case " $2 " in *" $1 "*) return 0 ;; esac; return 1; }

# Is the commit only a cilium chart patch update? Only the chart pin files
# change, and every changed line is a `targetRevision:`/`version:` of one
# major.minor.
CILIUM_PIN_FILES="clusters/homelab/infrastructure/cilium.yaml deploy/clusters/homelab/infrastructure/application-cilium.yaml ci/helm-releases.yaml"
cilium_patch_bump() {
  local sha=$1 f minors
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    in_list "$f" "$CILIUM_PIN_FILES" || return 1
  done < <(git diff-tree --no-commit-id --name-only -r "$sha")
  git show --format= --unified=0 "$sha" | grep -E '^[-+]' | grep -vE '^(\+\+\+|---) ' |
    grep -vqE '^[-+][[:space:]]*(targetRevision|version):[[:space:]]*"?[0-9]+\.[0-9]+\.[0-9]+"?[[:space:]]*$' && return 1
  minors=$(git show --format= --unified=0 "$sha" | grep -E '^[-+][[:space:]]*(targetRevision|version):' |
    sed -E 's/.*[[:space:]]"?([0-9]+\.[0-9]+)\.[0-9]+"?[[:space:]]*$/\1/' | sort -u)
  [ -n "$minors" ] && [ "$(wc -l <<<"$minors")" -eq 1 ]
}

# Drop the " (#123)" suffixes squash merges add, so a revert of a revert does
# not collect them.
strip_pr() { sed -E 's/( \(#[0-9]+\))+$//' <<<"$1"; }

patch_id() { git show --format= "$1" | git patch-id --stable | cut -d' ' -f1; }

# Is the commit the change its parent, an automatic revert, took back, merged
# again for the first time? The revert names the commit in its message.
merged_again() {
  local sha=$1 reverted
  reverted=$(git log -1 --format=%B "$sha^" | sed -nE 's/^This reverts commit ([0-9a-f]{40})\.$/\1/p' | head -n1)
  [ -n "$reverted" ] || return 1
  git cat-file -e "$reverted^{commit}" 2>/dev/null || return 1
  git rev-parse --verify -q "$reverted^" >/dev/null || return 1
  [[ "$(strip_pr "$(git log -1 --format=%s "$reverted^")")" != *"(auto)" ]] || return 1
  [ "$(patch_id "$sha")" = "$(patch_id "$reverted")" ]
}

# Does any of the files (one per line on stdin) belong to the app?
touches_app() {
  local app=$1 layer="" f base
  case "$app" in secrets-*) layer=${app#secrets-} ;; esac
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    base=${f##*/}
    case "/$f" in */"$app"/*) return 0 ;; esac
    [ "$base" = "$app.yaml" ] && return 0
    [ "$base" = "application-$app.yaml" ] && return 0
    if [ -n "$layer" ]; then
      case "$f" in "$layer/secrets/"*) return 0 ;; esac
    fi
  done
  return 1
}

# The destination namespace of the app's Application at the commit, or nothing.
app_namespace() {
  local sha=$1 app=$2 files f
  files=$(git ls-tree -r --name-only "$sha" clusters/homelab)
  f=$(grep -E "/$app\.yaml\$" <<<"$files" | head -n1) || true
  [ -n "$f" ] || return 0
  awk <<<"$(git show "$sha:$f")" '
    /^  destination:/ { d = 1; next }
    d && /^  [^ ]/ { exit }
    d && /^    namespace:/ { print $2; exit }'
}

# Did the commit change the enforcement switch of the namespace? The rendered
# file is one per namespace, and CI keeps it in step with its source.
flips_namespace() {
  local ns=$1
  [ -n "$ns" ] || return 1
  grep -qxF "deploy/infrastructure/network-policies/ciliumnetworkpolicy-enforce-default-deny-$ns.yaml"
}

sha=""
for tok in $(tr ',' ' ' <<<"$REVISION"); do
  [[ "$tok" =~ ^[0-9a-f]{40}$ ]] || continue
  git cat-file -e "$tok^{commit}" 2>/dev/null || continue
  git merge-base --is-ancestor "$tok" "$main" || continue
  sha=$tok
  break
done

action=skip reason="" subject="" pr_title="" revert_tree="" revert_parent=""
stateful=false
in_list "$APP" "$STATEFUL_APPS" && stateful=true

if [ -z "$sha" ]; then
  reason="the revision '$REVISION' names no commit on main"
else
  subject=$(strip_pr "$(git log -1 --format=%s "$sha")")
  committed=$(git log -1 --format=%ct "$sha")
  age=$((NOW - committed))
  prev_subject="" prev_age="" has_parent=false
  if git rev-parse --verify -q "$sha^" >/dev/null; then
    has_parent=true
    prev_subject=$(strip_pr "$(git log -1 --format=%s "$sha^")")
    prev_age=$((NOW - $(git log -1 --format=%ct "$sha^")))
  fi
  lower=$(tr '[:upper:]' '[:lower:]' <<<"$subject")
  # Captured first: touches_app returns early, a pipe would fail on SIGPIPE.
  later_files=$(git log --format= --name-only --no-renames "$sha..$main")
  commit_files=$(git diff-tree --no-commit-id --name-only -r "$sha")
  ns=$(app_namespace "$sha" "$APP")
  why=""
  if touches_app "$APP" <<<"$commit_files"; then
    why="changes $APP"
  elif flips_namespace "$ns" <<<"$commit_files"; then
    why="changes the enforce-default-deny switch of namespace $ns"
  fi

  if [ "$has_parent" = false ]; then
    reason="the commit has no parent to revert to"
  elif touches_app "$APP" <<<"$later_files"; then
    reason="a later commit on main changes $APP (main is at ${main:0:12})"
  elif flips_namespace "$ns" <<<"$later_files"; then
    reason="a later commit on main changes the switch of namespace $ns (main is at ${main:0:12})"
  elif [ "$age" -ge "$MAX_AGE" ]; then
    reason="merged ${age}s ago, the limit is ${MAX_AGE}s"
  elif in_list "$APP" "$NO_REVERT_APPS" && ! { [ "$APP" = cilium ] && cilium_patch_bump "$sha"; }; then
    reason="$APP is never reverted automatically"
  elif [[ "$lower" == revert* ]]; then
    reason="the commit is itself a revert"
  elif [[ "$prev_subject" == *"(auto)" ]] && [ "$prev_age" -lt "$LOOP_WINDOW" ] && ! merged_again "$sha"; then
    reason="the previous commit is an automatic revert; never two in a row"
  elif [ -z "$why" ]; then
    reason="the commit changes no file of $APP"
  elif ! out=$(git merge-tree --write-tree --no-messages --merge-base="$sha" "$main" "$sha^"); then
    reason="the revert no longer applies on main ${main:0:12} (conflict)"
  else
    # `git revert` of the commit applied to main; the parent's tree when it
    # is the newest commit.
    action=revert
    revert_tree=${out%%$'\n'*}
    revert_parent=$main
    later=$(git rev-list --count "$sha..$main")
    if [[ "$prev_subject" == *"(auto)" ]] && merged_again "$sha"; then
      why="$why, merged again after its automatic revert"
    fi
    if [ "$later" -eq 0 ]; then
      reason="newest commit on main, merged ${age}s ago, $why"
    else
      reason="merged ${age}s ago, $why; $later later commit(s) on main do not"
    fi
    # `revert: <subject> (auto)`, the subject cut to 53 characters: the
    # longest title scripts/ci/check-title.sh accepts for type `revert`
    # is 68.
    inner=$(sed -E 's/[ .]+$//' <<<"${subject:0:53}")
    pr_title="revert: $inner (auto)"
  fi
fi

# The outage guard runs last, and only for a revert: it waits, and it reads
# the GitHub API and ntfy.sh.
if [ "$action" = revert ] && [ -n "$OUTAGE_CHECK" ]; then
  [ "$GUARD_WAIT" -gt 0 ] && sleep "$GUARD_WAIT"
  # A guard that fails holds nothing back; the first line, sanitised, so it
  # cannot add an output.
  raw=$("$OUTAGE_CHECK") || raw=""
  outage=$(printf '%s' "${raw%%$'\n'*}" | tr -c 'A-Za-z0-9 ,.:_()-' ' ' | cut -c1-200)
  if [ -n "${outage// /}" ]; then
    action=skip pr_title=""
    reason="outage guard: $outage"
  fi
fi

echo "app=$APP trigger=$TRIGGER dry_run=$DRY_RUN"
echo "revision=${sha:-none} subject=${subject:-n/a}"
echo "decision: $action ($reason)"
[ -n "$pr_title" ] && echo "revert pull request: $pr_title"
if [ "$action" = revert ]; then
  while read -r dep v; do
    [ -n "$v" ] || continue
    echo "renovate gate: $dep $v (no automerge until its review issue is closed)"
  done <<<"$(ar_updates "$sha")"
fi
[ "$action" = skip ] && echo "no revert and no issue; the Argo CD alerts report the failure"
[ "$DRY_RUN" = true ] && echo "dry run: nothing is created"

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  {
    echo "action=$action"
    echo "reason=$reason"
    echo "app=$APP"
    echo "trigger=$TRIGGER"
    echo "sha=$sha"
    echo "subject=$subject"
    echo "pr_title=$pr_title"
    echo "revert_tree=$revert_tree"
    echo "revert_parent=$revert_parent"
    echo "stateful=$stateful"
    echo "dry_run=$DRY_RUN"
  } >> "$GITHUB_OUTPUT"
fi
