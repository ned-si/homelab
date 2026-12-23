# Design: cnpg-drain-on-upgrade

## Overview

The TalosUpgrade `cluster` switches from `policy.nodrain: true` to
`policy.waitForVolumeDetach: true`, so tuppr drains each node itself and
waits for its CSI volumes to detach before the reboot. Two tuppr hooks wrap
every run: the pre-hook puts every CNPG Cluster in a maintenance window
(`nodeMaintenanceWindow: {inProgress: true, reusePVC: true}`), which makes
CNPG delete the primary PDB of each one-instance cluster, so the drain can
evict the instance; the post-hook removes the window and waits until every
database is `Ready`, archiving and protected by its PDB again. A
ValidatingAdmissionPolicy lets the hooks' identity change that one field
and nothing else. A third health check makes tuppr wait for every Cluster
to be `Ready` before each node. The proof is a CI job that runs the hook
script against the real CNPG chart in kind, then a first live run on
`homelab-w-1` alone, then the control planes.

Technology, locked by this design: tuppr's `TalosUpgrade` hooks, policy and
health checks (tuppr 0.5.16, CRD `talosupgrades.tuppr.home-operations.com`
v1alpha1); CNPG's `spec.nodeMaintenanceWindow` (operator 1.31.0, chart
0.30.0); a POSIX `sh` script that calls only `kubectl`, on
`alpine/kubectl:1.38.0` pinned by digest; a Kubernetes
`ValidatingAdmissionPolicy` (`admissionregistration.k8s.io/v1`, CEL);
Kustomize rendering into
`deploy/platform/tuppr/upgrades/`; bash tests with a stubbed `kubectl`
(`tests/bash/`), pytest over the rendered manifests, promtool for the alert
cases, kind and Helm in GitHub Actions.

Facts behind it, read on 2026-12-23:

- tuppr's drain (`internal/controller/talosupgrade/upgrade.go`, v0.5.16):
  with `waitForVolumeDetach` on a multi-node cluster tuppr owns the drain,
  whatever `nodrain` says. It cordons, evicts every pod but DaemonSet and
  mirror pods through the eviction API (PDBs respected, refused evictions
  retried every 5 seconds), with a fixed 10-minute timeout, then waits up
  to 2 minutes for the node's VolumeAttachments to go and reboots anyway,
  logging `Volumes did not detach before timeout, proceeding with upgrade`.
  A drain that times out uncordons the node; a minute later tuppr re-runs
  the health checks (phase `HealthChecking`, even when they pass) and
  drains again. The upgrade Job then gets `--drain=false`;
  `policy.drainTimeout` only sets `talosctl`'s own drain and is not used.
- Every pod is evicted at once, so each replacement pod of an RWO volume
  gets `FailedAttachVolume` `Multi-Attach` warnings until the old
  VolumeAttachment is gone. That is normal on a working drain.
- tuppr's hooks: pre-hooks run in order after the initial health check,
  before any node; a failed pre-hook skips the rest, runs the post-hooks
  and marks the run `Failed`. Post-hooks run once the run is `Completed` or
  `Failed` if a pre-hook was attempted; their failures are recorded and do
  not change the outcome. Each hook is a Job in `system-upgrade` owned by
  the TalosUpgrade, named `<upgrade>-<phase>-hook-<name>-<8 hex>`,
  labelled `app.kubernetes.io/name: talos-upgrade-hook`, with uid 65532, a
  read-only root filesystem, every capability dropped, seccomp
  `RuntimeDefault`, 10m CPU and 64Mi memory requested, 512Mi limit,
  `backoffLimit: 0` and `activeDeadlineSeconds: 600` unless set. There is
  no per-node hook.
- When a hook Job ends, tuppr increments
  `tuppr_hook_executions_total{upgrade_name, hook_phase, hook_name, result}`,
  logs `Hook job failed` on a failure, and deletes the Job and its pod at
  once (foreground propagation); `ttlSecondsAfterFinished: 300` is only a
  backstop. A hook's log is therefore gone seconds after it ends, and
  kube-state-metrics, scraped every 30 seconds, rarely sees the Job.
- CNPG (`internal/controller/cluster_create.go`, v1.31.0): while
  `inProgress` and `reusePVC` are both true, the replica PDB is not
  created and, for `instances: 1`, the primary PDB is deleted; the operator
  recreates a missing instance on its PVC without waiting for the other
  pods. With `reusePVC: false` it would delete an unschedulable pod's PVCs
  (`cluster_controller.go`); CNPG refuses that for one instance, and this
  design never sets it.
- The iSCSI PVs of the databases have no node affinity (read on
  `mealie-postgresql-1`), so an evicted instance can start elsewhere with
  the same PVC.
- Placement: the MutatingPolicy
  `infrastructure/kyverno-policies/stateful-on-control-planes.yaml` makes
  every CNPG instance and the listed stateful apps (label
  `homelab.lilalala.com/spread: stateful`) require a control plane, so an
  instance evicted from one control plane starts on one of the two
  others. After a run, the last control plane drained holds no stateful
  pod until they are next recreated: the spread that
  `docs/architecture.md` describes does not hold after a run.
- Capacity: allocatable memory is about 30.4 GiB per node; requests are
  cp-1 9292Mi, cp-2 6006Mi, cp-3 5204Mi, w-1 4342Mi. When cp-1, the most
  loaded, is drained, cp-2 and cp-3 each keep more than 24 GiB
  unrequested, so every evicted pod fits. The one pod pinned to a node,
  `theater/qbittorrent` (`homelab-w-1`), stays Pending until its node is
  back, as it does today.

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
  control and keep the window "mainly for backward compatibility", and on
  network storage the default self-healing would reuse the volume after a
  drain too. The window is kept because issue #741 fixes the mechanism,
  `reusePVC: true` states the reuse explicitly instead of relying on a
  default, and CNPG documents it for draining a one-instance cluster. The
  CNPG 1.31.0 webhook warns `Consider using .spec.enablePDB instead of the
  node maintenance window feature` on every Cluster that has the field:
  that warning is expected in the hook output, and the bash test's
  `kubectl` stub prints it. The CI job of [Proof](#proof) runs on every
  CNPG chart bump, so a CNPG release that drops the window fails CI before
  it reaches the cluster.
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
      # renovate: datasource=docker depName=alpine/kubectl
      image: alpine/kubectl:1.38.0@sha256:e76e68c8b9f3423f08ac5b601bccf1b15c7e1cc9e02bab147ac3fb064d7f4569
      command: ["/bin/sh", "/scripts/cnpg-maintenance.sh", "off"]
      serviceAccountName: cnpg-maintenance
      activeDeadlineSeconds: 1200
      env:
        - { name: HOME, value: /tmp }
      volumeMounts:
        - { name: scripts, mountPath: /scripts, readOnly: true }
        - { name: tmp, mountPath: /tmp }
      volumes:
        - { name: scripts, configMap: { name: cnpg-maintenance-script } }
        - { name: tmp, emptyDir: {} }
```

The image and digest are those of `components/presync-backup/job.yaml`
on 2026-12-23; the implementer copies the line from there, so Renovate
moves all three together. The pytest compares the two hooks field by
field and allows them to differ only in `name`, `command` and
`activeDeadlineSeconds`. `HOME=/tmp` on an `emptyDir`: `kubectl` writes its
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

RBAC cannot narrow `patch` to one field, and the token is mounted in a pod
of a third-party image. Without a guard it could change `immich-db`'s
`spec.imageName` (a one-way upgrade the repo allows only through a spec),
the backup configuration, `enableSuperuserAccess`, `instances`, or add the
annotation `cnpg.io/hibernation`. `platform/tuppr/upgrades/cnpg-maintenance-guard.yaml`
holds a ValidatingAdmissionPolicy and its binding, evaluated in the API
server:

```yaml
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicy
metadata:
  name: cnpg-maintenance-window-only
spec:
  failurePolicy: Fail
  matchConstraints:
    resourceRules:
      - apiGroups: [postgresql.cnpg.io]
        apiVersions: ["*"]
        operations: [UPDATE]
        resources: [clusters]
  matchConditions:
    - name: hook-identity
      expression: request.userInfo.username == "system:serviceaccount:system-upgrade:cnpg-maintenance"
  validations:
    - expression: >-
        object.spec.filter(k, k != "nodeMaintenanceWindow").all(k, k in oldObject.spec && object.spec[k] == oldObject.spec[k]) &&
        oldObject.spec.filter(k, k != "nodeMaintenanceWindow").all(k, k in object.spec)
      message: cnpg-maintenance may change spec.nodeMaintenanceWindow only
    - expression: >-
        (has(object.metadata.labels) ? object.metadata.labels : {}) == (has(oldObject.metadata.labels) ? oldObject.metadata.labels : {}) &&
        (has(object.metadata.annotations) ? object.metadata.annotations : {}) == (has(oldObject.metadata.annotations) ? oldObject.metadata.annotations : {})
      message: cnpg-maintenance may not change a Cluster's labels or annotations
---
apiVersion: admissionregistration.k8s.io/v1
kind: ValidatingAdmissionPolicyBinding
metadata:
  name: cnpg-maintenance-window-only
spec:
  policyName: cnpg-maintenance-window-only
  validationActions: [Deny]
```

The match condition limits the policy to the hook's identity: the CNPG
operator, Argo CD and a person running `off` from the Mac are not
affected. `ValidatingAdmissionPolicy` and `ValidatingAdmissionPolicyBinding`
join the cluster-scoped kinds of the `platform` AppProject
(`clusters/homelab/bootstrap/project-platform.yaml`), which repo-policy
`appproject-kinds` checks. If the CEL type check rejects the `{}`
fallbacks, the implementer uses the optional form
(`object.metadata.?labels.orValue({})`); the kind test decides.

The policy runs after the mutating webhooks. CNPG's webhook applies its
defaults on every Cluster update (`internal/webhook/v1/cluster_webhook.go`,
v1.31.0), so after a CNPG upgrade that adds a default, the hook's first
patch of a Cluster last written by the older operator carries the new
default in `object.spec`, and the policy denies it. The run then ends
`Failed` before any node, which is safe. The recovery is an admin no-op
update that stores the defaults (`kubectl -n <ns> patch
clusters.postgresql.cnpg.io <name> --type merge -p '{"spec":{}}'` with the
admin kubeconfig), then `tuppr.home-operations.com/reset`. The live runs
check for it first with a server-side dry run of the window patch as the
hook identity ([The live runs](#the-live-runs)). All nine live Clusters
carry the defaults of CNPG 1.31.0 on 2026-12-23.

**Rejected:**

- A kind job that creates the Cluster on the previous CNPG chart and then
  upgrades it: it would fail CI on every CNPG bump that adds a default and
  block Renovate, for a failure that already stops the run before any node.

- RBAC alone: `patch` covers the whole object, so 3.1 would rest on the
  script's good behaviour only.
- A Kyverno policy: the repo's Kyverno policies run with `failurePolicy:
  Ignore` (`infrastructure/kyverno-policies/kustomization.yaml`), so they
  let requests through while Kyverno is down; the admission policy needs
  no webhook.
- RoleBindings in the six database namespaces: listing Clusters across
  namespaces still needs a cluster-wide `list`, and a seventh namespace
  would need a change here.
- `delete` on pods (to force a stop): the drain evicts; the script never
  deletes.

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
  expr: status.conditions.exists(c, c.type == "Ready" && c.status == "True")
  timeout: 15m
```

`exists` fails a Cluster that has no `Ready` condition yet, such as one
CNPG has not reconciled. No namespace: tuppr lists the kind in every
namespace. The controller can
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
| Pre-hook cannot patch (the admission policy's message names a Cluster it denied), or a PDB stays | Run `Failed` before any node; the post-hook removes the window | `TalosUpgradeFailed` pages; fix, then `tuppr.home-operations.com/reset` |
| Pre-hook denied by `cnpg-maintenance-window-only` after a CNPG upgrade: the operator's webhook added new defaults to the Cluster ([Access](#access)) | Run `Failed` before any node; the post-hook removes the window | `TalosUpgradeFailed` pages; an admin no-op update stores the defaults (`kubectl -n <ns> patch clusters.postgresql.cnpg.io <name> --type merge -p '{"spec":{}}'` with the admin kubeconfig), then `tuppr.home-operations.com/reset` |
| A drain times out (a PDB or a stuck pod) | tuppr uncordons, re-runs the health checks and drains again a minute later | `TalosUpgradeStuck` (`node-mid-upgrade`) pages once the node has been cordoned within every 5 minutes for 30 minutes without the target version |
| A database does not come back between nodes | Run waits in `HealthChecking` | The existing alerts of the database and its app (the app's SLO burn, the CNPG backup alerts) |
| Post-hook: a database not back in 15 minutes | Hook Job fails and is deleted; run outcome unchanged; window already off | `TalosUpgradeStuck` (`hook-failed`) pages |
| Run suspended after the pre-hook | Window stays on until the run resumes and ends | The person who suspended it; the cheatsheet gives the `off` command |
| tuppr controller restarts mid-run | The run resumes from its status; the post-hook runs at the end | Nobody |

A window left on is not a data risk: `reusePVC` stays true, and the only
effect is that the primary PDBs are absent, as they are during a run.

The alerts, in `platform/kube-prometheus-stack/routes/tuppr-alerts.yaml`:

- New `TalosUpgradeStuck` rule, `reason: hook-failed`, on the counter
  tuppr increments before it deletes the Job. The second term catches the
  first failure after a controller start, when the series appears at 1
  and `increase()` is 0:

  ```yaml
  - alert: TalosUpgradeStuck
    expr: |
      sum by (upgrade_name, hook_phase, hook_name) (increase(tuppr_hook_executions_total{result="failure"}[10h])) > 0
      or
      sum by (upgrade_name, hook_phase, hook_name) (
        tuppr_hook_executions_total{result="failure"}
        unless tuppr_hook_executions_total{result="failure"} offset 10h
      )
    labels:
      severity: warning
      action: human
      reason: hook-failed
    annotations:
      runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/TalosUpgradeStuck.md
      summary: "Talos upgrade {{ $labels.upgrade_name }}: {{ $labels.hook_phase }}-hook {{ $labels.hook_name }} failed"
      description: >-
        The hook Job failed and tuppr deleted it with its log. Run
        sh platform/tuppr/upgrades/cnpg-maintenance.sh off from the Mac
        with the admin kubeconfig: it switches the window off and prints
        each Cluster that is not back and the condition it lacks. Silence
        this alert once the Clusters are fixed.
  ```

  No `for`: the counter moves once per failure. The 10-hour window is
  longer than the 9-hour quiet period (23:00-08:00,
  `platform/kube-prometheus-stack/values.yaml`), where only a group still
  firing at 08:00 notifies: a night failure, from a Renovate Talos bump,
  still pages in the morning. The operator silences the alert once the
  Clusters are fixed. A pre-hook failure also pages through
  `TalosUpgradeFailed` (the phase gauge). The `job-failed` rule stays for
  the upgrade Jobs.
- The existing `node-mid-upgrade` rule reads the cordon over 5 minutes, so
  the 1-minute uncordon between drain retries does not restart its
  `for: 30m`:

  ```yaml
  expr: |
    tuppr:node:version_mismatch
    and on (node) (
      max by (node) (max_over_time(kube_node_spec_unschedulable[5m])) == 1
      or on (node)
      max by (node) (kube_node_status_condition{condition="Ready", status="true"}) == 0
    )
  ```

  In a healthy run a node is cordoned from its drain until tuppr uncordons
  it after its reboot, when its version already matches, so the rule stays
  quiet. The `job-hung` rule (`Upgrading|Rebooting|Draining`, `for: 45m`)
  stays as it is.

`tests/alertmanager/` routes `TalosUpgradeStuck` by name only, so its
fixtures do not change.

**Rejected:**

- Paging on the hook Job through kube-state-metrics (`job-failed`): the
  Job exists for about a second.
- A separate `job-hung` rule on the `Draining` phase over a 15-minute
  `max_over_time`: in a healthy run of several nodes, with a cycle of
  about 10 to 17 minutes per node, it stays at 1 from the first drain to
  past the last and pages after 45 minutes.
- A 30-minute `hook-failed` window: a failure during quiet hours fires and
  resolves before 08:00 and never notifies.
- An alert on a missing primary PDB outside a run. Every failure path
  above already pages or has a person at the keyboard; the remaining case
  is a deliberate suspend, which the cheatsheet covers.

## Proof

The Talos rehearsal (`scripts/ci/talos-upgrade-rehearsal.sh`) cannot host
the proof: it runs `talosctl upgrade` itself on a QEMU cluster with no
tuppr, no CSI driver and no CNPG, and only when a version or the script
changes.

**CI job `cnpg-maintenance`** (`.github/workflows/ci.yaml`, one more need
of the `ci` job, skipped with success when its paths do not change),
running `scripts/ci/cnpg-maintenance-kind.sh`:

1. A one-node kind cluster; Helm installs `cloudnative-pg` at the
   `targetRevision` of `clusters/homelab/platform/cnpg.yaml`, release
   `cnpg` in namespace `cnpg-system` (Deployment `cnpg-cloudnative-pg`).
2. A one-instance Cluster on kind's default StorageClass; wait `Ready`;
   the primary PDB exists.
3. `kubectl create namespace system-upgrade && kubectl -n system-upgrade
   apply -f <files>` with the rendered `deploy/platform/tuppr/upgrades/`
   objects other than the TalosUpgrade and KubernetesUpgrade
   (ServiceAccount, ClusterRole, binding, ConfigMap, admission policy and
   its binding). The rendered namespaced objects carry no namespace; the
   Application sets it.
4. `kubectl auth can-i` as `system:serviceaccount:system-upgrade:cnpg-maintenance`:
   `patch clusters.postgresql.cnpg.io` yes, `delete` no, `get secrets` no.
5. Build a kubeconfig for the ServiceAccount from
   `kubectl -n system-upgrade create token cnpg-maintenance` and the kind
   cluster's server and CA. With it: `kubectl patch` of `spec.instances`
   and adding the annotation `cnpg.io/hibernation` are denied with the
   policy's messages; then `KUBECONFIG=<that file> sh
   platform/tuppr/upgrades/cnpg-maintenance.sh on`: exit 0, the primary PDB
   is gone.
6. `kubectl drain` the node (`--ignore-daemonsets --delete-emptydir-data
   --timeout=3m`): it succeeds, so the eviction passed.
7. Uncordon; the drain evicted the CNPG operator too, and its Cluster
   webhook (`failurePolicy: Fail`) refuses patches until it is back, so
   `kubectl -n cnpg-system rollout status deployment/cnpg-cloudnative-pg
   --timeout=3m` first; then `KUBECONFIG=<that file> REQUIRE_ARCHIVING=false sh
   platform/tuppr/upgrades/cnpg-maintenance.sh off`: exit 0, the Cluster
   `Ready`, the PDB back, the field gone, the PVC UID equal to the one in
   step 2.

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
[Access](#access); the admission policy matches the hook's username and
its binding has `validationActions: [Deny]`; the TalosUpgrade has
`waitForVolumeDetach: true`, no `nodrain`, the two hooks with the
ServiceAccount and ConfigMap that exist in the render and equal in every
field but `name`, `command` and `activeDeadlineSeconds`, and the Cluster
health check with `expr` equal to
`status.conditions.exists(c, c.type == "Ready" && c.status == "True")`;
while task 2's selector is there,
`spec.nodeSelector == {matchLabels: {kubernetes.io/hostname: homelab-w-1}}`.

**promtool** in `tests/prometheus/tuppr_test.yaml`: two `hook-failed`
cases, `tuppr_hook_executions_total{upgrade_name="cluster",
hook_phase="post", hook_name="cnpg-maintenance-off", result="failure"}`
appearing at 1 and the same counter going from 1 to 2, each firing
`TalosUpgradeStuck` with `reason: hook-failed` 9 hours after the failure
and resolved 11 hours after it; for `node-mid-upgrade`, a node with
`tuppr:node:version_mismatch` cordoned 10 minutes and uncordoned 1 minute
in a loop, firing within 35 minutes, and four nodes in turn, each cordoned
8 minutes, 12 minutes apart, on the target version after their reboot,
firing nothing.

**Live, staged:** the first run selects `homelab-w-1` only
(`spec.nodeSelector: {matchLabels: {kubernetes.io/hostname: homelab-w-1}}`;
the field is a LabelSelector), which proves tuppr's drain, the volume
detach wait and both hooks on the cluster. It moves no database, but it
does move every pod of `homelab-w-1` that is not a DaemonSet pod:
`immich-server` with the photo library volume (`immich-data`),
`immich-machine-learning`, `signoz-0`, `evcc`, the `theater` *arr apps and
their config volumes, the democratic-csi controller, cert-manager, the
Tailscale operator and its proxies, and Argo CD's ApplicationSet
controller (read on 2026-12-23). The CSI controller holds the
`external-attacher` (`org.democratic-csi.iscsi` has `attachRequired:
true`), so every detach on `homelab-w-1` waits for its new pod, inside
tuppr's 2-minute wait. The second run removes the selector, and the
control planes drain their database instances one node at a time.

## The live runs

Both runs need a pending Talos version and the TalosUpgrade suspended when
their PR merges, so that the run starts when it is resumed, inside the
window. On 2026-12-23 both hold (target v1.14.9, nodes on v1.14.8,
suspended since 2026-12-09). If #2851 rolls the nodes out first, task 2
waits for the next Talos version: the TalosUpgrade is suspended before that
version's pull request merges, then task 2 merges and the run is resumed in
the window.

Before each run: every Argo CD Application `Healthy` (`kubectl -n argo get
applications` shows no other health), as the TalosUpgrade's Application
check holds the run in `HealthChecking` otherwise; on 2026-12-23 `signoz`
is `Degraded` until #2886 removes it. For each Cluster, with the admin
kubeconfig, the hook's window patch is accepted in a server-side dry run,
which passes through CNPG's webhooks and the admission policy
([Access](#access)):
`kubectl --as=system:serviceaccount:system-upgrade:cnpg-maintenance -n <ns>
patch clusters.postgresql.cnpg.io <name> --type merge --dry-run=server -p
'{"spec":{"nodeMaintenanceWindow":{"inProgress":true,"reusePVC":true}}}'`;
a denial is fixed with the admin no-op update of
[Failure handling](#failure-handling) before the run. An etcd snapshot (`task
talos:etcd-snapshot`), the restic and CNPG backups under 24 hours (no
ad-hoc backup otherwise), and `scripts/maintenance-silence.sh cluster`
(1h for the first, 2h for the second: each drain moves the pods of many
namespaces; `--expire` when done). Before the first run only: a ZFS
snapshot `pre-cnpg-drain-<yyyymmdd>` of the Immich library zvol (PVC
`immich/immich-data`, [docs/backups.md](../../../docs/backups.md#pre-change-snapshots)),
as the drain moves the photo library volume to another node.

The hook output is captured live, since tuppr deletes each hook pod when
it ends: before the resume, a background loop watches
`kubectl -n system-upgrade get pods -l app.kubernetes.io/name=talos-upgrade-hook -w -o name`
and starts one `kubectl -n system-upgrade logs -f --pod-running-timeout=60s <pod>`
per new pod name into a file under `/tmp`; its PID is kept and killed after
the post-hook. `kubectl logs -f -l` alone does not follow pods created
after it starts. If the capture misses a hook, `sh
platform/tuppr/upgrades/cnpg-maintenance.sh off` run by hand after the run
(idempotent) gives the read-back of every Cluster.

## Docs

With task 2, so the docs are true when the behaviour changes:

- `docs/talos-cheatsheet.md`: the "No drain" paragraph becomes the drain,
  the hooks and the Cluster health check; the suspend steps say that a run
  suspended after its pre-hook leaves the window on, with the `off`
  command.
- `docs/talos.md`: the `task talos:upgrade` row no longer says "as tuppr";
  the Upgrades section names the drain and the hooks.
- `docs/runbooks/alerts/TalosUpgradeFailed.md`: a pre-hook denied by
  `cnpg-maintenance-window-only` after a CNPG upgrade, its cause (new
  defaults from CNPG's webhook) and its recovery (the admin no-op update,
  then `tuppr.home-operations.com/reset`).
- `docs/runbooks/alerts/TalosUpgradeStuck.md`: the `hook-failed` reason,
  silenced once the Clusters are fixed, and the drain retries under
  `node-mid-upgrade`. A failed hook leaves no log
  (tuppr deletes the Job at once): `kubectl -n system-upgrade logs
  deploy/tuppr` has `Hook job failed` with the hook name, and `sh
  platform/tuppr/upgrades/cnpg-maintenance.sh off` from the Mac with the
  admin kubeconfig switches the window off and prints each Cluster that
  is not back and the condition it lacks.
- The comment in `talos-upgrade.yaml` and its header line ("Before each
  node: ...") name the drain and the third health check.

With task 3: `docs/architecture.md`, where it says the stateful pods are
spread across the control planes, adds that a Talos run leaves the last
control plane drained without them until they are next recreated.

`talos/patches/kubelet-graceful-shutdown.yaml` stays as it is: it still
covers unplanned reboots and the manual path.

At closing: the drain requirements join the `platform-talos` area spec;
the decisions and their rejected options go to the "Why it is like this"
section of `docs/talos.md`.

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Task 1 merged (objects only) | Application `tuppr` `Synced` and `Healthy`; ServiceAccount, ClusterRole, binding, ConfigMap, admission policy and its binding present; CI job `cnpg-maintenance` green | Revert; the `tuppr` Application does not prune, so delete the six objects by name |
| Task 2: run on `homelab-w-1` | Requirements 1.1-1.3, 2.1-2.4, 3.3, 4.1-4.2, 5.1 read live; no `Volumes did not detach before timeout` in the tuppr log; every evicted pod that a ReplicaSet, a StatefulSet or a CNPG Cluster owns has a replacement `Running` within 10 minutes of its eviction, `theater/qbittorrent` within 10 minutes of the node's return to `Ready`, Job pods not counted; `immich-server` `Running` and the Immich public probe green; no new alert outside the silence | Suspend the TalosUpgrade; revert the PR; if the window is still on, `cnpg-maintenance.sh off` by hand; `kubectl uncordon` a node left cordoned; the Immich library: the `pre-cnpg-drain-<yyyymmdd>` snapshot |
| Task 3: run on the control planes | As task 2 for each control plane, plus each database's downtime (eviction to `Ready`) and the stateful pods' placement in the PR | As task 2; a node that does not come back: the recovery list in `docs/talos-cheatsheet.md` |

Auto-rollback never reverts the `tuppr` Application (`NO_REVERT_APPS` in
`scripts/ci/auto-rollback-decide.sh`), so a revert is a person's choice.
