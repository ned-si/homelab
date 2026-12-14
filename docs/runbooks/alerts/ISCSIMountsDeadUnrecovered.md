# ISCSIMountsDeadUnrecovered

`critical`, `action: human`: notifies ntfy outside quiet hours. Rule: [`platform/iscsi-autorecover/rules.yaml`](../../../platform/iscsi-autorecover/rules.yaml).

Shell: [Before you start](README.md#before-you-start).

## What it means

For 90 minutes, `iscsi-autorecover`'s runs found pods whose iSCSI mount
answers with an I/O error, and nothing cleared them
([iscsi-autorecover.md](../iscsi-autorecover.md)). Either the runs are
blocked (a node NotReady or cordoned, the NAS settling again and again),
they stopped after their last push, or each replacement dies too. The apps
on those pods are down.

## Confirm

```sh
kubectl get nodes
kubectl -n system-upgrade logs -l app.kubernetes.io/name=iscsi-autorecover --tail=30
kubectl get pods -A -o wide | grep -v 'Running\|Completed'
```

Expected while it fires: `dead:` lines in the log, and `blocked:` lines
naming the guard, or recreates ending in `not-ready`.

## Fix

1. `blocked: nodes cordoned`: finish or undo the maintenance
   (`kubectl uncordon <node>`); the next run starts.
2. `blocked: nodes NotReady`: [HomelabNodeDown](HomelabNodeDown.md) first.
3. `blocked: NAS ...`: [HomelabNASDown](HomelabNASDown.md).
4. Replacements `not-ready`: read the new pod's events
   (`kubectl -n <ns> describe pod <pod>`); an `input/output error` on a
   fresh node is the volume or the NAS, not a stale mount.
5. No runs: [ISCSIAutorecoverStale](ISCSIAutorecoverStale.md). Recreate the
   pods by hand meanwhile, one at a time, each with its node cordoned
   ([ISCSIAutorecoverGaveUp](ISCSIAutorecoverGaveUp.md#fix), step 2).

## Resolved when

A run finds no dead mount; the alert clears at that push.

## Links

- [iscsi-autorecover.md](../iscsi-autorecover.md)
- [ISCSIAutorecoverGaveUp](ISCSIAutorecoverGaveUp.md)
