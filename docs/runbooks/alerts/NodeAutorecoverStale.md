# NodeAutorecoverStale

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/node-autorecover/rules.yaml`](../../../platform/node-autorecover/rules.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `system-upgrade/node-autorecover` (every 2 minutes) has not
finished a run for over an hour: no run pushed
`node_autorecover_last_run_timestamp_seconds` to the Pushgateway for 30
minutes, then 30 minutes of `for`. A node whose network freezes is not
power-cycled meanwhile; `HomelabNodeDown` pages for it as before.

It also fires while the off switch is on (`DRY_RUN: "1"`): a dry run pushes
nothing.

## Confirm

```sh
q 'time() - node_autorecover_last_run_timestamp_seconds{job="node-autorecover"}'
kubectl -n system-upgrade get cronjob node-autorecover
kubectl -n system-upgrade get jobs -l app.kubernetes.io/name=node-autorecover
kubectl -n system-upgrade logs -l app.kubernetes.io/name=node-autorecover --tail=20
```

Expected while it fires: an age over 1800 seconds (or nothing), and failed
Jobs, none, or `dry run` in the log.

## Fix

1. `dry run` in the log: the off switch is on. Turn it off when the work it
   was for is done ([node-autorecover.md](../node-autorecover.md#switch-it-off)).
2. Failed Jobs: the log names the error.
   - `ERROR GET /api/v1/...: HTTP 403`: the ClusterRole, Role or their
     bindings in `platform/node-autorecover/cronjob.yaml` changed.
   - `ERROR nodes missing from the API`: a node was deleted (a
     replacement). The runs stop until it is back, or `SLOTS` lists only the
     nodes that exist.
   - `WARNING push node-autorecover: ...`: the Pushgateway or its rules
     (`infrastructure/network-policies/80-backup-verify.yaml`, the
     NetworkPolicy in `platform/backup-verify/pushgateway.yaml`).
   - Timeouts: the egress allow-list
     `infrastructure/network-policies/86-node-autorecover.yaml`.
3. No Jobs: the CronJob is suspended or missing; it must be in
   `ci/active-cronjobs.txt` and synced.
4. A dry run now: [node-autorecover.md: Check it](../node-autorecover.md#check-it).

## Resolved when

A run pushes; the alert clears at that push.

## Links

- [node-autorecover.md](../node-autorecover.md)
- [NodeAutorecoverGaveUp](NodeAutorecoverGaveUp.md)
