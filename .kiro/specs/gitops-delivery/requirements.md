---
kind: area
status: living
created: 2026-10-16
---
# Requirements: gitops-delivery (as-is)

## Introduction

`main` is production. Argo CD applies every merge, Renovate keeps every
dependency current, CI is the only gate and a deploy that degrades an app is
reverted automatically. This spec records how a change travels from a branch
to the cluster today. Map: [structure.md](../../steering/structure.md),
[tech.md](../../steering/tech.md); detail:
[docs/architecture.md](../../../docs/architecture.md),
[docs/testing.md](../../../docs/testing.md).

Non-goals:
- Node configuration (`platform-talos`) and backups (`backups-dr`).
- Approval steps of any kind ([no human gates](../../../docs/decisions.md#no-human-gates)).

## Requirements

### Requirement 1: Git is the desired state

**User story:** As the operator, I want what is merged to be what runs, so
that a revert is always the rollback.

#### Acceptance criteria

1. THE root Application SHALL track `main` and fan out to three layers
   (infrastructure, platform, apps), one Application per app, every one
   automated with self-heal. (repo-policy `root-profiles`;
   `bootstrap/root-app.yaml` must equal `clusters/homelab/root.yaml`)
2. THE Applications SHALL read rendered manifests from `deploy/`, one file per
   object; WHEN `deploy/` differs from its sources, THE `render` job SHALL fail.
   (`task render:check`)
3. WHEN Renovate opens a pull request, THE `renovate-render` workflow SHALL
   re-render `deploy/` and commit it to the branch as a verified commit.
   (`scripts/ci/commit-render.sh`, `tests/bash/test_commit_render.sh`)
4. THE system SHALL NOT prune where a deletion is an outage: no Application
   carries the cascading finalizer, and every PVC carries
   `Delete=false,Prune=false`. (repo-policy `no-resources-finalizer`,
   `pvc-sync-options`)

### Requirement 2: CI is the only gate

**User story:** As the operator, I want one required check that means "safe
to deploy", so that merging needs no person.

#### Acceptance criteria

1. THE branch `main` SHALL require the status check `ci`, signed commits
   and linear history, for admins too, with no force push, no deletion and
   0 required approvals; up-to-date branches (`strict`) are not required
   for now ([decisions.md](../../../docs/decisions.md#merging-without-an-up-to-date-branch)).
   (`gh api repos/ned-si/homelab/branches/main/protection`)
2. THE `ci` check SHALL aggregate the jobs `lint`, `render`, `tests`,
   `promtool`, `alertmanager`, `security`, `talos`, `talos-upgrade`,
   `pr-metadata` and `preprod`.
   (`.github/workflows/ci.yaml`)
3. WHEN a pull request is merged by hand, THE merge SHALL go through
   `scripts/pr-merge.sh`, which turns on GitHub auto-merge (squash) on a
   green `ci`, requested inside the merge lock.
   (`tests/bash/test_pr_merge.sh`)
4. THE `render` job SHALL validate `deploy/` with kubeconform at the cluster's
   Kubernetes minor and with the Kyverno policies; the `preprod` job SHALL
   dry-run all of `deploy/` server-side on a kind cluster and boot the
   stateless workloads. (repo-policy `k8s-version-match`,
   `scripts/ci/kyverno.sh`, `scripts/ci/kind-preprod.sh`)
5. THE Kyverno policies in `BLOCKING` (among them `disallow-latest-tag`,
   `disallow-privileged-containers` and `require-probes`) SHALL block CI;
   `require-requests-limits` SHALL report only (#1406). (`scripts/ci/kyverno.sh`,
   `policies/kyverno/tests/`; security Requirements 1.3 and 8.3)
6. WHEN the pull request needs no rebase and its `ci` is pending,
   `scripts/pr-merge.sh` SHALL wait for `ci` before it takes the merge
   lock, so that a failing `ci` refuses without queueing; WHILE it rebases,
   enables auto-merge or polls for the merge, IT SHALL hold the merge lock
   and its FIFO ticket queue in the git common dir (`pr-merge.lock`,
   `pr-merge.queue/`), shared by every run on the Mac, except that WHILE
   `main` is not strict IT SHALL wait for a running `ci` outside the lock;
   a pull request behind `main` needs a rebase WHILE `main` is strict (or
   its protection is unreadable, or `PR_MERGE_REBASE=always`), else only
   WHEN GitHub reports a conflict or the merge state `behind`, or its head
   has no `ci` run; WHEN it needs one, IT SHALL rebase it locally only when the
   branch belongs to `ned-si/homelab` and its author is the `gh` user
   (any other branch is refused as not ours to rebase), sign it with the
   operator's key, push it with `--force-with-lease`, never call the
   update-branch API, and give up after 3 retries when `main` keeps
   moving. (`scripts/pr-merge.sh`, `scripts/lib/merge_lock.sh`,
   `tests/bash/test_pr_merge_lock.sh`, `tests/bash/test_pr_merge.sh`)
7. THE wrapper SHALL request the merge with `gh pr merge --auto --squash
   --match-head-commit <sha>`, read GitHub state only through `gh api` with
   every value validated, leave auto-merge on after a refusal on a red
   `ci` (a rerun counts as pending), and exit 1 when someone else turns
   auto-merge off or moves the head. (`scripts/pr-merge.sh`,
   `tests/bash/test_pr_merge.sh`)
8. WHEN the repository variable `MERGE_FREEZE` is set or unreadable, THE
   wrapper SHALL refuse and turn off its own auto-merge, unless the value
   ends with `(allow #<n>)` for this pull request; WHILE an `auto-rollback`
   pull request under 70 minutes old is open and its `ci` has not failed, IT
   SHALL neither rebase nor enable auto-merge. (`tests/bash/test_pr_merge.sh`)
9. THE repository SHALL allow only squash merges, with auto-merge on,
   update-branch off, branches deleted on merge, squash title
   `COMMIT_OR_PR_TITLE`, squash message `COMMIT_MESSAGES`, and no
   rulesets. (`gh api repos/ned-si/homelab`, `gh api
   repos/ned-si/homelab/rulesets`; restore:
   [decisions.md](../../../docs/decisions.md#squash-merge))

### Requirement 3: Dependencies stay current on their own

**User story:** As the operator, I want every update merged as soon as CI is
green, so that nothing waits in a queue.

#### Acceptance criteria

1. THE Renovate config SHALL automerge every update type on green CI, except
   the technical caps it names with a reason (the Immich database image, CNPG
   Postgres majors, Paperless 3 only from 2.20).
   (`.github/renovate.json5`, `task lint:renovate`)
2. EVERY container image SHALL be pinned by digest. (repo-policy `image-digest`)
3. WHEN an update changes an image tag's variant (alpine, slim, distroless,
   a distro codename), THE update SHALL be refused, except in a revert.
   (Renovate "Keep -<variant>" rules; repo-policy `image-variant`)
4. THE images SHALL avoid bulky bases where a light variant exists.
   (repo-policy `image-bulky-base`)
5. Digest-only refreshes SHALL arrive as one grouped pull request.
   (Renovate rule "Group image digest refreshes into one pull request")
6. THE `immich-db` Cluster SHALL run the pinned VectorChord image, by tag and
   digest, which Renovate never updates; it changes only by hand, through
   [docs/runbooks/immich-upgrade.md](../../../docs/runbooks/immich-upgrade.md).
   The Immich chart and server image SHALL update together through
   Renovate. (repo-policy `immich-db-image`; Renovate rules "Never update
   the Immich database image" and "Immich chart and server image move
   together")
7. THE Renovate train SHALL rebase one Renovate pull request at a time,
   only one whose merge state is `behind` or `dirty` (or still unknown after
   five reads), and SHALL rebase nothing WHILE another pull request is in flight (not
   Renovate's, not a draft, auto-merge on, up to date, a check run of the
   `ci` workflow not completed), WHILE an `auto-rollback` pull request is
   open, or WHILE `RENOVATE_TRAIN_PAUSED` is set by hand.
   (`scripts/ci/renovate-next.sh`, `tests/bash/test_renovate_next.sh`)
8. THE train SHALL run after every push to `main`, after every finished
   run of `ci` and of renovate-render (pull request runs included), and
   every 30 minutes; IT SHALL skip a head whose `ci` runs all completed
   without the `ci` check while no renovate-render run of its branch is
   queued or running. (`.github/workflows/renovate-next.yaml`,
   `tests/test_renovate_config.py`, `tests/bash/test_renovate_next.sh`)

### Requirement 4: A bad deploy undoes itself

**User story:** As the operator, I want a merge that breaks an app reverted
without me, but never during an outage it did not cause.

#### Acceptance criteria

1. WHEN a user-facing app syncs, ITS PostSync hook `postsync-smoke` SHALL
   probe the app's health URLs; a failure fails the sync.
   (`components/postsync-smoke`, `tests/bash/test_postsync_smoke.sh`)
2. WHEN Argo CD reports a failed sync or a Degraded app, THE workflow
   `auto-rollback` SHALL open `revert: <title> (auto)` with auto-merge, only
   if the commit is the newest on `main`, under an hour old, touched that
   app or the `enforce-default-deny` switch of its namespace, is not `cilium` (except a chart patch update, Requirement 5.6),
   `democratic-csi` or `tuppr`, and is not a second automatic revert
   (except once, criterion 6). (`scripts/ci/auto-rollback-decide.sh`, `tests/bash/test_auto_rollback.sh`)
3. IF 3 or more apps failed within 10 minutes, a node is NotReady or has
   DiskPressure, or the NAS is unreachable, THEN THE workflow SHALL hold the
   revert back.
   (`scripts/ci/auto-rollback-guard.sh`)
4. IF an app stays Degraded for 30 minutes or OutOfSync 30 minutes after a
   failed sync, THEN THE system SHALL page with `ArgoCDAppStillDegraded` or
   `ArgoCDSyncStuck`. (`tests/prometheus/argocd_test.yaml`)
5. WHILE an automatic revert pull request is open and `main` moves, THE
   workflow SHALL rebuild the revert on the new `main` as a commit GitHub
   signs, for up to an hour; IF the revert no longer applies, THEN the run
   SHALL fail. (`scripts/ci/auto-rollback-keep.sh`,
   `tests/bash/test_auto_rollback.sh`)
6. WHEN the workflow reverts a Renovate update, THE revert SHALL add a gate
   to `.github/renovate.json5` that turns automerge off for that one version
   and keeps its pull request, AND THE workflow SHALL open a review issue
   with the reverted commit, the failing app and the evidence links; AND
   WHEN the commit right after an automatic revert is the same change again,
   THE workflow SHALL revert it again, the first time only. (#2708, #2788;
   `scripts/lib/auto_rollback.sh`, `scripts/ci/auto-rollback-act.sh`,
   `tests/bash/test_auto_rollback.sh`, `tests/test_renovate_config.py`)
7. WHEN a gate's review issue is closed, or a later Renovate commit moved
   its package, THE workflow `auto-rollback-lift` SHALL remove the gate
   through an auto-merged pull request, and close the issue in the second
   case. (#2788; `scripts/ci/auto-rollback-lift.sh`,
   `tests/bash/test_auto_rollback.sh`)

### Requirement 5: Cilium changes are rehearsed, timed and undo themselves

**User story:** As the operator, I want a Cilium update that breaks the
shared Gateway to fail before it merges, or to page and undo itself after,
so that one bad release cannot take every hostname down unnoticed.

A Cilium change is a pull request that changes the `cilium` chart version,
`infrastructure/cilium/`, `infrastructure/gateway-api/` or `talos/patches/`.

#### Acceptance criteria

1. THE Cilium values SHALL set `envoy.xdsMode` explicitly, and Argo CD SHALL
   be the only field manager of the Cilium objects, with no Helm release
   Secret left from the bootstrap. (repo-policy `cilium-explicit-xds`;
   read-only: `kubectl -n kube-system get cm cilium-config
   --show-managed-fields` lists only `argocd-controller`, `kubectl -n
   kube-system get secret -l owner=helm,name=cilium` lists nothing)
2. WHEN a pull request is a Cilium change, THE `talos-upgrade` job SHALL
   rehearse it, and the rehearsal SHALL program a Gateway and an HTTPRoute
   with the repo's Cilium values and fail unless a request through the
   Gateway's Service answers. (`scripts/ci/talos-upgrade-rehearsal.sh`
   `plan` and `smoke`, `ci/talos-rehearsal/gateway.yaml`)
3. WHEN the `cilium` Application syncs, ITS PostSync hook SHALL request
   `https://auth.lilalala.com/` and `https://media.lilalala.com/api/server/ping`
   through the shared Gateway; a failure fails the sync.
   (`infrastructure/cilium-smoke`, `components/postsync-smoke`,
   `tests/bash/test_postsync_smoke.sh`)
4. THE Renovate group "cluster networking" (the Cilium chart and the
   Gateway API CRDs) SHALL wait 3 days after a release and automerge only
   Monday to Friday, 09:00 to 16:59 Europe/Zurich, labelled
   `automerge-weekdays`. (`.github/renovate.json5`, `task lint:renovate`)
5. WHEN half or more of the `blackbox-public` targets fail their probe for
   5 minutes, THE alert `GatewayDown` SHALL fire to `ntfy-urgent`, through
   quiet hours, and SHALL inhibit the per-app SLO burn alerts.
   (`platform/kube-prometheus-stack/routes/outage-alerts.yaml`,
   `tests/prometheus/outage_test.yaml`, `tests/alertmanager/routes.txt`,
   `tests/alertmanager/gateway-down.json`)
6. WHEN the `cilium` sync fails AND the commit only moves the `cilium`
   chart within one minor, THE workflow `auto-rollback` SHALL revert it;
   every other Cilium change stays on the no-revert list.
   (`cilium_patch_bump` in `scripts/ci/auto-rollback-decide.sh`,
   `tests/bash/test_auto_rollback.sh`)
7. THE runbook `docs/runbooks/alerts/GatewayDown.md` SHALL list the checks
   from the Gateway object down to Envoy and the Cilium agent, each with
   its command and expected output. (repo-policy `alert-runbooks`)
