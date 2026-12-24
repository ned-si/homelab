# Tasks: cnpg-drain-on-upgrade

One PR per task, in order, each `Spec: cnpg-drain-on-upgrade#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Tasks 2 and 3 are **live**
node work: each merges with the TalosUpgrade suspended and a Talos version
pending, and its run is resumed on a weekday between 09:00 and 16:59
Zurich with the operator reachable, after an etcd snapshot
(`task talos:etcd-snapshot`) and with the restic and CNPG backups under
24 hours ([design, The live runs](design.md#the-live-runs)). Task 1 is
live only in that Argo CD creates six objects, which nothing uses until
task 2 (the admission policy matches the hook identity only). "No new alerts"
means `ALERTS{alertstate="firing"}` holds, outside the silence, the same
alerts 15 minutes after the run as before it. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): every task touches
`platform/` or closes the spec.

- [ ] 1. The maintenance script, its access and its proof (**live**:
      objects only). Areas: `platform/`, `clusters/`, `tests/`,
      `scripts/ci/`, `.github/`. Model: claude-opus-5.5 high.
      Files: `platform/tuppr/upgrades/cnpg-maintenance.sh`
      ([design, The maintenance script](design.md#the-maintenance-script)),
      `platform/tuppr/upgrades/cnpg-maintenance.yaml` (ServiceAccount,
      ClusterRole, ClusterRoleBinding; [design, Access](design.md#access)),
      `platform/tuppr/upgrades/cnpg-maintenance-guard.yaml`
      (ValidatingAdmissionPolicy and binding; [design,
      Access](design.md#access)), both kinds added to
      `clusters/homelab/bootstrap/project-platform.yaml`,
      the resources and the `configMapGenerator` `cnpg-maintenance-script`
      with `disableNameSuffixHash: true` in
      `platform/tuppr/upgrades/kustomization.yaml`,
      `tests/bash/test_cnpg_maintenance.sh`,
      `tests/test_cnpg_maintenance.py` (no rendered Cluster sets
      `nodeMaintenanceWindow`; the ClusterRole's exact rules; the policy
      and its `Deny` binding),
      `scripts/ci/cnpg-maintenance-kind.sh` and the job `cnpg-maintenance`
      in `.github/workflows/ci.yaml`, needed by `ci`, with its path filter
      ([design, Proof](design.md#proof)), `task render`.
      The TalosUpgrade is not changed.
      Check: `ci` green with the job `cnpg-maintenance` run (not skipped)
      and passing, the denied `spec.instances` and annotation patches in
      its log; `tests/run-bash-tests.sh` and the pytest pass;
      Application `tuppr` `Synced` and `Healthy`;
      `kubectl -n system-upgrade get serviceaccount/cnpg-maintenance configmap/cnpg-maintenance-script`
      and `kubectl get clusterrole/cnpg-maintenance clusterrolebinding/cnpg-maintenance validatingadmissionpolicy/cnpg-maintenance-window-only validatingadmissionpolicybinding/cnpg-maintenance-window-only`
      list the six objects; no new alerts.
      [2.1-2.3, 3.1, 3.2, 3.4, 4.1-4.4, 6.1]
- [ ] 2. Drain with the hooks, first on `homelab-w-1` (**live**, node
      work, window). Areas: `platform/`, `tests/`, `docs/`. Model:
      claude-opus-5.5 high.
      Files: `platform/tuppr/upgrades/talos-upgrade.yaml` (`nodrain`
      removed, `waitForVolumeDetach: true`, the two hooks, the Cluster
      health check,
      `nodeSelector: {matchLabels: {kubernetes.io/hostname: homelab-w-1}}`,
      the comments; [design, The hooks](design.md#the-hooks),
      [The drain](design.md#the-drain), [The health check between
      nodes](design.md#the-health-check-between-nodes)), the TalosUpgrade
      cases in `tests/test_cnpg_maintenance.py` (the selector's shape
      included), the new `hook-failed` rule and the 5-minute cordon
      window of the `node-mid-upgrade` rule in
      `platform/kube-prometheus-stack/routes/tuppr-alerts.yaml` ([design,
      Failure handling](design.md#failure-handling)), their cases in
      `tests/prometheus/tuppr_test.yaml`, `docs/talos-cheatsheet.md`,
      `docs/talos.md`, `docs/runbooks/alerts/TalosUpgradeStuck.md` and
      `docs/runbooks/alerts/TalosUpgradeFailed.md`
      ([design, Docs](design.md#docs)), `task render`.
      Before merging: the TalosUpgrade suspended and a version pending
      (on 2026-12-23 both hold, #2851; if not, [design, The live
      runs](design.md#the-live-runs)); every Argo CD Application
      `Healthy` (on 2026-12-23 `signoz` is Degraded until #2886); a ZFS
      snapshot `pre-cnpg-drain-<yyyymmdd>` of the Immich library zvol and
      the restic snapshot under 24 hours; record the PVC names and UIDs of
      the nine instances; the window patch accepted for every Cluster in
      the server-side dry run as the hook ServiceAccount ([design, The live
      runs](design.md#the-live-runs)); `scripts/maintenance-silence.sh cluster 1h
      "<PR>"`. After merging, in the window: start the hook capture
      ([design, The live runs](design.md#the-live-runs)), then
      `kubectl annotate talosupgrade cluster tuppr.home-operations.com/suspend-`.
      Check: the run `Completed` with `homelab-w-1` alone on the target;
      `tuppr_hook_executions_total` up by one with `result="success"` for
      `cnpg-maintenance-on` and `cnpg-maintenance-off`, and the captured
      hook output (or the read-back of `off` by hand) in the PR; the tuppr
      log has `Draining node before upgrade` and `Waiting for volumes to
      detach before reboot` for `homelab-w-1`, and no `Volumes did not
      detach before timeout`; every pod evicted from `homelab-w-1` that a
      ReplicaSet, a StatefulSet or a CNPG Cluster owns has a replacement
      `Running` within 10 minutes of its eviction, except
      `theater/qbittorrent`, `Running` within 10 minutes of the node's
      return to `Ready`, Job pods not counted; the upgrade Job's args
      contain `--drain=false`; while the window was on, the nine primary
      PDBs were gone and the Applications `home`, `immich`, `keycloak`,
      `mealie`, `seerr` and `theater` stayed `Synced`; after the run, no
      Cluster has `nodeMaintenanceWindow`, the nine primary PDBs exist with
      `minAvailable: 1`, every Cluster `Ready` and `ContinuousArchiving`
      true, the PVC UIDs unchanged; `immich-server` `Running` and the
      Immich public probe (`probe_success{job="blackbox-public"}` for
      `media.lilalala.com`) green; `homelab-w-1` Ready and schedulable; no
      new alerts; the silence expired; the capture loop's PID killed.
      [1.1-1.4, 2.1, 2.2, 2.4, 3.3, 4.1-4.3, 5, 6.2, 7]
- [ ] 3. The control planes (**live**, node work, window). Areas:
      `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `platform/tuppr/upgrades/talos-upgrade.yaml` (the
      `nodeSelector` removed), its case in `tests/test_cnpg_maintenance.py`,
      the spread sentence in `docs/architecture.md` ([design,
      Docs](design.md#docs)), `task render`.
      Before merging: the TalosUpgrade suspended and a version pending
      for the control planes; every Argo CD Application `Healthy` (on
      2026-12-23 `signoz` is Degraded until #2886); the PVC UIDs recorded;
      the window patch accepted for every Cluster in the server-side dry
      run as the hook ServiceAccount;
      `scripts/maintenance-silence.sh cluster 2h "<PR>"`. After merging,
      in the window: start the hook capture, then resume the TalosUpgrade.
      Check: the run `Completed`, every node on the target; for each
      control plane, its CNPG instances evicted, started on another
      control plane on the same PVC and `Ready` before the next node
      started (the `HealthChecksPassed` events), each database's downtime
      (eviction to `Ready`) in the PR; for each node, no `Volumes did not
      detach before timeout` in the tuppr log, and every evicted pod that a
      ReplicaSet, a StatefulSet or a CNPG Cluster owns has a replacement
      `Running` within 10 minutes of its eviction, Job pods not counted;
      `tuppr_hook_executions_total` up by one
      with `result="success"` for both hooks; after the run, the checks of
      task 2 for all nine Clusters, and
      `kubectl get pods -A -l homelab.lilalala.com/spread=stateful -o wide`
      recorded in the PR; etcd 3/3; no new alerts; the silence expired;
      the capture loop's PID killed. [1.1-1.3, 2.4, 3.3, 4.1, 4.2, 5, 6.2]
- [ ] 4. Close the spec. Areas: `.kiro/specs/`, `docs/`. Model:
      claude-opus-5.5 medium.
      Files: the drain requirements in the `platform-talos` area spec,
      each criterion naming its check; the decisions with their rejected
      options (the maintenance window, tuppr's drain, no
      `ignoreDifferences`, the admission policy, the `hook-failed` alert,
      the proof) in the "Why it is like this"
      section of `docs/talos.md`; every `.kiro/specs/cnpg-drain-on-upgrade`
      link repointed; the directory deleted; the closed line in the
      index, per [README](../README.md#closing-a-change-spec);
      `Closes #741`. Never `status: done`.
      Check: repo-policy `spec-lifecycle` green in `ci`; the folded
      criteria hold against the tree and the last run. [all]

The last task closes the spec and #741.

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 3: two nits; its
one medium, the index conflict with `main`, went with the rebase).

- The post-hook is denied too after a defaulting-webhook denial (tasks 1
  and 2; design Failure handling, Requirement 7.4, the
  `TalosUpgradeFailed` runbook). The post-hook runs as the same
  ServiceAccount, CNPG's mutating webhook adds the same defaults to its
  `nodeMaintenanceWindow: null` patch, so `off` is denied and exits 1,
  and `TalosUpgradeStuck` (`hook-failed`) pages too, for 10 hours. The
  row reads: "Run `Failed` before any node; the post-hook is denied the
  same way and exits 1, so `TalosUpgradeStuck` (`hook-failed`) pages
  too; Clusters patched before the denied one keep the window until
  `off`". After the admin no-op updates, the steps add: "run `sh
  platform/tuppr/upgrades/cnpg-maintenance.sh off` from the Mac for the
  read-back, silence `hook-failed`, then
  `tuppr.home-operations.com/reset`".
- A failed patch (task 1; design `on` and `off`, Requirement 2.3).
  Under `set -eu` a plain `kubectl patch` stops at the first failure and
  leaves later Clusters unpatched. Both modes: "A failed patch prints
  `patch failed <ns>/<name>` and the script goes on with the next
  Cluster (`kubectl patch ... || failed=...`); `on` exits 1 after the
  loop when any patch failed, without the PDB wait; `off` runs its wait
  for the Clusters it patched and exits 1 naming every failed patch."
  Bash case: three Clusters, the stub fails the second patch, the third
  is still patched, exit 1 naming the second.
