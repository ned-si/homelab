#!/bin/bash
# test_auto_rollback.sh -- scripts/ci/auto-rollback-decide.sh against a scratch
# repository, scripts/ci/auto-rollback-act.sh and scripts/ci/auto-rollback-guard.sh against
# a stubbed `gh` and `curl`, and scripts/ci/auto-rollback-keep.sh and
# -lift.sh against a fake GitHub backed by a scratch repository.
#
# The keep hooks are commands for the hook's own shell: single quotes.
# shellcheck disable=SC2016
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=tests/bash/lib.sh
. "$HERE/lib.sh"
DECIDE="$REPO_ROOT/scripts/ci/auto-rollback-decide.sh"
ACT="$REPO_ROOT/scripts/ci/auto-rollback-act.sh"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

repo="$tmp/repo"
mkdir -p "$repo"
cd "$repo"
git init -q -b main
git config user.email t@example.invalid
git config user.name t
git config commit.gpgsign false

# commit <epoch> <subject> <file>...: write each file and commit at <epoch>.
commit() {
  local when=$1 subject=$2
  shift 2
  for f in "$@"; do
    mkdir -p "$(dirname "$f")"
    echo "$subject" >> "$f"
  done
  git add -A
  GIT_AUTHOR_DATE="@$when +0000" GIT_COMMITTER_DATE="@$when +0000" git commit -qm "$subject"
  git rev-parse HEAD
}

T0=1700000000
base=$(commit "$T0" "chore: init" README.md)
c_immich=$(commit $((T0 + 100)) "feat(immich): update chart to 0.10.0 (#12)" \
  clusters/homelab/apps/immich.yaml deploy/clusters/homelab/apps/application-immich.yaml)
git update-ref refs/remotes/origin/main HEAD

# run_decide <env...>: run the script, print its GITHUB_OUTPUT.
run_decide() {
  local out="$tmp/out.$RANDOM"
  : > "$out"
  env GITHUB_OUTPUT="$out" NOW=$((T0 + 700)) "$@" "$DECIDE" >/dev/null 2>"$tmp/err" || {
    echo "rc=$?"
    cat "$tmp/err"
  }
  cat "$out"
}
get() { sed -n "s/^$1=//p" <<<"$2"; }
# check <name> <command...>: ok when the command succeeds.
check() {
  local name=$1
  shift
  if "$@" >/dev/null 2>&1; then ok "$name"; else bad "$name"; fi
}

echo "decide"
o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="0.10.0 $c_immich $c_immich")
expect_eq "newest attributable commit is reverted" revert "$(get action "$o")"
expect_eq "chart versions in the revision list are skipped" "$c_immich" "$(get sha "$o")"
expect_eq "PR title" "revert: feat(immich): update chart to 0.10.0 (auto)" "$(get pr_title "$o")"
expect_eq "revert tree is the parent's tree" "$(git rev-parse "$base^{tree}")" "$(get revert_tree "$o")"
expect_eq "immich is stateful" true "$(get stateful "$o")"
expect_eq "dry_run defaults to false" false "$(get dry_run "$o")"
check "PR title passes check-title.sh" "$REPO_ROOT/scripts/ci/check-title.sh" "$(get pr_title "$o")"

o=$(run_decide APP=immich TRIGGER=on-sync-failed REVISION="$c_immich" DRY_RUN=true)
expect_eq "dry run is reported" true "$(get dry_run "$o")"
expect_eq "dry run still decides" revert "$(get action "$o")"

o=$(run_decide APP=mealie TRIGGER=on-health-degraded REVISION="$c_immich")
expect_eq "commit that does not touch the app: skip" skip "$(get action "$o")"
expect_contains "reason names the app" "changes no file of mealie" "$(get reason "$o")"

o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="$c_immich" NOW=$((T0 + 100 + 3600)))
expect_eq "older than 1 h: skip" skip "$(get action "$o")"

o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="1.2.3 0000000000000000000000000000000000000000")
expect_eq "no commit of main in the revision: skip" skip "$(get action "$o")"
expect_eq "no commit: empty sha" "" "$(get sha "$o")"

o=$(run_decide APP='bad;app' TRIGGER=on-health-degraded REVISION="$c_immich")
expect_contains "invalid app name is refused" "rc=1" "$o"
o=$(run_decide APP=immich TRIGGER=on-anything REVISION="$c_immich")
expect_contains "invalid trigger is refused" "rc=1" "$o"
o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="$c_immich
action=revert")
expect_eq "a newline in the revision cannot add an output" 1 "$(grep -c '^action=' <<<"$o")"

c_cilium=$(commit $((T0 + 200)) "feat(network): update Cilium to 1.18.0" \
  clusters/homelab/infrastructure/cilium.yaml infrastructure/cilium/values.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="$c_immich")
expect_eq "a later merge of another app: still a revert" revert "$(get action "$o")"
expect_eq "later merge: the revert is built on main" "$c_cilium" "$(get revert_parent "$o")"
expect_contains "later merge: reason counts it" "1 later commit(s) on main do not" "$(get reason "$o")"
t=$(get revert_tree "$o")
check "later merge: the revert drops the immich change" [ -z "$(git ls-tree -r "$t" clusters/homelab/apps/immich.yaml)" ]
check "later merge: the revert keeps the cilium change" [ -n "$(git ls-tree -r "$t" clusters/homelab/infrastructure/cilium.yaml)" ]
o=$(run_decide APP=cilium TRIGGER=on-health-degraded REVISION="$c_cilium")
expect_eq "cilium is never reverted" skip "$(get action "$o")"
expect_contains "cilium reason" "never reverted automatically" "$(get reason "$o")"

c_dcsi=$(commit $((T0 + 250)) "feat(storage): update democratic-csi to 0.16.0" \
  deploy/clusters/homelab/infrastructure/application-democratic-csi.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=democratic-csi TRIGGER=on-sync-failed REVISION="$c_dcsi")
expect_eq "democratic-csi is never reverted" skip "$(get action "$o")"

c_rev=$(commit $((T0 + 300)) "revert: feat(storage): update democratic-csi to 0.16.0 (auto) (#20)" \
  deploy/clusters/homelab/infrastructure/application-democratic-csi.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=democratic-csi TRIGGER=on-sync-failed REVISION="$c_rev" NO_REVERT_APPS=cilium)
expect_eq "a revert is never reverted" skip "$(get action "$o")"

c_kps=$(commit $((T0 + 400)) "feat(monitoring): update kube-prometheus-stack" \
  platform/kube-prometheus-stack/values.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-degraded REVISION="$c_kps")
expect_eq "right after an automatic revert: skip" skip "$(get action "$o")"
expect_contains "loop guard reason" "never two in a row" "$(get reason "$o")"
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-degraded REVISION="$c_kps" \
  LOOP_WINDOW=50)
expect_eq "an old automatic revert does not block" revert "$(get action "$o")"
expect_eq "kube-prometheus-stack is not stateful" false "$(get stateful "$o")"

c_sec=$(commit $((T0 + 500)) "feat(secrets): seal the notifications token" \
  platform/secrets/argocd-notifications.sops.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=secrets-platform TRIGGER=on-sync-failed REVISION="$c_sec")
expect_eq "secrets-<layer> maps to <layer>/secrets/" revert "$(get action "$o")"

long="feat(monitoring): update kube-prometheus-stack and every one of its CRDs (#30) (#31)"
c_long=$(commit $((T0 + 600)) "$long" deploy/platform/kube-prometheus-stack/routes/x.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-degraded REVISION="$c_long")
t=$(get pr_title "$o")
expect_eq "long subject: still a revert" revert "$(get action "$o")"
check "long subject: title under 70 ($t)" [ "${#t}" -lt 70 ]
check "long title passes check-title.sh" "$REPO_ROOT/scripts/ci/check-title.sh" "$t"

echo "decide: a cilium patch update is reverted, nothing else of cilium"
# pin <when> <subject> <version>: write the cilium chart pins, commit.
pin() {
  local when=$1 subject=$2 v=$3
  mkdir -p clusters/homelab/infrastructure deploy/clusters/homelab/infrastructure ci
  printf '      targetRevision: %s\n' "$v" > clusters/homelab/infrastructure/cilium.yaml
  printf '    targetRevision: %s\n' "$v" > deploy/clusters/homelab/infrastructure/application-cilium.yaml
  printf 'cilium:\n  version: %s\n' "$v" > ci/helm-releases.yaml
  git add -A
  GIT_AUTHOR_DATE="@$when +0000" GIT_COMMITTER_DATE="@$when +0000" git commit -qm "$subject"
  git rev-parse HEAD
}
pin $((T0 + 605)) "chore: cilium pins" 1.20.3 >/dev/null
c_cpatch=$(pin $((T0 + 610)) "chore(deps): update chart cilium to v1.20.4 (#654)" 1.20.4)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=cilium TRIGGER=on-sync-failed REVISION="$c_cpatch")
expect_eq "cilium patch update: revert" revert "$(get action "$o")"
c_cminor=$(pin $((T0 + 620)) "chore(deps): update chart cilium to v1.21.0 (#700)" 1.21.0)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=cilium TRIGGER=on-sync-failed REVISION="$c_cminor")
expect_eq "cilium minor update: skip" skip "$(get action "$o")"
c_cval=$(commit $((T0 + 630)) "feat(network): cilium values" infrastructure/cilium/values.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=cilium TRIGGER=on-sync-failed REVISION="$c_cval")
expect_eq "cilium values change: skip" skip "$(get action "$o")"

echo "decide: a failing PostSync smoke test (on-sync-failed)"
# The hook fails the sync of the merge that broke the app: that merge is
# reverted. The revert's sync runs the hook again; when it fails too, the
# answer is a skip, never a second revert.
c_bump=$(commit $((T0 + 650)) "chore(deps): update mealie to v3.29.0 (#40)" \
  apps/mealie/deployment.yaml deploy/apps/mealie/deployment-mealie.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_bump")
expect_eq "PostSync failure of the newest merge: revert" revert "$(get action "$o")"
expect_eq "revert title" "revert: chore(deps): update mealie to v3.29.0 (auto)" "$(get pr_title "$o")"
c_auto=$(commit $((T0 + 660)) "revert: chore(deps): update mealie to v3.29.0 (auto) (#41)" \
  apps/mealie/deployment.yaml deploy/apps/mealie/deployment-mealie.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_auto")
expect_eq "PostSync failure of the revert itself: skip" skip "$(get action "$o")"
expect_contains "no revert of a revert" "itself a revert" "$(get reason "$o")"
c_next=$(commit $((T0 + 670)) "fix(mealie): pin the old image tag (#42)" apps/mealie/deployment.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_next")
expect_eq "PostSync failure right after an automatic revert: skip" skip "$(get action "$o")"

echo "decide: the Renovate train merged another app after the breaking one (#1467)"
# 2026-11-17: paperless degraded after its update, prowlarr merged next.
c_pl=$(commit $((T0 + 680)) "chore(deps): update paperless-ngx to v3.5.0 (#1464)" \
  apps/paperless/deployment.yaml deploy/apps/paperless/deployment-paperless.yaml)
c_pw=$(commit $((T0 + 685)) "chore(deps): update prowlarr to v2.1.0 (#1465)" \
  apps/theater/prowlarr.yaml deploy/apps/theater/deployment-prowlarr.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=paperless TRIGGER=on-health-degraded REVISION="$c_pl")
expect_eq "breaking merge, not the newest: revert" revert "$(get action "$o")"
expect_eq "train: the reverted commit" "$c_pl" "$(get sha "$o")"
expect_eq "train: built on main" "$c_pw" "$(get revert_parent "$o")"
expect_eq "train: paperless is stateful" true "$(get stateful "$o")"
t=$(get revert_tree "$o")
expect_eq "train: the revert is git revert on main" \
  "$(git merge-tree --write-tree --merge-base="$c_pl" "$c_pw" "$c_pl^")" "$t"
check "train: paperless back to before the update" [ -z "$(git ls-tree -r "$t" apps/paperless/deployment.yaml)" ]
expect_eq "train: prowlarr update kept" "$(git rev-parse "$c_pw:apps/theater/prowlarr.yaml")" \
  "$(git rev-parse "$t:apps/theater/prowlarr.yaml")"
o=$(run_decide APP=paperless TRIGGER=on-health-degraded REVISION="$c_pl" NOW=$((T0 + 680 + 3600)))
expect_eq "train: the age limit still applies" skip "$(get action "$o")"
c_plfix=$(commit $((T0 + 690)) "fix(paperless): allow the public host (#1466)" apps/paperless/deployment.yaml)
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=paperless TRIGGER=on-health-degraded REVISION="$c_pl")
expect_eq "a later commit changes the app: skip" skip "$(get action "$o")"
expect_contains "later change: reason" "a later commit on main changes paperless" "$(get reason "$o")"
o=$(run_decide APP=paperless TRIGGER=on-health-degraded REVISION="$c_plfix")
expect_eq "the later commit itself is reverted when it breaks" revert "$(get action "$o")"

# A shared file (ci/helm-releases.yaml) changed next to the same line by the
# next merge: the revert does not apply.
c_ha=$(commit $((T0 + 695)) "chore(deps): update home-assistant to v2026.11.1 (#1470)" \
  apps/home-assistant/deployment.yaml ci/helm-releases.yaml)
commit $((T0 + 698)) "chore(deps): update chart signoz to v0.99.1 (#1471)" \
  platform/signoz/values.yaml ci/helm-releases.yaml >/dev/null
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=home-assistant TRIGGER=on-health-degraded REVISION="$c_ha")
expect_eq "revert conflicts with a later merge: skip" skip "$(get action "$o")"
expect_contains "conflict: reason" "no longer applies" "$(get reason "$o")"
expect_eq "conflict: no revert tree" "" "$(get revert_tree "$o")"

echo "decide: outage guard"
# OUTAGE_CHECK is a command; its first line is the outage reason.
mkdir -p "$tmp/guards"
printf '#!/bin/bash\necho "3 apps failed within 10 minutes: a b c"\necho "action=revert"\n' > "$tmp/guards/outage"
printf '#!/bin/bash\nexit 0\n' > "$tmp/guards/calm"
printf '#!/bin/bash\necho "half a line"\nexit 1\n' > "$tmp/guards/broken"
chmod +x "$tmp/guards"/*
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_bump" MAIN_REF="$c_bump" OUTAGE_CHECK="$tmp/guards/outage")
expect_eq "outage: the revert is skipped" skip "$(get action "$o")"
expect_contains "outage: reason" "outage guard: 3 apps failed within 10 minutes" "$(get reason "$o")"
expect_eq "outage: no pull request title" "" "$(get pr_title "$o")"
expect_eq "outage: its second line cannot add an output" 1 "$(grep -c '^action=' <<<"$o")"
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_bump" MAIN_REF="$c_bump" OUTAGE_CHECK="$tmp/guards/calm")
expect_eq "no outage: revert" revert "$(get action "$o")"
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_bump" MAIN_REF="$c_bump" OUTAGE_CHECK="$tmp/guards/broken")
expect_eq "a failing guard holds nothing back" revert "$(get action "$o")"
o=$(run_decide APP=paperless TRIGGER=on-health-degraded REVISION="$c_pl" MAIN_REF="$c_pw" OUTAGE_CHECK="$tmp/guards/outage")
expect_eq "outage: a revert behind a later merge is skipped too" skip "$(get action "$o")"
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_auto" MAIN_REF="$c_auto" OUTAGE_CHECK="$tmp/guards/outage")
expect_contains "the guard runs only for a revert" "itself a revert" "$(get reason "$o")"
o=$(run_decide APP=mealie TRIGGER=on-sync-failed REVISION="$c_bump" GUARD_WAIT=soon)
expect_contains "invalid GUARD_WAIT is refused" "rc=1" "$o"

echo "decide: a network-policy flip of the app's namespace (#1012)"
# application <file> <namespace>: an Application with that destination.
application() {
  mkdir -p "$(dirname "$1")"
  printf 'spec:\n  destination:\n    server: https://kubernetes.default.svc\n    namespace: %s\n  project: x\n' "$2" > "$1"
}
application clusters/homelab/apps/mealie.yaml mealie
application clusters/homelab/platform/kube-prometheus-stack.yaml monitoring
git add -A
GIT_AUTHOR_DATE="@$((T0 + 800)) +0000" GIT_COMMITTER_DATE="@$((T0 + 800)) +0000" git commit -qm "chore: applications"
NP=infrastructure/network-policies/90-enforcement.yaml
SW=deploy/infrastructure/network-policies/ciliumnetworkpolicy-enforce-default-deny
c_flip=$(commit $((T0 + 810)) "feat(network): enforce default-deny in mealie (#1500)" "$NP" "$SW-mealie.yaml")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=mealie TRIGGER=on-health-degraded REVISION="$c_flip" NOW=$((T0 + 900)))
expect_eq "flip of the app's namespace: revert" revert "$(get action "$o")"
expect_contains "flip: reason" "enforce-default-deny switch of namespace mealie" "$(get reason "$o")"
o=$(run_decide APP=immich TRIGGER=on-health-degraded REVISION="$c_flip" NOW=$((T0 + 900)))
expect_eq "flip of another namespace: skip" skip "$(get action "$o")"
expect_contains "other namespace: reason" "changes no file of immich" "$(get reason "$o")"
o=$(run_decide APP=mealie TRIGGER=on-health-degraded REVISION="$c_flip" NOW=$((T0 + 810 + 3600)))
expect_eq "flip: the age limit still applies" skip "$(get action "$o")"
c_mon=$(commit $((T0 + 820)) "feat(network): enforce default-deny in monitoring (#1501)" "$SW-monitoring.yaml")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-degraded REVISION="$c_mon" NOW=$((T0 + 900)))
expect_eq "flip: the namespace is the Application's destination" revert "$(get action "$o")"
o=$(run_decide APP=mealie TRIGGER=on-health-degraded REVISION="$c_flip" NOW=$((T0 + 900)))
expect_eq "flip: a later flip of another namespace is kept" revert "$(get action "$o")"
commit $((T0 + 830)) "fix(network): allow mealie egress to S3 (#1502)" "$SW-mealie.yaml" >/dev/null
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=mealie TRIGGER=on-health-degraded REVISION="$c_flip" NOW=$((T0 + 900)))
expect_eq "flip: a later change of the same switch: skip" skip "$(get action "$o")"
expect_contains "later switch change: reason" "switch of namespace mealie" "$(get reason "$o")"

echo "decide: a rollout stuck in Progressing after a chart bump (#1825)"
c_v94=$(commit $((T0 + 840)) "chore(deps): update chart kube-prometheus-stack to v94.1.0 (#1811)" \
  clusters/homelab/platform/kube-prometheus-stack.yaml)
git update-ref refs/remotes/origin/main HEAD
# The trigger fires 20 minutes after the sync turned the app Progressing.
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-progressing REVISION="$c_v94" NOW=$((T0 + 840 + 1500)))
expect_eq "stuck Progressing: revert" revert "$(get action "$o")"
expect_eq "stuck Progressing: trigger passed on" on-health-progressing "$(get trigger "$o")"
o=$(run_decide APP=kube-prometheus-stack TRIGGER=on-health-progressing REVISION="$c_v94" NOW=$((T0 + 840 + 3600)))
expect_eq "stuck Progressing: the age limit still applies" skip "$(get action "$o")"

echo "decide: Renovate merged the reverted version again (#2708)"
# 2026-12-21: ClickHouse 26.12.2 broke SigNoz, was reverted (#2705), merged
# again by Renovate (#2706), and the loop guard skipped the second revert.
D1=$(printf 'a%.0s' $(seq 64)) D2=$(printf 'b%.0s' $(seq 64))
# Split, or scripts/renovate-dryrun.js takes it for an annotation of this file.
ANN="# renovate"":"
mkdir -p .github platform/foo
printf '{\n  packageRules: [\n    // %s\n  ],\n}\n' 'auto-rollback: review gates go above this line' > .github/renovate.json5
# foo_tag <tag@digest>: the annotated image tag of app foo.
foo_tag() {
  printf 'image:\n  %s datasource=docker depName=docker.io/foo/bar\n  tag: %s\n  pullPolicy: IfNotPresent\n' "$ANN" "$1" \
    > platform/foo/values.yaml
}
foo_tag "1.2.3@sha256:$D1"
git add -A
GIT_AUTHOR_DATE="@$((T0 + 850)) +0000" GIT_COMMITTER_DATE="@$((T0 + 850)) +0000" git commit -qm "chore: foo"
# renovate <epoch> <subject> <tag@digest>: a squash-merged Renovate update.
renovate() {
  foo_tag "$3"
  git add -A
  GIT_AUTHOR_NAME='renovate[bot]' GIT_AUTHOR_EMAIL='29139614+renovate[bot]@users.noreply.github.com' \
    GIT_AUTHOR_DATE="@$1 +0000" GIT_COMMITTER_DATE="@$1 +0000" git commit -qm "$2"
  git rev-parse HEAD
}
# auto_revert <epoch> <sha> <pr>: the squash merge of the automatic revert.
auto_revert() {
  git revert --no-commit "$2"
  GIT_AUTHOR_DATE="@$1 +0000" GIT_COMMITTER_DATE="@$1 +0000" \
    git commit -qm "revert: $(git log -1 --format=%s "$2" | sed -E 's/ \(#[0-9]+\)$//') (auto) (#$3)" \
    -m "This reverts commit $2."
  git rev-parse HEAD
}
c_rb=$(renovate $((T0 + 860)) "chore(deps): update foo/bar to v1.2.4 (#60)" "1.2.4@sha256:$D2")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=foo TRIGGER=on-health-degraded REVISION="$c_rb" NOW=$((T0 + 900)))
expect_eq "Renovate update: revert" revert "$(get action "$o")"
s=$(env NOW=$((T0 + 900)) APP=foo TRIGGER=on-health-degraded REVISION="$c_rb" "$DECIDE" 2>&1)
expect_contains "Renovate update: the summary names the version it gates" \
  "renovate gate: docker.io/foo/bar 1.2.4 (no automerge" "$s"
c_dg=$(renovate $((T0 + 862)) "chore(deps): update foo/bar digest (#59)" "1.2.4@sha256:$D1")
s=$(env MAIN_REF="$c_dg" NOW=$((T0 + 900)) APP=foo TRIGGER=on-health-degraded REVISION="$c_dg" "$DECIDE" 2>&1)
expect_contains "digest update: still a revert" "decision: revert" "$s"
check "digest update: no gate" [ -z "$(grep 'renovate gate' <<<"$s")" ]
git reset -q --hard "$c_rb"

c_rbr=$(auto_revert $((T0 + 870)) "$c_rb" 61)
c_rb2=$(renovate $((T0 + 880)) "chore(deps): update foo/bar to v1.2.4 (#62)" "1.2.4@sha256:$D2")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=foo TRIGGER=on-health-degraded REVISION="$c_rb2" NOW=$((T0 + 900)))
expect_eq "the same update merged again after its revert: revert" revert "$(get action "$o")"
expect_contains "merged again: reason" "merged again after its automatic revert" "$(get reason "$o")"
expect_eq "merged again: the revert undoes it" "$(git rev-parse "$c_rbr^{tree}")" "$(get revert_tree "$o")"

auto_revert $((T0 + 885)) "$c_rb2" 63 >/dev/null
c_rb3=$(renovate $((T0 + 890)) "chore(deps): update foo/bar to v1.2.4 (#64)" "1.2.4@sha256:$D2")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=foo TRIGGER=on-health-degraded REVISION="$c_rb3" NOW=$((T0 + 900)))
expect_eq "merged again a second time: skip" skip "$(get action "$o")"
expect_contains "second time: loop guard" "never two in a row" "$(get reason "$o")"

git reset -q --hard "$c_rbr"
c_other=$(renovate $((T0 + 880)) "chore(deps): update foo/bar to v1.2.5 (#65)" "1.2.5@sha256:$D2")
git update-ref refs/remotes/origin/main HEAD
o=$(run_decide APP=foo TRIGGER=on-health-degraded REVISION="$c_other" NOW=$((T0 + 900)))
expect_eq "another version after the revert: skip" skip "$(get action "$o")"
git reset -q --hard "$c_rb3"
git update-ref refs/remotes/origin/main HEAD

echo "guard"
# Fake gh (the run list) and curl (the ntfy topic) for auto-rollback-guard.sh.
GUARD="$REPO_ROOT/scripts/ci/auto-rollback-guard.sh"
mkdir -p "$tmp/gbin"
cat > "$tmp/gbin/gh" <<'EOF'
#!/bin/bash
echo "$*" >> "$GUARD_LOG"
[ "${RUNS_FAIL:-}" = 1 ] && exit 1
printf '%s' "${RUNS:-}"
EOF
cat > "$tmp/gbin/curl" <<'EOF'
#!/bin/bash
echo "curl $*" >> "$GUARD_LOG"
[ "${NTFY_FAIL:-}" = 1 ] && exit 22
printf '%s' "${NTFY_MSGS:-}"
EOF
chmod +x "$tmp/gbin/gh" "$tmp/gbin/curl"
export GUARD_LOG="$tmp/guard.log"
guard() { env PATH="$tmp/gbin:$PATH" REPO=o/r NOW=1700000600 "$@" "$GUARD" 2>"$tmp/guard.err"; }
msg() { printf '{"event":"message","time":%s,"title":"%s"}\n' "$1" "$2"; }

: > "$GUARD_LOG"
out=$(guard RUNS=$'auto-rollback immich\nauto-rollback mealie\nauto-rollback immich\nauto-rollback syncthing' NTFY_TOPIC=t)
expect_eq "3 distinct apps: outage" "3 apps failed within 10 minutes: immich mealie syncthing" "$out"
expect_contains "runs since NOW - 10 minutes" "runs?created=%3E%3D2023-11-14T22:13:20Z" "$(cat "$GUARD_LOG")"
check "several apps: ntfy not read" [ -z "$(grep '^curl' "$GUARD_LOG")" ]

out=$(guard RUNS=$'auto-rollback immich\nauto-rollback immich\nauto-rollback mealie')
expect_eq "2 apps, no topic: no outage" "" "$out"
expect_contains "no topic: warned" "NTFY_TOPIC is not set" "$(cat "$tmp/guard.err")"

out=$(guard RUNS='auto-rollback immich' NTFY_TOPIC=t \
  NTFY_MSGS="$(msg 100 'CRITICAL: HomelabNodeNotReady'; msg 200 'Warning: SLOErrorBudgetBurnSlow')")
expect_eq "node alert firing: outage" "HomelabNodeNotReady is firing" "$out"
out=$(guard RUNS='auto-rollback home' NTFY_TOPIC=t \
  NTFY_MSGS="$(msg 100 'Resolved: HomelabNodeNotReady'; msg 200 'Warning: HomelabNodeDiskPressure')")
expect_eq "disk pressure firing: outage" "HomelabNodeDiskPressure is firing" "$out"
out=$(guard RUNS='auto-rollback home' NTFY_TOPIC=t \
  NTFY_MSGS="$(msg 100 'Warning: HomelabNodeDiskPressure'; msg 200 'Resolved: HomelabNodeDiskPressure')")
expect_eq "disk pressure resolved: no outage" "" "$out"

out=$(guard RUNS='auto-rollback immich' NTFY_TOPIC=t \
  NTFY_MSGS="$(msg 300 'Resolved: HomelabNASUnreachable'; msg 100 'CRITICAL: HomelabNASUnreachable')")
expect_eq "newest NAS message is Resolved: no outage" "" "$out"

out=$(guard RUNS='auto-rollback immich' NTFY_TOPIC=t \
  NTFY_MSGS="$(msg 100 'CRITICAL: HomelabNodeNotReadyish'; msg 100 'CRITICAL: ArgoCDAppDegraded')")
expect_eq "other alerts: no outage" "" "$out"

: > "$GUARD_LOG"
out=$(guard RUNS_FAIL=1 NTFY_TOPIC=t NTFY_FAIL=1)
expect_eq "both checks failing: no outage" "" "$out"
expect_contains "run list failure warned" "cannot list" "$(cat "$tmp/guard.err")"
expect_contains "ntfy failure warned" "cannot read the ntfy topic" "$(cat "$tmp/guard.err")"
expect_contains "guard topic read with poll and since" "t-guard/json?poll=1&since=12h" "$(cat "$GUARD_LOG")"

echo "act"
install_fake_gh_act() {
  mkdir -p "$tmp/bin" "$tmp/log"
  cat > "$tmp/bin/gh" <<'EOF'
#!/bin/bash
n=$(( $(ls "$GH_LOG" | grep -c args) + 1 ))
printf '%s\n' "$*" > "$GH_LOG/$n.args"
printf '%s\n' "$GH_TOKEN" > "$GH_LOG/$n.token"
case " $* " in *" --input - "*) cat > "$GH_LOG/$n.stdin" ;; esac
case "$*" in
  # Blobs and trees go to the scratch repository act runs in.
  "api repos/o/r/git/blobs --input - --jq .sha")
    jq -r .content "$GH_LOG/$n.stdin" | base64 --decode | git hash-object -w --stdin ;;
  "api repos/o/r/git/trees --input - --jq .sha")
    idx="$GH_LOG/index.$n"
    env GIT_INDEX_FILE="$idx" git read-tree "$(jq -r .base_tree "$GH_LOG/$n.stdin")"
    jq -r '.tree[] | if .sha == null then "0 0000000000000000000000000000000000000000\t\(.path)" else "\(.mode) \(.sha)\t\(.path)" end' "$GH_LOG/$n.stdin" |
      env GIT_INDEX_FILE="$idx" git update-index --index-info
    env GIT_INDEX_FILE="$idx" git write-tree ;;
  "api repos/o/r/git/commits --input - --jq .sha") echo revertcommit ;;
  "api repos/o/r/git/ref/heads/auto-revert/"*)
    [ "${REF_EXISTS:-}" = 1 ] && { echo '{}'; exit 0; }
    echo '{"message":"Not Found"}'; exit 1 ;;
  "api repos/o/r/git/refs --input -")
    [ "${REF_EXISTS:-}${REF_RACE:-}" != "" ] && { echo "Reference already exists" >&2; exit 1; }
    echo '{}' ;;
  "api repos/o/r/issues --input - --jq .number") echo 88 ;;
  "project item-add 1 --owner o --url https://github.com/o/r/issues/88")
    [ "${BOARD_FAIL:-}" = 1 ] && exit 1
    echo '{}' ;;
  "issue comment 88 --repo o/r --body "*) ;;
  "issue close 88 --repo o/r --reason not planned --comment "*) ;;
  "api repos/o/r/pulls --input - --jq .number") echo 77 ;;
  "api repos/o/r/issues/77/labels --input -")
    [ "${LABEL_FAIL:-}" = 1 ] && exit 1
    echo '[]' ;;
  "pr merge 77 --repo o/r --auto --squash") ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
EOF
  chmod +x "$tmp/bin/gh"
}
install_fake_gh_act
reset_log() { rm -rf "$tmp/log"; mkdir -p "$tmp/log"; }
call() { { grep -l -- "$1" "$tmp/log"/*.args 2>/dev/null || true; } | head -n 1 | sed 's/\.args$//'; }

export GH_LOG="$tmp/log"
act_env=(PATH="$tmp/bin:$PATH" REPO=o/r APP=immich TRIGGER=on-health-degraded
  SHA="$c_immich" SUBJECT="feat(immich): update chart to 0.10.0"
  PR_TITLE="revert: feat(immich): update chart to 0.10.0 (auto)"
  REVERT_TREE="$(git rev-parse "$base^{tree}")" REASON="newest commit" STATEFUL=true
  BOT_TOKEN=bot-token PR_TOKEN=owner-token RUN_URL=https://example.invalid/run/1)

reset_log
if out=$(env "${act_env[@]}" ACTION=revert "$ACT" 2>&1); then ok "revert run succeeds"; else bad "revert run failed: $out"; fi
c=$(call 'git/commits')
expect_eq "commit uses the bot token" bot-token "$(cat "$c.token")"
expect_eq "commit tree" "$(git rev-parse "$base^{tree}")" "$(jq -r .tree "$c.stdin")"
expect_eq "commit parent" "$c_immich" "$(jq -r '.parents | join(",")' "$c.stdin")"
expect_eq "commit has no author, so GitHub signs it" false "$(jq -r 'has("author") or has("committer")' "$c.stdin")"
r=$(call 'git/refs')
expect_eq "branch name" "refs/heads/auto-revert/${c_immich:0:12}" "$(jq -r .ref "$r.stdin")"
p=$(call 'repos/o/r/pulls')
expect_eq "pull request uses the owner token" owner-token "$(cat "$p.token")"
expect_eq "pull request title" "revert: feat(immich): update chart to 0.10.0 (auto)" "$(jq -r .title "$p.stdin")"
expect_eq "pull request base" main "$(jq -r .base "$p.stdin")"
expect_contains "pull request has the migration note" "schema migration" "$(jq -r .body "$p.stdin")"
expect_contains "pull request links the app" "applications/argo/immich" "$(jq -r .body "$p.stdin")"
l=$(call 'issues/77/labels')
expect_eq "label auto-rollback" auto-rollback "$(jq -r '.labels | join(",")' "$l.stdin")"
m=$(call 'pr merge')
expect_eq "auto-merge uses the owner token" owner-token "$(cat "$m.token")"
check "revert: no issue is opened" [ -z "$(grep -lE 'repos/o/r/issues --input|issues\?state|/comments|^issue ' "$tmp/log"/*.args 2>/dev/null)" ]

t=$(call 'git/trees')
expect_eq "the revert tree is built on GitHub with the bot token" bot-token "$(cat "$t.token")"
expect_eq "the revert tree is built on the parent's tree" "$(git rev-parse "$c_immich^{tree}")" "$(jq -r .base_tree "$t.stdin")"
check "not a Renovate update: no gate in the body" [ -z "$(jq -r .body "$p.stdin" | grep Renovate)" ]

reset_log
out=$(env "${act_env[@]}" ACTION=revert REVERT_PARENT="$c_pw" \
  REVERT_TREE="$(git merge-tree --write-tree --merge-base="$c_immich" "$c_pw" "$c_immich^")" "$ACT" 2>&1) ||
  bad "revert on a later main failed: $out"
expect_eq "later main: the tree GitHub builds is the revert on main" \
  "$(git merge-tree --write-tree --merge-base="$c_immich" "$c_pw" "$c_immich^")" "$(jq -r .tree "$(call 'git/commits').stdin")"
expect_eq "later main: the revert commit sits on it" "$c_pw" "$(jq -r '.parents | join(",")' "$(call 'git/commits').stdin")"
expect_eq "later main: branch still named after the reverted commit" "refs/heads/auto-revert/${c_immich:0:12}" \
  "$(jq -r .ref "$(call 'git/refs').stdin")"
reset_log
if env "${act_env[@]}" ACTION=revert REVERT_PARENT=main "$ACT" >/dev/null 2>&1; then
  bad "a REVERT_PARENT that is no SHA was accepted"
else
  ok "a REVERT_PARENT that is no SHA is refused"
fi
reset_log
if env "${act_env[@]}" ACTION=revert REVERT_PARENT="$c_pw" "$ACT" >/dev/null 2>&1; then
  bad "a REVERT_TREE that is not the revert on REVERT_PARENT was accepted"
else
  ok "a REVERT_TREE that is not the revert on REVERT_PARENT is refused"
fi
check "wrong REVERT_TREE: no API call" [ -z "$(ls "$tmp/log")" ]

reset_log
out=$(env "${act_env[@]}" ACTION=revert LABEL_FAIL=1 "$ACT" 2>&1) || bad "label failure stopped the revert: $out"
check "label failure: auto-merge still on" [ -n "$(call 'pr merge')" ]

reset_log
: > "$tmp/act.out"
out=$(env "${act_env[@]}" ACTION=revert GITHUB_OUTPUT="$tmp/act.out" "$ACT" 2>&1) || bad "revert run with outputs failed: $out"
expect_eq "outputs the pull request for keep" 77 "$(sed -n 's/^pr=//p' "$tmp/act.out")"
expect_eq "outputs the revert commit for keep" revertcommit "$(sed -n 's/^commit=//p' "$tmp/act.out")"

reset_log
out=$(env "${act_env[@]}" ACTION=revert REF_EXISTS=1 "$ACT" 2>&1) || bad "existing branch run failed: $out"
check "existing branch: no second pull request" [ -z "$(call 'repos/o/r/pulls')" ]
expect_contains "existing branch: said so" "already exists" "$out"
check "existing branch: nothing created" [ -z "$(grep -lE -- '--input' "$tmp/log"/*.args 2>/dev/null)" ]

reset_log
out=$(env "${act_env[@]}" ACTION=skip STATEFUL=false "$ACT" 2>&1) || bad "skip run failed: $out"
check "skip: no API call at all" [ -z "$(ls "$tmp/log")" ]
expect_contains "skip: reason printed" "nothing to do (newest commit)" "$out"

reset_log
if env "${act_env[@]}" ACTION=revert PR_TOKEN= "$ACT" >/dev/null 2>&1; then
  bad "missing AUTO_ROLLBACK_TOKEN was accepted"
else
  ok "missing AUTO_ROLLBACK_TOKEN fails"
fi
check "missing token: no API call" [ -z "$(ls "$tmp/log")" ]

echo "act: a Renovate update is gated and gets a review issue (#2788)"
rb_env=(ACTION=revert APP=foo SHA="$c_rb" STATEFUL=false
  SUBJECT="chore(deps): update foo/bar to v1.2.4" PR_TITLE="revert: chore(deps): update foo/bar to v1.2.4 (auto)"
  REVERT_TREE="$(git rev-parse "$c_rb^^{tree}")")
reset_log
: > "$tmp/act.out"
out=$(env "${act_env[@]}" "${rb_env[@]}" GITHUB_OUTPUT="$tmp/act.out" "$ACT" 2>&1) || bad "Renovate revert failed: $out"
t=$(jq -r .tree "$(call 'git/commits').stdin")
expect_eq "Renovate revert: the image is back" "$(git show "$c_rb^:platform/foo/values.yaml")" \
  "$(git show "$t:platform/foo/values.yaml")"
cfg=$(git show "$t:.github/renovate.json5")
expect_contains "Renovate revert: the version is gated" "matchDepNames: ['docker.io/foo/bar']," "$cfg"
expect_contains "Renovate revert: that version only" "matchNewValue: '/^1\\\\.2\\\\.4\$/'," "$cfg"
expect_contains "Renovate revert: no automerge" "automerge: false," "$cfg"
expect_contains "Renovate revert: the train skips it" "addLabels: ['no-automerge']," "$cfg"
check "Renovate revert: the version is not disabled" [ -z "$(grep 'enabled: false' <<<"$cfg")" ]
expect_contains "Renovate revert: the gate names its issue" "description: 'auto-rollback gate: docker.io/foo/bar 1.2.4, review #88'," "$cfg"
expect_contains "Renovate revert: the gate names the reverted commit" "// Reverted automatically: $c_rb." "$cfg"
expect_eq "Renovate revert: nothing else changes" \
  "$({ git diff --name-only "$c_rb" "$c_rb^"; echo .github/renovate.json5; } | sort)" \
  "$(git diff --name-only "$c_rb" "$t" | sort)"
b=$(call 'git/blobs')
expect_eq "Renovate revert: the new config is uploaded" "$(git rev-parse "$t:.github/renovate.json5")" \
  "$(jq -r .content "$b.stdin" | base64 --decode | git hash-object --stdin)"
i=$(call 'repos/o/r/issues --input')
expect_eq "review issue: opened with the bot token" bot-token "$(cat "$i.token")"
expect_eq "review issue: labels" "area/delivery,type/task" "$(jq -r '.labels | join(",")' "$i.stdin")"
expect_eq "review issue: title" "Review the reverted update: chore(deps): update foo/bar to v1.2.4" "$(jq -r .title "$i.stdin")"
ib=$(jq -r .body "$i.stdin")
expect_contains "review issue: what was reverted" "reverted ${c_rb:0:12} (\`chore(deps): update foo/bar to v1.2.4\`)" "$ib"
expect_contains "review issue: why" "Argo CD reported \`on-health-degraded\` for \`foo\`" "$ib"
expect_contains "review issue: the gated version" '- `docker.io/foo/bar` `1.2.4`' "$ib"
expect_contains "review issue: the app" "https://argo.lilalala.com/applications/argo/foo" "$ib"
expect_contains "review issue: the reverted commit" "https://github.com/o/r/commit/$c_rb" "$ib"
expect_contains "review issue: its pull request" "Its pull request: #60" "$ib"
expect_contains "review issue: the run" "Workflow run: https://example.invalid/run/1" "$ib"
expect_contains "review issue: the decision" "Decision: newest commit." "$ib"
expect_contains "review issue: the runbook" "docs/runbooks/auto-rollback-review.md" "$ib"
check "review issue: opened before the commit" [ "${i##*/}" -lt "$(c=$(call 'git/commits'); echo "${c##*/}")" ]
expect_eq "review issue: on the board with the owner token" owner-token "$(cat "$(call 'project item-add').token")"
c=$(call 'issue comment 88')
expect_contains "review issue: links the revert" "Revert pull request: #77." "$(cat "$c.args")"
pb=$(jq -r .body "$(call 'repos/o/r/pulls').stdin")
expect_contains "Renovate revert: the body links the review" "Review: #88" "$pb"
expect_contains "Renovate revert: the body names the gate" \
  'Renovate: `docker.io/foo/bar` `1.2.4` no longer automerges' "$pb"
expect_eq "Renovate revert: outputs the issue for keep" 88 "$(sed -n 's/^issue=//p' "$tmp/act.out")"

reset_log
out=$(env "${act_env[@]}" "${rb_env[@]}" BOARD_FAIL=1 "$ACT" 2>&1) || bad "board failure stopped the revert: $out"
expect_contains "board failure: warned" "could not add #88 to the board" "$out"
check "board failure: auto-merge still on" [ -n "$(call 'pr merge')" ]

reset_log
out=$(env "${act_env[@]}" "${rb_env[@]}" REF_RACE=1 "$ACT" 2>&1) || bad "branch race failed: $out"
check "branch race: no pull request" [ -z "$(call 'repos/o/r/pulls')" ]
expect_contains "branch race: the issue is closed as a duplicate" "Duplicate" "$(cat "$(call 'issue close 88').args")"

reset_log
out=$(env "${act_env[@]}" "${rb_env[@]}" DRY_RUN=1 BOT_TOKEN= PR_TOKEN= "$ACT" 2>&1) || bad "dry run failed: $out"
check "dry run: no API call at all" [ -z "$(ls "$tmp/log")" ]
expect_contains "dry run: the issue it would open" 'would open issue "Review the reverted update: chore(deps): update foo/bar to v1.2.4"' "$out"
expect_contains "dry run: the gate" "+      automerge: false," "$out"
expect_contains "dry run: the pull request" "would open pull request" "$out"
expect_contains "dry run: said so" "dry run: nothing is created" "$out"

echo "keep"
# A fake GitHub: the repository $UP stands for the one on GitHub, the fake gh
# stores blobs, trees, commits and refs in it, and the pull request's head is
# its auto-revert/ branch. On the n-th `pr view`, $HOOKS/<n> runs first (it
# moves main, merges or closes the pull request). The merge state comes from
# $KLOG/mstate (BEHIND by default, as under strict).
KEEP="$REPO_ROOT/scripts/ci/auto-rollback-keep.sh"
mkdir -p "$tmp/kbin"
cat > "$tmp/kbin/gh" <<'EOF'
#!/bin/bash
set -euo pipefail
n=$(( $(ls "$KLOG" | grep -c args || true) + 1 ))
printf '%s\n' "$*" > "$KLOG/$n.args"
printf '%s\n' "$GH_TOKEN" > "$KLOG/$n.token"
in=""
case " $* " in *" --input - "*) in=$(cat); printf '%s' "$in" > "$KLOG/$n.stdin" ;; esac
up() { git -C "$UP" "$@"; }
case "$*" in
  "pr view 77 --repo o/r --json state,headRefOid,mergeStateStatus --jq "*)
    v=$(( $(cat "$KLOG/views" 2>/dev/null || echo 0) + 1 ))
    echo "$v" > "$KLOG/views"
    if [ -x "$HOOKS/$v" ]; then "$HOOKS/$v" >/dev/null; fi
    echo "$(cat "$KLOG/state" 2>/dev/null || echo OPEN) $(up for-each-ref --format='%(objectname)' refs/heads/auto-revert/) $(cat "$KLOG/mstate" 2>/dev/null || echo BEHIND)" ;;
  "pr close 77 --repo o/r --comment "*) echo CLOSED > "$KLOG/state" ;;
  "api repos/o/r/git/blobs --input - --jq .sha")
    jq -r .content <<<"$in" | base64 --decode | up hash-object -w --stdin ;;
  "api repos/o/r/git/trees --input - --jq .sha")
    idx="$KLOG/index.$n"
    env GIT_INDEX_FILE="$idx" git -C "$UP" read-tree "$(jq -r .base_tree <<<"$in")"
    jq -r '.tree[] | if .sha == null then "0 0000000000000000000000000000000000000000\t\(.path)" else "\(.mode) \(.sha)\t\(.path)" end' <<<"$in" |
      env GIT_INDEX_FILE="$idx" git -C "$UP" update-index --index-info
    env GIT_INDEX_FILE="$idx" git -C "$UP" write-tree ;;
  "api repos/o/r/git/commits --input - --jq .sha")
    up commit-tree "$(jq -r .tree <<<"$in")" -p "$(jq -r '.parents[0]' <<<"$in")" -m "$(jq -r .message <<<"$in")" ;;
  "api repos/o/r/git/commits/"*" --jq .message")
    up log -1 --format=%B "${2##*/}" ;;
  "api -X PATCH repos/o/r/git/refs/heads/"*" --input -")
    up update-ref "refs/heads/${4#repos/o/r/git/refs/heads/}" "$(jq -r .sha <<<"$in")" ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$tmp/kbin/gh"

# vals <line 2> <line 9>: a ten-line values file.
vals() {
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    case $i in 2) echo "k2: $1" ;; 9) echo "k9: $2" ;; *) echo "k$i: v$i" ;; esac
  done
}
vals v2 v9 > "$tmp/vals.base"
vals bad v9 > "$tmp/vals.bad"
vals bad new9 > "$tmp/vals.later"
vals other v9 > "$tmp/vals.conflict"

# keep_setup <name>: a fresh GitHub repository $K/up with main at the bad
# commit (line 2 changed, app/new.yaml added), the revert commit act made on
# branch auto-revert/<sha12>, and the runner's clone $K/work.
# keep_setup <name> renovate: the bad commit is also a Renovate update of an
# annotated image tag, and the base has the gate marker in renovate.json5.
keep_setup() {
  K="$tmp/keep-$1"
  mkdir -p "$K/up/app" "$K/up/.github" "$K/log" "$K/hooks"
  (
    cd "$K/up"
    git init -q -b main
    git config user.email t@example.invalid
    git config user.name t
    git config commit.gpgsign false
    cp "$tmp/vals.base" app/values.yaml
    echo one > other.txt
    if [ "${2:-}" = renovate ]; then
      printf '{\n  packageRules: [\n    // auto-rollback: review gates go above this line\n  ],\n}\n' > .github/renovate.json5
      printf '%s datasource=docker depName=foo/bar\ntag: 1.0.0\n' "$ANN" > app/image.yaml
    fi
    git add -A && git commit -qm "chore: base"
    cp "$tmp/vals.bad" app/values.yaml
    echo new > app/new.yaml
    if [ "${2:-}" = renovate ]; then
      printf '%s datasource=docker depName=foo/bar\ntag: 1.0.1\n' "$ANN" > app/image.yaml
      export GIT_AUTHOR_NAME='renovate[bot]' GIT_AUTHOR_EMAIL='29139614+renovate[bot]@users.noreply.github.com'
    fi
    git add -A && git commit -qm "feat(app): break it (#5)"
  )
  k_bad=$(git -C "$K/up" rev-parse main)
  k_act=$(git -C "$K/up" commit-tree "$(git -C "$K/up" rev-parse "$k_bad^^{tree}")" -p "$k_bad" \
    -m "revert: feat(app): break it (auto)" -m "This reverts commit $k_bad.")
  git -C "$K/up" update-ref "refs/heads/auto-revert/${k_bad:0:12}" "$k_act"
  git clone -q "$K/up" "$K/work"
}
# hook <n> <commands>: run <commands> in $UP on the n-th check.
hook() { printf '#!/bin/bash\nset -e\ncd "$UP"\n%s\n' "$2" > "$K/hooks/$1"; chmod +x "$K/hooks/$1"; }
on_main() { printf 'cp %s app/values.yaml\n%s\ngit add -A\ngit commit -qm "%s"' "$1" "$2" "$3"; }
keep() {
  (cd "$K/work" && env PATH="$tmp/kbin:$PATH" UP="$K/up" KLOG="$K/log" HOOKS="$K/hooks" \
    REPO=o/r PR=77 SHA="$k_bad" HEAD_SHA="$k_act" BOT_TOKEN=bot-token PR_TOKEN=owner-token \
    POLL=0 MAX_POLLS=6 "$@" "$KEEP" 2>&1)
}
kcall() { { grep -l -- "$1" "$K/log"/*.args 2>/dev/null || true; } | sed 's/\.args$//'; }
head_of() { git -C "$K/up" rev-parse "refs/heads/auto-revert/${k_bad:0:12}"; }

keep_setup moved
hook 2 "$(on_main "$tmp/vals.later" "echo two > other.txt" "fix(other): unrelated (#6)")"
hook 4 "$(on_main "$tmp/vals.later" "echo three > other.txt" "fix(other): again (#7)")"
hook 6 'echo MERGED > "$KLOG/state"'
if out=$(keep); then ok "main moved twice: keep succeeds"; else bad "main moved twice: keep failed: $out"; fi
expect_contains "main moved: merged at the end" "#77 merged" "$out"
expect_eq "main moved: rebuilt once per move" 2 "$(grep -c 'rebuilt as' <<<"$out")"
h=$(head_of)
expect_eq "rebuilt revert sits on the newest main" "$(git -C "$K/up" rev-parse main)" "$(git -C "$K/up" rev-parse "$h^")"
expect_eq "rebuilt revert undoes the bad line, keeps the later one" "$(sed 's/k9: v9/k9: new9/' "$tmp/vals.base")" \
  "$(git -C "$K/up" show "$h:app/values.yaml")"
check "rebuilt revert deletes the added file" [ -z "$(git -C "$K/up" ls-tree "$h" app/new.yaml)" ]
expect_eq "rebuilt revert keeps later changes to other files" three "$(git -C "$K/up" show "$h:other.txt")"
expect_eq "rebuilt revert keeps the message" "$(git -C "$K/up" log -1 --format=%B "$k_act")" "$(git -C "$K/up" log -1 --format=%B "$h")"
expect_eq "rebuilt revert equals git revert on main" "$(git -C "$K/up" merge-tree --write-tree --merge-base="$k_bad" main "$k_bad^")" \
  "$(git -C "$K/up" rev-parse "$h^{tree}")"
c=$(kcall 'git/commits --input' | head -n 1)
expect_eq "rebuild: commit uses the bot token" bot-token "$(cat "$c.token")"
expect_eq "rebuild: commit has no author, so GitHub signs it" false "$(jq -r 'has("author") or has("committer")' "$c.stdin")"
p=$(kcall 'PATCH' | head -n 1)
expect_eq "rebuild: branch moved with the owner token, so ci runs" owner-token "$(cat "$p.token")"
expect_eq "rebuild: branch moved with force" true "$(jq -r .force "$p.stdin")"
expect_eq "rebuild: blobs use the bot token" bot-token "$(cat "$(kcall 'git/blobs' | head -n 1).token")"

keep_setup renovate renovate
hook 2 "$(on_main "$tmp/vals.later" "echo two > other.txt" "fix(other): unrelated (#6)")"
hook 4 'echo MERGED > "$KLOG/state"'
out=$(keep ISSUE=88) || bad "Renovate update: keep failed: $out"
h=$(head_of)
expect_contains "rebuilt Renovate revert keeps the gate" "matchNewValue: '/^1\\\\.0\\\\.1\$/'," \
  "$(git -C "$K/up" show "$h:.github/renovate.json5")"
expect_contains "rebuilt Renovate revert keeps its issue" "review #88'," "$(git -C "$K/up" show "$h:.github/renovate.json5")"
expect_eq "rebuilt Renovate revert undoes the tag" 'tag: 1.0.0' "$(git -C "$K/up" show "$h:app/image.yaml" | tail -n 1)"
expect_eq "rebuilt Renovate revert keeps the later change" two "$(git -C "$K/up" show "$h:other.txt")"

keep_setup still
hook 3 'echo MERGED > "$KLOG/state"'
out=$(keep) || bad "main still: keep failed: $out"
check "main still: nothing rebuilt" [ -z "$(kcall 'git/')" ]
expect_eq "main still: head untouched" "$k_act" "$(head_of)"

# The revert act built on a later main (#1467): BASE is that main, so nothing
# is rebuilt until main moves past it.
keep_setup later
(cd "$K/up" && echo later > other.txt && git add -A && git commit -qm "fix(other): later (#6)")
k_main=$(git -C "$K/up" rev-parse main)
k_act=$(git -C "$K/up" commit-tree \
  "$(git -C "$K/up" merge-tree --write-tree --merge-base="$k_bad" "$k_main" "$k_bad^")" -p "$k_main" \
  -m "revert: feat(app): break it (auto)" -m "This reverts commit $k_bad.")
git -C "$K/up" update-ref "refs/heads/auto-revert/${k_bad:0:12}" "$k_act"
git -C "$K/work" fetch -q origin
hook 3 'echo MERGED > "$KLOG/state"'
out=$(keep BASE="$k_main") || bad "built on a later main: keep failed: $out"
check "built on a later main: nothing rebuilt" [ -z "$(kcall 'git/')" ]
expect_eq "built on a later main: head untouched" "$k_act" "$(head_of)"
if keep BASE=main >/dev/null; then bad "bad BASE accepted"; else ok "bad BASE refused"; fi

keep_setup conflict
hook 1 "$(on_main "$tmp/vals.conflict" "rm app/new.yaml" "fix(app): another fix (#6)")"
if out=$(keep); then bad "conflict: keep succeeded"; else ok "conflict: keep fails"; fi
expect_contains "conflict: said so" "no longer applies" "$out"
check "conflict: branch not moved" [ -z "$(kcall 'PATCH')" ]
expect_eq "conflict: head untouched" "$k_act" "$(head_of)"

keep_setup undone
hook 1 "$(on_main "$tmp/vals.base" "rm app/new.yaml" "revert: feat(app): break it (#6)")"
out=$(keep) || bad "already undone: keep failed: $out"
expect_contains "already undone: said so" "already undoes" "$out"
c=$(kcall 'pr close')
check "already undone: pull request closed" [ -n "$c" ]
expect_eq "already undone: closed with the owner token" owner-token "$(cat "$c.token")"
expect_contains "already undone: automation comment" "**[automation]**" "$(cat "$c.args")"
check "already undone: branch not moved" [ -z "$(kcall 'PATCH')" ]

keep_setup closed
echo CLOSED > "$K/log/state"
out=$(keep) || bad "closed: keep failed: $out"
expect_contains "closed: said so" "was closed" "$out"
check "closed: one check only" [ "$(cat "$K/log/views")" = 1 ]

keep_setup pushed
hook 1 "$(on_main "$tmp/vals.later" "" "fix(other): unrelated (#6)")
git update-ref refs/heads/auto-revert/${k_bad:0:12} main"
out=$(keep) || bad "pushed by someone: keep failed: $out"
expect_contains "pushed by someone: left as is" "by someone else" "$out"
check "pushed by someone: branch not moved" [ -z "$(kcall 'PATCH')" ]

# Without strict (docs/decisions.md#merging-without-an-up-to-date-branch),
# a revert that GitHub can merge as it is keeps its head, so its ci goes on.
keep_setup clean
echo CLEAN > "$K/log/mstate"
hook 2 "$(on_main "$tmp/vals.later" "echo two > other.txt" "fix(other): unrelated (#6)")"
hook 5 'echo MERGED > "$KLOG/state"'
out=$(keep) || bad "not strict: keep failed: $out"
expect_contains "not strict: merged" "#77 merged" "$out"
expect_eq "not strict: checked once per move of main" 1 "$(grep -c 'not rebuilt' <<<"$out")"
check "not strict: nothing rebuilt" [ -z "$(kcall 'git/')" ]
expect_eq "not strict: head untouched" "$k_act" "$(head_of)"

keep_setup clean-conflict
echo CLEAN > "$K/log/mstate"
hook 1 "$(on_main "$tmp/vals.conflict" "rm app/new.yaml" "fix(app): another fix (#6)")"
if out=$(keep); then bad "not strict, conflict: keep succeeded"; else ok "not strict, conflict: keep fails"; fi
expect_contains "not strict, conflict: said so" "no longer applies" "$out"
check "not strict, conflict: branch not moved" [ -z "$(kcall 'PATCH')" ]

keep_setup clean-undone
echo CLEAN > "$K/log/mstate"
hook 1 "$(on_main "$tmp/vals.base" "rm app/new.yaml" "revert: feat(app): break it (#6)")"
out=$(keep) || bad "not strict, already undone: keep failed: $out"
check "not strict, already undone: pull request closed" [ -n "$(kcall 'pr close')" ]

keep_setup unknown
echo UNKNOWN > "$K/log/mstate"
hook 2 "$(on_main "$tmp/vals.later" "echo two > other.txt" "fix(other): unrelated (#6)")"
hook 3 'echo BEHIND > "$KLOG/mstate"'
hook 5 'echo MERGED > "$KLOG/state"'
out=$(keep) || bad "unknown, then behind: keep failed: $out"
expect_eq "unknown, then behind: rebuilt once" 1 "$(grep -c 'rebuilt as' <<<"$out")"
expect_eq "unknown, then behind: on the newest main" "$(git -C "$K/up" rev-parse main)" "$(git -C "$K/up" rev-parse "$(head_of)^")"

keep_setup timeout
if out=$(keep MAX_POLLS=2); then bad "timeout: keep succeeded"; else ok "timeout: keep fails"; fi
expect_contains "timeout: said so" "still open after 2 checks" "$out"

if keep SHA=nope >/dev/null; then bad "bad SHA accepted"; else ok "bad SHA refused"; fi
if keep ISSUE='1;x' >/dev/null; then bad "bad ISSUE accepted"; else ok "bad ISSUE refused"; fi

echo "lift (#2788)"
# A fake GitHub on the scratch repository lift runs in: issue states in
# $LLOG/issue.<n> (default OPEN), the lift branch as a local ref, one pull
# request (number 99) once opened.
LIFT="$REPO_ROOT/scripts/ci/auto-rollback-lift.sh"
mkdir -p "$tmp/lbin"
cat > "$tmp/lbin/gh" <<'EOF'
#!/bin/bash
set -euo pipefail
n=$(( $(ls "$LLOG" | grep -c args || true) + 1 ))
printf '%s\n' "$*" > "$LLOG/$n.args"
printf '%s\n' "$GH_TOKEN" > "$LLOG/$n.token"
in=""
case " $* " in *" --input - "*) in=$(cat); printf '%s' "$in" > "$LLOG/$n.stdin" ;; esac
ref=refs/heads/auto-rollback/lift-gates
case "$*" in
  "issue view "*" --repo o/r --json state --jq .state") cat "$LLOG/issue.$3" 2>/dev/null || echo OPEN ;;
  "issue close "*" --repo o/r --reason "*) echo CLOSED > "$LLOG/issue.$3" ;;
  "api repos/o/r/git/ref/heads/auto-rollback/lift-gates --jq .object.sha")
    git rev-parse -q --verify "$ref" || { echo '{"message":"Not Found"}'; exit 1; } ;;
  "api repos/o/r/git/commits/"*" --jq "*)
    c=${2##*/}
    echo "$(git rev-parse "$c^{tree}") $(git rev-parse "$c^")" ;;
  "api repos/o/r/git/blobs --input - --jq .sha")
    jq -r .content <<<"$in" | base64 --decode | git hash-object -w --stdin ;;
  "api repos/o/r/git/trees --input - --jq .sha")
    idx="$LLOG/index.$n"
    env GIT_INDEX_FILE="$idx" git read-tree "$(jq -r .base_tree <<<"$in")"
    jq -r '.tree[] | "\(.mode) \(.sha)\t\(.path)"' <<<"$in" | env GIT_INDEX_FILE="$idx" git update-index --index-info
    env GIT_INDEX_FILE="$idx" git write-tree ;;
  "api repos/o/r/git/commits --input - --jq .sha")
    git commit-tree "$(jq -r .tree <<<"$in")" -p "$(jq -r '.parents[0]' <<<"$in")" -m "$(jq -r .message <<<"$in")" ;;
  "api repos/o/r/git/refs --input -") git update-ref "$(jq -r .ref <<<"$in")" "$(jq -r .sha <<<"$in")" ;;
  "api -X PATCH repos/o/r/git/refs/heads/auto-rollback/lift-gates --input -") git update-ref "$ref" "$(jq -r .sha <<<"$in")" ;;
  "pr list --repo o/r --head auto-rollback/lift-gates --state open --json number --jq "*) cat "$LLOG/pr" 2>/dev/null || true ;;
  "api repos/o/r/pulls --input - --jq .number") echo 99 > "$LLOG/pr"; echo 99 ;;
  "pr merge 99 --repo o/r --auto --squash") ;;
  "api -X PATCH repos/o/r/pulls/99 --input -") ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
EOF
chmod +x "$tmp/lbin/gh"

L="$tmp/lift"
mkdir -p "$L/repo/.github" "$L/repo/app" "$L/log"
cd "$L/repo"
git init -q -b main
git config user.email t@example.invalid
git config user.name t
git config commit.gpgsign false
printf '{\n  packageRules: [\n    // auto-rollback: review gates go above this line\n  ],\n}\n' > .github/renovate.json5
lift_tag() {
  printf '%s datasource=docker depName=foo/bar\ntag: %s\n%s datasource=docker depName=baz/qux\ntag: 3.0.0\n' "$ANN" "$1" "$ANN" > app/image.yaml
}
lift_tag 1.0.0
git add -A && git commit -qm "chore: base"
l_base=$(git rev-parse HEAD)
lift_renovate() {
  lift_tag "$1"
  git add -A
  GIT_AUTHOR_NAME='renovate[bot]' GIT_AUTHOR_EMAIL='29139614+renovate[bot]@users.noreply.github.com' \
    git commit -qm "chore(deps): update foo/bar to v$1 (#$2)"
  git rev-parse HEAD
}
l_bad=$(lift_renovate 1.0.1 70)
# The automatic revert: the tag back, gates for foo/bar 1.0.1 (#81) and
# baz/qux 3.0.1 (#82).
lift_tag 1.0.0
# shellcheck source=scripts/lib/auto_rollback.sh
(. "$REPO_ROOT/scripts/lib/auto_rollback.sh" &&
  ar_gate_rules "$l_bad" 81 "foo/bar 1.0.1" < .github/renovate.json5 |
  ar_gate_rules "$l_bad" 82 "baz/qux 3.0.1") > "$L/cfg"
/bin/cp -f "$L/cfg" .github/renovate.json5
git add -A && git commit -qm "revert: chore(deps): update foo/bar to v1.0.1 (auto) (#71)"
lift() { env PATH="$tmp/lbin:$PATH" LLOG="$L/log" REPO=o/r MAIN_REF=main BOT_TOKEN=bot-token PR_TOKEN=owner-token "$@" "$LIFT" 2>&1; }
lcall() { { grep -l -- "$1" "$L/log"/*.args 2>/dev/null || true; } | sed 's/\.args$//'; }
lreset() { rm -f "$L/log"/*.args "$L/log"/*.token "$L/log"/*.stdin; }
lcfg() { git show "auto-rollback/lift-gates:.github/renovate.json5"; }

out=$(lift) || bad "lift, issues open: failed: $out"
expect_contains "issues open, nothing moved: nothing is done" "no review gate is done" "$out"
check "issues open: only reads" [ -z "$(grep -lvE '^issue view ' "$L/log"/*.args)" ]

lreset
echo CLOSED > "$L/log/issue.82"
out=$(lift) || bad "lift, #82 closed: failed: $out"
expect_contains "#82 closed: pull request opened" "pull request #99, auto-merge on" "$out"
check "#82 closed: its gate is gone" [ -z "$(lcfg | grep 'baz/qux')" ]
expect_contains "#82 closed: the other gate stays" "review #81'," "$(lcfg)"
expect_eq "#82 closed: the lift sits on main" "$(git rev-parse main)" "$(git rev-parse 'auto-rollback/lift-gates^')"
expect_eq "#82 closed: only the config changes" .github/renovate.json5 "$(git diff --name-only main auto-rollback/lift-gates)"
c=$(lcall 'git/commits --input')
expect_eq "lift: commit with the bot token" bot-token "$(cat "$c.token")"
expect_eq "lift: commit has no author, so GitHub signs it" false "$(jq -r 'has("author") or has("committer")' "$c.stdin")"
check "lift: commit subject passes check-title.sh" "$REPO_ROOT/scripts/ci/check-title.sh" "$(git log -1 --format=%s auto-rollback/lift-gates)"
expect_eq "lift: branch with the owner token, so ci runs" owner-token "$(cat "$(lcall 'git/refs --input').token")"
p=$(lcall 'repos/o/r/pulls --input')
expect_eq "lift: pull request with the owner token" owner-token "$(cat "$p.token")"
check "lift: title passes check-title.sh" "$REPO_ROOT/scripts/ci/check-title.sh" "$(jq -r .title "$p.stdin")"
expect_contains "lift: the body says why" '`baz/qux` `3.0.1` (#82): review #82 is closed.' "$(jq -r .body "$p.stdin")"
check "#82 closed: no issue closed by lift" [ -z "$(lcall 'issue close')" ]

lreset
out=$(lift) || bad "lift again: failed: $out"
expect_contains "same main, same lift: left alone" "already this lift" "$out"
check "same main: no new commit" [ -z "$(lcall 'git/commits --input')" ]

lreset
l_new=$(lift_renovate 1.0.2 72)
out=$(lift) || bad "lift, later version: failed: $out"
expect_contains "later version merged: #81 closed" "closed #81: foo/bar moved to 1.0.2" "$out"
c=$(lcall 'issue close 81')
expect_eq "later version: closed as not planned" "not planned" "$(sed -nE 's/.* --reason (not planned|completed) .*/\1/p' "$c.args")"
expect_contains "later version: the comment names the commit" "in ${l_new:0:12}" "$(cat "$c.args")"
expect_eq "later version: closed with the bot token" bot-token "$(cat "$c.token")"
expect_contains "later version: pull request rebuilt" "pull request #99 rebuilt" "$out"
expect_eq "later version: rebuilt on the new main" "$l_new" "$(git rev-parse 'auto-rollback/lift-gates^')"
expect_eq "every gate lifted: the config is the base's" "$(git show "$l_base:.github/renovate.json5")" "$(lcfg)"
expect_eq "later version: branch moved with the owner token" owner-token \
  "$(cat "$(lcall 'PATCH repos/o/r/git/refs').token")"
check "later version: no second pull request" [ -z "$(lcall 'repos/o/r/pulls --input')" ]

git reset -q --hard "$l_new^"
git update-ref -d refs/heads/auto-rollback/lift-gates
rm -f "$L/log/pr" "$L/log/issue.81"
lreset
lift_renovate 1.0.1 73 >/dev/null
out=$(lift DRY_RUN=1 PR_TOKEN=) || bad "lift dry run: failed: $out"
expect_contains "dry run: the gated version merged by hand closes as completed" "would close #81 (completed)" "$out"
expect_contains "dry run: the diff" "-      description: 'auto-rollback gate: foo/bar 1.0.1, review #81'," "$out"
check "dry run: only reads" [ -z "$(grep -lvE '^issue view ' "$L/log"/*.args)" ]
check "dry run: no branch" [ -z "$(git for-each-ref refs/heads/auto-rollback)" ]

git reset -q --hard "$l_base"
out=$(lift) || bad "lift, no gate: failed: $out"
expect_contains "no gate: said so" "no review gate on main" "$out"
cd "$repo"

finish
