---
kind: change
status: active
created: 2026-12-23
issue: 741
---
# Requirements: cnpg-drain-on-upgrade

## Introduction

tuppr upgrades Talos without draining the node:
`platform/tuppr/upgrades/talos-upgrade.yaml` sets `policy.nodrain: true`,
because each of the nine CloudNativePG clusters has one instance and a
primary PodDisruptionBudget that allows no eviction, so a drain could never
finish. Talos stops every pod during its shutdown instead, and the kubelet's
graceful shutdown (`talos/patches/kubelet-graceful-shutdown.yaml`, 240 s,
30 s for critical pods) gives Postgres time for a clean stop. Every pod then
waits for the node to come back, iSCSI volumes are released by the reboot
rather than detached first, and a Postgres that needs longer than the grace
period is killed.

Issue #741 asks for a drain path: the upgrade automation sets CNPG's
`nodeMaintenanceWindow` with `reusePVC` around the upgrade, so upgrades can
drain instead of skipping it. It came from platform-talos task 19, moved to
the backlog on 2026-10-26. The issue fixes the mechanism
(`nodeMaintenanceWindow` with `reusePVC`, set by the upgrade automation); the
operator has not been asked anything else, and this spec has no open
question.

State on 2026-12-23 (read live and in the tree):

- PodDisruptionBudgets with 0 allowed disruptions: the primary PDB of each
  CNPG cluster (`minAvailable: 1`): `home/home-assistant-postgresql`,
  `immich/immich-db`, `keycloak/keycloak-db`, `mealie/mealie-postgresql`,
  `seerr/seerr-postgresql`, `theater/lidarr-postgresql`,
  `theater/prowlarr-postgresql`, `theater/radarr-postgresql`,
  `theater/sonarr-postgresql`; and `signoz/chi-signoz-clickhouse-cluster`
  (`maxUnavailable: 1`), at 0 only because its one pod is in
  CrashLoopBackOff (`currentHealthy: 0`, `desiredHealthy: 0`). SigNoz is
  being removed (#2886).
- The CNPG instances run on the control planes (cp-1: mealie, sonarr;
  cp-2: immich, keycloak, seerr, lidarr; cp-3: home-assistant, prowlarr,
  radarr); `homelab-w-1` holds none.
- CNPG operator 1.31.0 (chart `cloudnative-pg` 0.30.0); every cluster
  `Cluster in healthy state` with `Ready` and `ContinuousArchiving` true;
  no Cluster has `spec.nodeMaintenanceWindow`, live or in git.
- tuppr 0.5.16. TalosUpgrade `cluster` targets v1.14.9, the nodes run
  v1.14.8, and the run is suspended by annotation since 2026-12-09 (#2851).

Non-goals: high availability for the databases (a second instance each),
draining in the manual `task talos:upgrade` path, and anything about
Kubernetes upgrades, which do not reboot nodes. The full list is under
[Out of scope](#out-of-scope).

## Glossary

- **Run**: one rollout of a TalosUpgrade to the nodes it selects, from its
  first health check to `Completed` or `Failed`.
- **Drain**: tuppr cordons the node, evicts its pods (DaemonSet and static
  pods excepted) through the eviction API, so PodDisruptionBudgets apply,
  and waits for them to terminate.
- **Volume detach wait**: after the drain, tuppr waits up to 2 minutes for
  the node's CSI volumes to detach (VolumeAttachments gone), then reboots
  in any case.
- **Maintenance window**: a CNPG Cluster's `spec.nodeMaintenanceWindow`
  with `inProgress: true` and `reusePVC: true`. CNPG then deletes the
  primary PDB of a one-instance cluster and recreates an evicted instance
  on its existing PVC.
- **Primary PDB**: the PodDisruptionBudget `<cluster>-primary` that CNPG
  creates for each Cluster.
- **Pre-hook, post-hook**: Jobs tuppr runs in `system-upgrade` before the
  first node of a run and after the run reaches `Completed` or `Failed`.
  tuppr counts each result in `tuppr_hook_executions_total` and then
  deletes the Job and its pod at once.
- **Maintenance script**: `platform/tuppr/upgrades/cnpg-maintenance.sh
  <on|off>`, the program both hooks run.

## Requirement 1: Talos upgrades drain the node

**User story:** As the operator, I want each node drained before its Talos
reboot, so that pods stop on a running node and their volumes detach
before the reboot instead of during it.

#### Acceptance criteria

1. WHEN tuppr upgrades a node THEN tuppr SHALL cordon it, evict its pods
   through the eviction API and wait for them to terminate before the
   upgrade Job starts. (live: the tuppr log of the run has `Draining node
   before upgrade` for each node; manifest test: `policy.waitForVolumeDetach:
   true` and no `policy.nodrain` in the rendered TalosUpgrade)
2. WHEN the drain has finished THEN tuppr SHALL wait for the node's CSI
   volumes to detach, up to 2 minutes, before the reboot. (live: the tuppr
   log has `Waiting for volumes to detach before reboot` and no `Volumes did
   not detach before timeout` for the node; every pod evicted from the node
   that a ReplicaSet, a StatefulSet or a CNPG Cluster owns has a
   replacement `Running` within 10 minutes of its eviction, except
   `theater/qbittorrent` (pinned to `homelab-w-1`), which is `Running`
   within 10 minutes of the node's return to `Ready`; Job pods are not
   counted; for those replacements, no `Multi-Attach` event is older than
   10 minutes)
3. WHILE tuppr drains the node itself THE upgrade Job SHALL pass
   `--drain=false` to `talosctl upgrade`, so the node is not drained twice.
   (live: the upgrade Job's container args)
4. IF the drain does not finish within tuppr's 10-minute drain timeout THEN
   tuppr SHALL uncordon the node, re-run the health checks and drain again
   a minute later, and `TalosUpgradeStuck` (`reason: node-mid-upgrade`)
   SHALL page once the node has been cordoned within every 5 minutes for
   30 minutes without running the target version. (promtool:
   `tests/prometheus/tuppr_test.yaml`, a node without the target version
   cordoned 10 minutes and uncordoned 1 minute in a loop fires within
   35 minutes; four nodes cordoned 8 minutes each, 12 minutes apart, each
   on the target version after its reboot, fire nothing)

## Requirement 2: Single-instance databases do not block the drain

**User story:** As the operator, I want the one-instance databases to let
the drain through for the length of a run, so that an upgrade never waits
on a PDB that can never allow an eviction.

#### Acceptance criteria

1. WHEN a run passes its initial health checks THEN the pre-hook SHALL set
   `spec.nodeMaintenanceWindow` to `{inProgress: true, reusePVC: true}` on
   every CNPG Cluster in the cluster, before any node is cordoned.
   (bash test `tests/bash/test_cnpg_maintenance.sh`; kind test
   `scripts/ci/cnpg-maintenance-kind.sh`; live:
   `tuppr_hook_executions_total{hook_name="cnpg-maintenance-on", result="success"}`
   up by one and the captured hook output)
2. WHEN the pre-hook has set the window THEN it SHALL wait until the primary
   PDB of every one-instance Cluster is gone, up to 2 minutes, and exit 0.
   (kind test: the PDB is gone and `kubectl drain` evicts the instance)
3. IF a primary PDB of a one-instance Cluster still exists after 2 minutes,
   or the Clusters cannot be listed or patched, THEN the pre-hook SHALL exit
   1 naming each failing Cluster, and tuppr SHALL mark the run `Failed`
   without touching a node, which pages `TalosUpgradeFailed`. (bash test)
4. WHILE the window is on THE Argo CD Applications that own the Clusters
   (`home`, `immich`, `keycloak`, `mealie`, `seerr`, `theater`) SHALL stay
   `Synced`, and self-heal SHALL leave the field in place. (live read during
   the first run; manifest test: no rendered Cluster under `deploy/` sets
   `nodeMaintenanceWindow`)

## Requirement 3: No database data is lost or moved

**User story:** As the operator, I want a drain to stop and start a
database on its own volume, so that no upgrade can delete or re-create a
database.

#### Acceptance criteria

1. THE maintenance script SHALL always set `reusePVC: true`, and SHALL
   never delete a pod, a PVC or a Cluster. (bash test: only `get` and
   `patch` calls reach `kubectl`)
2. THE hook ServiceAccount `system-upgrade/cnpg-maintenance` SHALL be
   allowed `get`, `list` and `patch` on `clusters.postgresql.cnpg.io` and
   `get` and `list` on `poddisruptionbudgets.policy`, and nothing else.
   (pytest `tests/test_cnpg_maintenance.py` over the rendered ClusterRole;
   kind test: `kubectl auth can-i delete clusters.postgresql.cnpg.io`
   as the ServiceAccount is `no`)
3. WHEN a run has finished THEN every database SHALL run on the PVC it ran
   on before the run. (live: the PVC names and UIDs of the nine instances
   before and after the run are equal)
4. THE API server SHALL deny any update of a CNPG Cluster by the hook
   ServiceAccount that changes its labels, its annotations or a `spec`
   field other than `nodeMaintenanceWindow`. (kind test: as the
   ServiceAccount, patching `spec.instances` or adding the annotation
   `cnpg.io/hibernation` is denied with the policy's message, and the
   window patch is allowed; pytest: the ValidatingAdmissionPolicy and its
   binding with `validationActions: [Deny]` in the render)

## Requirement 4: Every run ends with the databases back to normal

**User story:** As the operator, I want each run to end with the
maintenance window off and every database healthy and archiving, or a page
that says which one is not.

#### Acceptance criteria

1. WHEN a run reaches `Completed` or `Failed` THEN the post-hook SHALL
   remove `spec.nodeMaintenanceWindow` from every CNPG Cluster. (bash test;
   kind test; live: no Cluster has the field after the run)
2. WHEN the post-hook has removed the window THEN it SHALL wait, up to
   15 minutes, until every Cluster has `Ready` and `ContinuousArchiving`
   true and its primary PDB exists, and exit 0. (kind test, with the
   archiving check off; live:
   `tuppr_hook_executions_total{hook_name="cnpg-maintenance-off", result="success"}`
   up by one, nine primary PDBs with `minAvailable: 1`)
3. IF a Cluster is not back within 15 minutes THEN the post-hook SHALL exit
   1 naming it, and `TalosUpgradeStuck` (`reason: hook-failed`) SHALL page
   from `tuppr_hook_executions_total{result="failure"}`, which tuppr counts
   before it deletes the Job, and SHALL keep firing for 10 hours, longer
   than the 9-hour quiet period; the run's outcome stays what it was.
   (bash test; promtool: a failure series that appears at 1 and a failure
   counter that goes from 1 to 2 each fire `TalosUpgradeStuck` with
   `reason: hook-failed`, still firing 9 hours after the failure and
   resolved 11 hours after it)
4. WHEN a pre-hook fails or a node fails THEN the post-hook SHALL still
   run. (tuppr behaviour, upstream docs; bash test: `off` is idempotent and
   succeeds on Clusters that never had the window)

## Requirement 5: The next node waits for the databases

**User story:** As the operator, I want a database that moved during one
node's drain to be back before the next node is drained, so that a run
never takes the same database down twice in a row before it recovered.

#### Acceptance criteria

1. WHEN tuppr is about to start a node THEN it SHALL require every CNPG
   Cluster's `Ready` condition to be true, next to the existing Node and
   Application checks. (pytest: the health check in the rendered
   TalosUpgrade; live: the run's `HealthChecksPassed` events)
2. WHILE a Cluster is not `Ready` THE run SHALL wait in `HealthChecking`
   and page nobody, as for the existing checks. (tuppr behaviour; live:
   `kubectl describe talosupgrade cluster` during the first run)

## Requirement 6: Proven before it is relied on

**User story:** As the operator, I want the hook proven against the real
CNPG operator in CI and on one node before it runs on the control planes.

#### Acceptance criteria

1. WHEN a pull request changes `platform/tuppr/upgrades/`,
   `scripts/ci/cnpg-maintenance-kind.sh` or the CNPG chart version in
   `clusters/homelab/platform/cnpg.yaml` THEN the CI job
   `cnpg-maintenance` SHALL install that chart in kind, create a
   one-instance Cluster, run the maintenance script as the hook
   ServiceAccount, drain the node and run `off`, and fail when any step
   does not behave as in Requirements 2 to 4. (the job in `ci`, a required
   part of the `ci` check)
2. THE first run with the drain SHALL select `homelab-w-1` only, and the
   control planes SHALL follow in a second run, each started on a weekday
   between 09:00 and 16:59 Zurich with the operator reachable. (tasks 2
   and 3; the run history in `kubectl get talosupgrade cluster -o yaml`)

## Requirement 7: The docs say how upgrades drain

**User story:** As the operator, I want the upgrade docs and runbooks to
describe the drain and the hooks, so that a stuck hook or a run stopped
halfway is fixed from the docs alone.

#### Acceptance criteria

1. `docs/talos-cheatsheet.md` and `docs/talos.md` SHALL describe the drain,
   the two hooks and the CNPG health check, and SHALL no longer say that
   tuppr does not drain. (review; `grep -n 'No drain' docs/talos-cheatsheet.md`
   prints nothing)
2. `docs/runbooks/alerts/TalosUpgradeStuck.md` SHALL describe the
   `hook-failed` reason and say how to find the failing Cluster without
   the hook's log, which tuppr deletes with the Job: the tuppr log line
   `Hook job failed` names the hook, and `sh
   platform/tuppr/upgrades/cnpg-maintenance.sh off` run from the Mac
   (idempotent) switches the window off and prints each Cluster that is
   not back and the condition it lacks. (review; repo-policy
   `alert-runbooks`)
3. The suspend steps in `docs/talos-cheatsheet.md` SHALL say that a run
   suspended after its pre-hook leaves the window on until the run resumes,
   and give the command that switches it off by hand. (review)
4. `docs/runbooks/alerts/TalosUpgradeFailed.md` SHALL say that a pre-hook
   denied by the admission policy after a CNPG upgrade comes from the new
   defaults of CNPG's webhook, and give the recovery: an admin no-op patch
   of the Cluster, then `tuppr.home-operations.com/reset`. (review)

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Mechanism | CNPG `nodeMaintenanceWindow` with `reusePVC: true` for the length of a run (issue #741) | CNPG's documented procedure for draining a one-instance cluster: it removes the primary PDB and recreates the instance on its existing PVC ([design, The maintenance window](design.md#the-maintenance-window)) |
| Who drains | tuppr (`policy.waitForVolumeDetach: true`), not `talosctl` | Only tuppr's drain waits for the volumes to detach; with it set, tuppr passes `--drain=false` to `talosctl` and ignores `policy.drainTimeout` |
| Drain timeout | tuppr's fixed 10 minutes per node | `policy.drainTimeout` applies to `talosctl`'s drain only; 10 minutes cover CNPG's smart shutdown (180 s) and the slowest app stop |
| Hook scope | Every CNPG Cluster in the cluster, for the whole run | tuppr has no per-node hook; listing every Cluster keeps a new database covered without a change here |
| End of the window | The post-hook removes the field | The live Cluster matches git again; `inProgress: false` would leave a field git does not show |
| Recovery check | Post-hook: `Ready`, `ContinuousArchiving` and the primary PDB, up to 15 minutes; a failure pages through a new `TalosUpgradeStuck` rule (`hook-failed`) on `tuppr_hook_executions_total{result="failure"}`, firing for 10 hours | A database left down or not archiving needs a person; tuppr deletes a finished hook Job at once, so kube-state-metrics rarely sees it fail and the `job-failed` rule cannot be relied on for hooks; 10 hours keep a night failure firing past the 08:00 end of quiet hours |
| Drain retries | The existing `node-mid-upgrade` rule reads the cordon over 5 minutes (`max_over_time(kube_node_spec_unschedulable[5m])`) | A drain loop uncordons for a minute between retries, which would restart its `for: 30m`; a rule on the `Draining` phase would also hold through a healthy run of several nodes |
| Hook identity | RBAC plus a ValidatingAdmissionPolicy that lets the ServiceAccount change `spec.nodeMaintenanceWindow` only | `patch` cannot be narrowed to one field by RBAC, and the token sits in a pod of a third-party image; the policy runs in the API server, with no webhook to fail open ([design, Access](design.md#access)) |
| Between nodes | A tuppr health check on every Cluster's `Ready` | The next node waits for the database that just moved |
| Argo CD | No `ignoreDifferences` | No Cluster manifest sets the field, so Argo CD's diff ignores it; a pytest keeps it out of git ([design, Argo CD](design.md#argo-cd)) |
| ClickHouse PDB | Unchanged | SigNoz is removed by #2886; while it is there, `maxUnavailable: 1` allows the eviction of a healthy pod, and the default `IfHealthyBudget` policy allows the eviction of its unhealthy one |
| Proof | A kind job against the real CNPG chart, then a first run on `homelab-w-1` only, then the control planes | The Talos rehearsal runs `talosctl upgrade` directly, with no tuppr, no CSI and no CNPG ([design, Proof](design.md#proof)) |
| Silences | `scripts/maintenance-silence.sh cluster` for both live runs (1 h, then 2 h) | Each drain moves the pods of many namespaces (the `homelab-w-1` run moves Immich, the *arr apps and evcc); tuppr's `silences` needs the chart's Alertmanager connection, which is not configured |
| Immich library before the `homelab-w-1` run | A ZFS snapshot `pre-cnpg-drain-<yyyymmdd>` of the library zvol (PVC `immich/immich-data`), plus the restic snapshot under 24 h | The drain detaches the photo library volume and attaches it on another node: a move of Immich data, which run conventions protect with a fresh snapshot ([docs/backups.md](../../../docs/backups.md#pre-change-snapshots)) |
| Window for the live runs | Weekdays 09:00-16:59 Zurich, operator reachable, etcd snapshot first, backups under 24 h, every Argo CD Application `Healthy`, the hook's window patch accepted for every Cluster in a server-side dry run | Node work (run conventions); the TalosUpgrade's Application check holds a run in `HealthChecking` otherwise; the dry run catches a denial by the admission policy after a CNPG upgrade ([design, Access](design.md#access)) |

## Out of scope

- A second instance per database: the drain path keeps one instance and
  accepts one stop and start per database per node it runs on.
- The manual path `task talos:upgrade`: it keeps `talosctl upgrade
  --drain=false` and the kubelet's graceful shutdown.
- Kubernetes upgrades (`KubernetesUpgrade`): they do not reboot nodes.
- tuppr maintenance windows: Renovate automerges, Talos bumps included,
  stay unrestricted (operator, 2026-11-02).
- tuppr's Alertmanager silences (`silences.*` chart values).
- Resuming tuppr and closing the node config drift: #2851.
- SigNoz and its ClickHouse PDB: removed by #2886.
- Limiting tuppr's health-check read access: the chart's default
  `rbac.healthCheckRules` lets the controller read every resource,
  Secrets included (#2970).
