# Automatic recreate of pods on a dead iSCSI mount (iscsi-autorecover)

When the NAS is away longer than the iSCSI `replacement_timeout` (900
seconds), every session fails its queued I/O, and XFS shuts down on the
volumes with writes in flight. The session logs back in when the NAS
returns; the filesystem stays shut down. The pod's containers then fail
with `failed to stat .../mount: input/output error`, and a replacement on
the same node reuses the dead staging mount (2026-12-13, 35 pods by hand).
`iscsi-autorecover` does that recovery when nobody is around. This page
says how it decides, how to switch it off and how to check it.

- Code: [`platform/iscsi-autorecover/autorecover.py`](../../platform/iscsi-autorecover/autorecover.py),
  CronJob `system-upgrade/iscsi-autorecover`, every 5 minutes.
- Pages: [ISCSIAutorecoverGaveUp](alerts/ISCSIAutorecoverGaveUp.md),
  [ISCSIMountsDeadUnrecovered](alerts/ISCSIMountsDeadUnrecovered.md).
  Review: [ISCSIAutorecoverStale](alerts/ISCSIAutorecoverStale.md).
- Why it is built like this: [decisions.md](../decisions.md#a-nas-reboot-is-ridden-out).

## What a run does

1. Reads the nodes, the iSCSI PVs (driver `org.democratic-csi.iscsi`) and
   every scheduled pod with an iSCSI volume, and its state (ConfigMap
   `iscsi-autorecover-state`: since when the NAS answers, the recreates of
   the last 2 days).
2. Asks the blackbox exporter whether `192.168.1.228:3260` answers. Pods
   may not reach the NAS themselves.
3. With the NAS up, finds the dead mounts:
   - a container waiting in `CreateContainerError` whose message is
     `failed to stat ".../pods/<uid>/volumes/kubernetes.io~csi/<pv>/mount": ... input/output error`
     for one of the pod's iSCSI volumes;
   - `talosctl -n <node> ls` of each other mount answering
     `input/output error`, twice, 10 seconds apart. A timeout or another
     error counts as unknown, never as dead.
4. Lifts a cordon an earlier run left (annotation
   `homelab.lilalala.com/iscsi-autorecover-cordon`).
5. Recreates the dead pods one at a time, when every condition below holds:
   cordon the node, delete the pod (its UID as precondition), uncordon once
   the replacement is placed on another node or the old pod's volumes have
   left the node (3 minutes at most, and always), then wait up to 10
   minutes for a Ready replacement. Keycloak first, then monitoring, then
   the CNPG instances, then the rest by namespace and name. No new recreate
   after 10 minutes of run time.

| Condition | Why |
| --- | --- |
| The NAS answers, and has for 5 minutes | A recreate while it is away fails again; 5 minutes rides out a NAS that reboots twice |
| Every node is Ready | A replacement needs somewhere to go |
| No node is cordoned, except by this job | Maintenance, a tuppr upgrade |
| The pod's controller is a ReplicaSet, a StatefulSet or a CNPG Cluster | Something recreates the pod; a Job's pod is left to its Job |
| Fewer than 2 recreates of the workload in 24 hours, and 60 in all | The budget |

It deletes pods and cordons nodes, nothing else: no verb on claims or
volumes, no write to a Deployment, StatefulSet or CNPG Cluster. Each step is
in the run's log, one line per dead pod.

## What notifies

- A recreate: an event on Homelab / Automation
  (`source="iscsi-autorecover"`, result `ok` or `failed`). No page.
- [ISCSIAutorecoverGaveUp](alerts/ISCSIAutorecoverGaveUp.md) pages when a
  pod has a dead mount and the runs will not recreate it: `budget` or
  `no-controller`.
- [ISCSIMountsDeadUnrecovered](alerts/ISCSIMountsDeadUnrecovered.md) pages
  when dead mounts outlast 90 minutes of runs: blocked, stopped, or the
  replacements fail too.
- Runs that stop wait on the Alerts dashboard
  ([ISCSIAutorecoverStale](alerts/ISCSIAutorecoverStale.md)).
- While the NAS is down, nothing is probed: `HomelabNASDown` pages after 10
  minutes.

## Switch it off

| For | Do | Undo |
| --- | --- | --- |
| Everything, while you work on a node | `kubectl cordon <node>`: any cordon blocks every recreate | `kubectl uncordon <node>` |
| Everything, until further notice | A pull request that sets `DRY_RUN` to `"1"` in [`cronjob.yaml`](../../platform/iscsi-autorecover/cronjob.yaml): the runs only log what they would do | The same with `"0"` |

A dry run pushes nothing, so `ISCSIAutorecoverStale` lists it on the Alerts
dashboard until it is back on. Planned NAS work stops the workloads first
(`scripts/nas-maintenance.sh down`), so there is nothing to recreate.

## Check it

Read-only: the last run's log.

```sh
kubectl -n system-upgrade get cronjob iscsi-autorecover
kubectl -n system-upgrade logs -l app.kubernetes.io/name=iscsi-autorecover --tail=20
```

Expected: `NAS 192.168.1.228:3260 up`, every node `Ready`,
`mounts checked <n>, dead 0, unknown 0` (`n` about 40, one per iSCSI
volume of a scheduled pod) and `decision: nothing to do`. `unknown` equal
to `n` means the mount probe is off: no Talos credentials (Secret
`iscsi-autorecover`, written by Talos once the control planes allow
`os:reader`).

A dry run now, from the CronJob:

```sh
kubectl -n system-upgrade create job --from=cronjob/iscsi-autorecover iscsi-autorecover-manual --dry-run=client -o yaml \
  | yq '(.spec.template.spec.containers[0].env[] | select(.name == "DRY_RUN")).value = "1"' \
  | kubectl apply -f -
kubectl -n system-upgrade wait --for=condition=complete --timeout=600s job/iscsi-autorecover-manual
kubectl -n system-upgrade logs job/iscsi-autorecover-manual
kubectl -n system-upgrade delete job iscsi-autorecover-manual
```

The state and the budget:

```sh
kubectl -n system-upgrade get configmap iscsi-autorecover-state -o jsonpath='{.data.state}' | jq .
```

The timeout on the live sessions, per node (900 expected; 120 is a
session staged before the change):

```sh
talosctl -n <ip> ls /sys/class/iscsi_session
talosctl -n <ip> read /sys/class/iscsi_session/<session>/recovery_tmo
```

## Limits

- It finds a dead mount only on a scheduled pod. A pod that is gone took
  its mount with it.
- A Running pod whose app keeps the dead filesystem's errors to itself
  shows only through the mount probe: without Talos credentials it waits
  for the API signal, which comes at its next container restart.
- One pod at a time: after a NAS outage that killed 35 mounts, the whole
  recovery takes about as long as it did by hand (43 minutes), without a
  person.
- It runs in the cluster: with a node NotReady or cordoned it does nothing
  (by design); `ISCSIMountsDeadUnrecovered` pages after 90 minutes.
