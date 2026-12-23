# Design: cnpg-drain-on-upgrade

## Overview

The TalosUpgrade `cluster` switches from `policy.nodrain: true` to
`policy.waitForVolumeDetach: true`, so tuppr drains each node itself and
waits for its CSI volumes to detach before the reboot. Two tuppr hooks wrap
every run: the pre-hook puts every CNPG Cluster in a maintenance window
(`nodeMaintenanceWindow: {inProgress: true, reusePVC: true}`), which makes
CNPG delete the primary PDB of each one-instance cluster, so the drain can
evict the instance; the post-hook removes the window and waits until every
database is `Ready`, archiving and protected by its PDB again. A third
health check makes tuppr wait for every Cluster to be `Ready` before each
node. The proof is a CI job that runs the hook script against the real CNPG
chart in kind, then a first live run on `homelab-w-1` alone, then the
control planes.

Technology, locked by this design: tuppr's `TalosUpgrade` hooks, policy and
health checks (tuppr 0.5.16, CRD `talosupgrades.tuppr.home-operations.com`
v1alpha1); CNPG's `spec.nodeMaintenanceWindow` (operator 1.31.0, chart
0.30.0); a POSIX `sh` script that calls only `kubectl`, on
`alpine/kubectl:1.38.0` pinned by digest; Kustomize rendering into
`deploy/platform/tuppr/upgrades/`; bash tests with a stubbed `kubectl`
(`tests/bash/`), pytest over the rendered manifests, promtool for the alert
cases, kind and Helm in GitHub Actions.

Facts behind it, read on 2026-12-23:

- tuppr's drain (`internal/controller/talosupgrade/upgrade.go`, v0.5.16):
  with `waitForVolumeDetach` on a multi-node cluster tuppr owns the drain,
  whatever `nodrain` says. It cordons, evicts every pod but DaemonSet and
  mirror pods through the eviction API (PDBs respected, refused evictions
  retried every 5 seconds), with a fixed 10-minute timeout, then waits up
  to 2 minutes for the node's VolumeAttachments to go and reboots anyway.
  A drain that times out uncordons the node and retries the batch a minute
  later. The upgrade Job then gets `--drain=false`; `policy.drainTimeout`
  only sets `talosctl`'s own drain and is not used.
- tuppr's hooks: pre-hooks run in order after the initial health check,
  before any node; a failed pre-hook marks the run `Failed`. Post-hooks run
  once the run is `Completed` or `Failed` if a pre-hook was attempted;
  their failures are recorded and do not change the outcome. Each hook is a
  Job in `system-upgrade` owned by the TalosUpgrade, labelled
  `app.kubernetes.io/name: talos-upgrade-hook`, with uid 65532, a read-only
  root filesystem, every capability dropped, seccomp `RuntimeDefault`,
  10m CPU and 64Mi memory requested, 512Mi limit, `backoffLimit: 0` and
  `activeDeadlineSeconds: 600` unless set, deleted 300 s after it finishes.
  There is no per-node hook.
- CNPG (`internal/controller/cluster_create.go`, v1.31.0): while
  `inProgress` and `reusePVC` are both true, the replica PDB is not
  created and, for `instances: 1`, the primary PDB is deleted; the operator
  recreates a missing instance on its PVC without waiting for the other
  pods. With `reusePVC: false` it would delete an unschedulable pod's PVCs
  (`cluster_controller.go`); CNPG refuses that for one instance, and this
  design never sets it.
- The iSCSI PVs of the databases have no node affinity (read on
  `mealie-postgresql-1`), so an evicted instance starts on another
  schedulable node with the same PVC.
- Capacity: the most loaded node requests 9.3 GiB of memory (cp-1); the
  three others have more than 20 GiB unrequested each, so every evicted pod
  fits elsewhere. The one pod pinned to a node, `theater/qbittorrent`
  (`homelab-w-1`), stays Pending until its node is back, as it does today.

## The maintenance window

**Decision:** the CNPG maintenance window with `reusePVC: true`, set for
the whole run on every Cluster, as issue #741 asks.

**Why:** it is CNPG's documented procedure for draining a one-instance
cluster ("Kubernetes upgrade and maintenance": set `inProgress: true` and
`reusePVC: true`; the instance is deleted and recreated on its PVC). The
data never leaves its volume, and CNPG keeps its own record of the
maintenance in the Cluster.

**Rejected:**

- `enablePDB: false` during the run. CNPG's docs now prefer direct PDB
  control and keep the window "mainly for backward compatibility", but
  they recommend `enablePDB: false` for development clusters, and it says
  nothing about keeping the PVC. The window is the documented path for a
  production one-instance cluster on a drained node. The CI job of
  [Proof](#proof) runs on every CNPG chart bump, so a CNPG release that
  drops the window fails CI before it reaches the cluster.
- A second instance per database for the run (scale to 2, switch over,
  drain, scale back): a full base copy of every database for every node
  it runs on, in each run. Out of scope.
- Disabling the PDBs in git (`enablePDB: false` for good): every voluntary
  eviction would kill a database without warning, not only upgrades.

## The maintenance script

`platform/tuppr/upgrades/cnpg-maintenance.sh <on|off>`, POSIX `sh` with
`set -eu`, calls only `kubectl`, and reads the Clusters with
`kubectl get clusters.postgresql.cnpg.io -A -o jsonpath=...` (the image
has no `jq` guarantee).

`on`:

1. List every Cluster (namespace, name, `spec.instances`). A failed list
   exits 1.
2. Patch each with `kubectl patch --type merge -p
   '{"spec":{"nodeMaintenanceWindow":{"inProgress":true,"reusePVC":true}}}'`.
3. Poll every 5 seconds, up to `PDB_TIMEOUT` (120 s), until no
   one-instance Cluster has its primary PDB. Exit 1 with one line per
   Cluster that still has it; exit 0 otherwise.

`off`:

1. List every Cluster.
2. Remove the field from each with `kubectl patch --type merge -p
   '{"spec":{"nodeMaintenanceWindow":null}}'`. A Cluster without it is
   unchanged, so `off` is idempotent.
3. Poll every 10 seconds, up to `READY_TIMEOUT` (900 s), until every
   Cluster has `Ready=True`, `ContinuousArchiving=True` (skipped when
   `REQUIRE_ARCHIVING=false`, for kind) and its primary PDB. Exit 1 with
   one line per Cluster and the condition it lacks; exit 0 otherwise.

Output is one line per action (`on mealie/mealie-postgresql`, `pdb gone
mealie/mealie-postgresql`), so the hook log reads as a checklist.

**Why a script in a ConfigMap:** the hooks take an image and a command,
not a manifest, and the same file runs from the Mac by hand when a run is
stopped halfway (`sh platform/tuppr/upgrades/cnpg-maintenance.sh off` with
the admin kubeconfig). The ConfigMap `cnpg-maintenance-script` comes from a
`configMapGenerator` with `disableNameSuffixHash: true`: the TalosUpgrade
names it in a custom field that Kustomize does not rewrite.

**Rejected:**

- The CNPG `kubectl cnpg maintenance set --all-namespaces --reusePVC`
  plugin: the same patch, plus one more image to pin and trust, and no
  wait for the PDBs.
- A list of Clusters in the script: a new database would be skipped
  without a sign.
- One hook Job per Cluster: nine Jobs to keep in step with the databases,
  for the same patch.

## The hooks

In `platform/tuppr/upgrades/talos-upgrade.yaml`:

```yaml
hooks:
  pre:
    - name: cnpg-maintenance-on
      # renovate: datasource=docker depName=alpine/kubectl
      image: alpine/kubectl:1.38.0@sha256:e76e68c8b9f3423f08ac5b601bccf1b15c7e1cc9e02bab147ac3fb064d7f4569
      command: ["/bin/sh", "/scripts/cnpg-maintenance.sh", "on"]
      serviceAccountName: cnpg-maintenance
      activeDeadlineSeconds: 300
      env:
        - { name: HOME, value: /tmp }
      volumeMounts:
        - { name: scripts, mountPath: /scripts, readOnly: true }
        - { name: tmp, mountPath: /tmp }
      volumes:
        - { name: scripts, configMap: { name: cnpg-maintenance-script } }
        - { name: tmp, emptyDir: {} }
  post:
    - name: cnpg-maintenance-off
      # same image, mounts and ServiceAccount
      command: ["/bin/sh", "/scripts/cnpg-maintenance.sh", "off"]
      activeDeadlineSeconds: 1200
```

The image and digest are those of `components/presync-backup/job.yaml`
on 2026-12-23; the implementer copies the line from there, so Renovate
moves both together. `HOME=/tmp` on an `emptyDir`: `kubectl` writes its
cache under `$HOME` and the root filesystem is read-only. The pre-hook's
300 s cover the 120 s PDB wait; the post-hook's 1200 s cover the 900 s
recovery wait.

Kyverno admits the hook pods without an exception: tuppr's fixed posture
(non-root uid, read-only root, no capabilities, `RuntimeDefault`, requests
and a limit) is what the Deny policies check, and the upgrade Jobs with
the same posture run today. `system-upgrade` enforces ingress only
(`90-enforcement.yaml`), so the pod reaches the API server.

## Access

`platform/tuppr/upgrades/cnpg-maintenance.yaml`: ServiceAccount
`system-upgrade/cnpg-maintenance`, ClusterRole `cnpg-maintenance` with

| API group | Resources | Verbs |
| --- | --- | --- |
| `postgresql.cnpg.io` | `clusters` | `get`, `list`, `patch` |
| `policy` | `poddisruptionbudgets` | `get`, `list` |

and the ClusterRoleBinding. The `platform` AppProject already allows
ClusterRole and ClusterRoleBinding.

**Rejected:** RoleBindings in the six database namespaces: listing
Clusters across namespaces still needs a cluster-wide `list`, and a seventh
namespace would need a change here. `delete` on pods (to force a stop):
the drain evicts; the script never deletes.

## The drain

`policy.nodrain` is removed and `policy.waitForVolumeDetach: true` is set;
no `policy.drainTimeout` (unused when tuppr drains). The comment above
`policy` says why: tuppr drains so that volumes detach before the reboot,
and the hooks open the databases' PDBs for the run.

**Rejected:**

- `nodrain: false` with `drainTimeout` and `talosctl`'s drain: `talosctl`
  does not wait for the CSI volumes, and on a fast reboot a mount can stay
  attached to the old node (`Multi-Attach` on the new one, as the node
  runbooks describe after a power cycle). With `waitForVolumeDetach`,
  `drainTimeout` would be ignored anyway.
- The deprecated `spec.drain` with `disableEviction: true`: it deletes pods
  that a PDB protects, the case CNPG's switchover logic does not expect.

## The health check between nodes

Added to `spec.healthChecks`:

```yaml
- apiVersion: postgresql.cnpg.io/v1
  kind: Cluster
  description: every CloudNativePG cluster Ready
  expr: status.conditions.filter(c, c.type == "Ready").all(c, c.status == "True")
  timeout: 15m
```

No namespace: tuppr lists the kind in every namespace. The controller can
read it: the chart's default `rbac.healthCheckRules` grants `get`, `list`
and `watch` on everything. tuppr evaluates checks before the pre-hook and
before each node; a failing check holds the run in `HealthChecking`
(`timeout` has no effect, as for the existing checks).

**Rejected:** relying on the Application check alone. An Application's
health rolls up every object it owns; the database's own `Ready` is the
condition the next drain depends on.

## Argo CD

No `ignoreDifferences` and no `RespectIgnoreDifferences`. No Cluster
manifest sets `nodeMaintenanceWindow`, live or in git, so the field the
hook adds is one Argo CD does not manage: five of the six Applications sync
with `ServerSideApply=true`, where the hook's field manager owns it; `immich`
syncs client-side, where a field absent from both the manifest and
`last-applied-configuration` is left alone. Self-heal therefore never
removes it. `tests/test_cnpg_maintenance.py` fails when a rendered Cluster
under `deploy/` sets the field, which would make Argo CD fight the hook.

**Rejected:** `ignoreDifferences` on `/spec/nodeMaintenanceWindow` in the
six Applications: six edits for a field git never sets, and
`RespectIgnoreDifferences` changes how those Applications sync every other
field.

## Failure handling

| Failure | What happens | Who acts |
| --- | --- | --- |
| Pre-hook cannot patch, or a PDB stays | Run `Failed` before any node; the post-hook removes the window | `TalosUpgradeFailed` pages; fix, then `tuppr.home-operations.com/reset` |
| A drain times out (a PDB or a stuck pod) | tuppr uncordons and retries a minute later; phase stays `Draining` | `TalosUpgradeStuck` (`job-hung`) pages after 45 minutes |
| A database does not come back between nodes | Run waits in `HealthChecking` | The existing alerts of the database and its app (the app's SLO burn, the CNPG backup alerts) |
| Post-hook: a database not back in 15 minutes | Hook Job fails; run outcome unchanged; window already off | `TalosUpgradeStuck` (`job-failed`) pages |
| Run suspended after the pre-hook | Window stays on until the run resumes and ends | The person who suspended it; the cheatsheet gives the `off` command |
| tuppr controller restarts mid-run | The run resumes from its status; the post-hook runs at the end | Nobody |

A window left on is not a data risk: `reusePVC` stays true, and the only
effect is that the primary PDBs are absent, as they are during a run.

**Rejected:** an alert on a missing primary PDB outside a run. Every
failure path above already pages or has a person at the keyboard; the
remaining case is a deliberate suspend, which the cheatsheet covers.

## Proof

The Talos rehearsal (`scripts/ci/talos-upgrade-rehearsal.sh`) cannot host
the proof: it runs `talosctl upgrade` itself on a QEMU cluster with no
tuppr, no CSI driver and no CNPG, and only when a version or the script
changes.

**CI job `cnpg-maintenance`** (`.github/workflows/ci.yaml`, one more need
of the `ci` job, skipped with success when its paths do not change),
running `scripts/ci/cnpg-maintenance-kind.sh`:

1. A one-node kind cluster; Helm installs `cloudnative-pg` at the
   `targetRevision` of `clusters/homelab/platform/cnpg.yaml`.
2. A one-instance Cluster on kind's default StorageClass; wait `Ready`;
   the primary PDB exists.
3. Apply the rendered `deploy/platform/tuppr/upgrades/` objects other than
   the TalosUpgrade and KubernetesUpgrade (ServiceAccount, ClusterRole,
   binding, ConfigMap).
4. `kubectl auth can-i` as `system:serviceaccount:system-upgrade:cnpg-maintenance`:
   `patch clusters.postgresql.cnpg.io` yes, `delete` no, `get secrets` no.
5. Run `cnpg-maintenance.sh on` as that ServiceAccount
   (`kubectl --as=...`): exit 0, the primary PDB is gone.
6. `kubectl drain` the node (`--ignore-daemonsets --delete-emptydir-data
   --timeout=3m`): it succeeds, so the eviction passed.
7. Uncordon; `REQUIRE_ARCHIVING=false cnpg-maintenance.sh off`: exit 0,
   the Cluster `Ready`, the PDB back, the field gone, the PVC UID equal to
   the one in step 2.

Paths: `platform/tuppr/upgrades/**`, `scripts/ci/cnpg-maintenance-kind.sh`,
`clusters/homelab/platform/cnpg.yaml`. The last makes every CNPG chart
bump prove the window still works.

**Bash test** `tests/bash/test_cnpg_maintenance.sh`, with a stubbed
`kubectl` that records its calls: `on` patches every listed Cluster and
exits 0 when the PDBs go; exits 1 naming the Cluster whose PDB stays; exits
1 when the list fails; `off` removes the field from every Cluster, exits 1
naming a Cluster that stays not `Ready` or not archiving, and exits 0 on
Clusters that never had the window; no call other than `get` and `patch`.
Timeouts come from the environment so the cases run in seconds.

**pytest** `tests/test_cnpg_maintenance.py` over `deploy/`: no Cluster sets
`nodeMaintenanceWindow`; the ClusterRole has exactly the rules of
[Access](#access); the TalosUpgrade has `waitForVolumeDetach: true`, no
`nodrain`, the two hooks with the ServiceAccount and ConfigMap that exist
in the render, and the Cluster health check.

**promtool** in `tests/prometheus/tuppr_test.yaml`: a case for a failed
hook Job (`job_name` `cluster-post-hook-cnpg-maintenance-off-1a2b3c4d`:
tuppr names hook Jobs `<upgrade>-<phase>-hook-<hook name>-<8 hex>`; owner
TalosUpgrade `cluster`) firing `TalosUpgradeStuck` with `reason:
job-failed`, and a case for phase `Draining` for 45 minutes firing it with
`reason: job-hung`.

**Live, staged:** the first run selects `homelab-w-1` only
(`spec.nodeSelector` on `kubernetes.io/hostname`), which proves tuppr's
drain, the volume detach wait and both hooks on the cluster without moving
a database; the second removes the selector, and the control planes drain
their database instances one node at a time.

## The live runs

Both runs need a pending Talos version and the TalosUpgrade suspended when
their PR merges, so that the run starts when it is resumed, inside the
window. On 2026-12-23 both hold (target v1.14.9, nodes on v1.14.8,
suspended since 2026-12-09). If #2851 rolls the nodes out first, task 2
waits for the next Talos version: the TalosUpgrade is suspended before that
version's pull request merges, then task 2 merges and the run is resumed in
the window.

Before each run: an etcd snapshot (`task talos:etcd-snapshot`), the restic
and CNPG backups under 24 hours (no ad-hoc backup otherwise), and
`scripts/maintenance-silence.sh` (`node/homelab-w-1` for the first, 1h;
`cluster` for the second, 2h, as the drain moves databases of every
namespace; `--expire` when done).

## Docs

With task 2, so the docs are true when the behaviour changes:

- `docs/talos-cheatsheet.md`: the "No drain" paragraph becomes the drain,
  the hooks and the Cluster health check; the suspend steps say that a run
  suspended after its pre-hook leaves the window on, with the `off`
  command.
- `docs/talos.md`: the `task talos:upgrade` row no longer says "as tuppr";
  the Upgrades section names the drain and the hooks.
- `docs/runbooks/alerts/TalosUpgradeStuck.md`: a failed hook Job (read its
  log within 5 minutes, or in SigNoz with `k8s.namespace.name =
  system-upgrade`), and switching the window off by hand.
- The comment in `talos-upgrade.yaml` and its header line ("Before each
  node: ...") name the drain and the third health check.

`talos/patches/kubelet-graceful-shutdown.yaml` stays as it is: it still
covers unplanned reboots and the manual path.

At closing: the drain requirements join the `platform-talos` area spec;
the decisions and their rejected options go to the "Why it is like this"
section of `docs/talos.md`.

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Task 1 merged (objects only) | Application `tuppr` `Synced` and `Healthy`; ServiceAccount, ClusterRole, binding and ConfigMap present; CI job `cnpg-maintenance` green | Revert; the `tuppr` Application does not prune, so delete the four objects by name |
| Task 2: run on `homelab-w-1` | Requirements 1.1-1.3, 2.1-2.4, 3.3, 4.1-4.2, 5.1 read live; no `Multi-Attach` event; no new alert outside the silence | Suspend the TalosUpgrade; revert the PR; if the window is still on, `cnpg-maintenance.sh off` by hand; `kubectl uncordon` a node left cordoned |
| Task 3: run on the control planes | As task 2 for each control plane, plus each database's downtime (eviction to `Ready`) in the PR | As task 2; a node that does not come back: the recovery list in `docs/talos-cheatsheet.md` |

Auto-rollback never reverts the `tuppr` Application (`NO_REVERT_APPS` in
`scripts/ci/auto-rollback-decide.sh`), so a revert is a person's choice.
