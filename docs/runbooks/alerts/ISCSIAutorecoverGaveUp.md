# ISCSIAutorecoverGaveUp

`critical`, `action: human`: notifies ntfy outside quiet hours. Rule: [`platform/iscsi-autorecover/rules.yaml`](../../../platform/iscsi-autorecover/rules.yaml).

Shell: [Before you start](README.md#before-you-start).

## What it means

A pod of `namespace`/`workload` cannot use its iSCSI volume (the mount
answers with an I/O error) and `iscsi-autorecover` will not recreate it
([iscsi-autorecover.md](../iscsi-autorecover.md)). The `reason` label says
why:

- `budget`: the workload was recreated twice in the last 24 hours already,
  or the runs did 60 recreates in all. The mount keeps dying: the NAS, its
  network or the volume itself.
- `no-controller`: the pod has no ReplicaSet, StatefulSet or CNPG Cluster
  that would recreate it.

## Confirm

```sh
kubectl -n system-upgrade logs -l app.kubernetes.io/name=iscsi-autorecover --tail=30
kubectl -n system-upgrade get configmap iscsi-autorecover-state -o jsonpath='{.data.state}' | jq .
kubectl -n <namespace> get pods -o wide
```

Expected while it fires: a `dead:` line and a `gave up: <reason>` line for
the pod, and for `budget` its recreates in the state.

## Fix

1. `budget`: look at the NAS first (`HomelabNASDown`, `NASPool*`, its
   uptime) and at the node's kernel log (`talosctl -n <ip> dmesg | grep -i 'iscsi\|xfs'`):
   sessions that keep failing are not a one-off outage.
2. Recreate the pod by hand, its node cordoned so the replacement stages
   the volume afresh:
   `kubectl cordon <node>`, `kubectl -n <namespace> delete pod <pod>`, wait
   until the replacement is scheduled on another node, `kubectl uncordon <node>`.
3. `no-controller`: a bare pod is gone once deleted; recreate it from where
   it came from.

## Resolved when

The next run (5 minutes) finds the mount alive or recreates the pod; the
alert clears at that push.

## Links

- [iscsi-autorecover.md](../iscsi-autorecover.md)
- [ISCSIMountsDeadUnrecovered](ISCSIMountsDeadUnrecovered.md)
- [HomelabNASDown](HomelabNASDown.md)
