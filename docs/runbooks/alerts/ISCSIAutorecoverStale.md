# ISCSIAutorecoverStale

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/iscsi-autorecover/rules.yaml`](../../../platform/iscsi-autorecover/rules.yaml).

Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `system-upgrade/iscsi-autorecover` (every 5 minutes) has not
finished a run for over 30 minutes: no run pushed
`iscsi_autorecover_last_run_timestamp_seconds` to the Pushgateway. Pods
whose iSCSI mount dies are not recreated meanwhile.

It also fires while the off switch is on (`DRY_RUN: "1"`): a dry run pushes
nothing.

## Confirm

```sh
q 'time() - iscsi_autorecover_last_run_timestamp_seconds{job="iscsi-autorecover"}'
kubectl -n system-upgrade get cronjob iscsi-autorecover
kubectl -n system-upgrade get jobs -l app.kubernetes.io/name=iscsi-autorecover
kubectl -n system-upgrade logs -l app.kubernetes.io/name=iscsi-autorecover --tail=20
```

Expected while it fires: an age over 1800 seconds (or nothing), and failed
Jobs, none, or `dry run` in the log.

## Fix

1. `dry run` in the log: the off switch is on. Turn it off when the work it
   was for is done ([iscsi-autorecover.md](../iscsi-autorecover.md#switch-it-off)).
2. Failed Jobs: the log names the error.
   - `ERROR GET /api/v1/...: HTTP 403`: the ClusterRole, Role or their
     bindings in `platform/iscsi-autorecover/cronjob.yaml` changed.
   - `ERROR PUT .../iscsi-autorecover-state: HTTP 409`: two writers; the
     next run reads the state again.
   - `WARNING push iscsi-autorecover: ...`: the Pushgateway or its rules
     (`infrastructure/network-policies/80-backup-verify.yaml`, the
     NetworkPolicy in `platform/backup-verify/pushgateway.yaml`).
   - Timeouts: the egress allow-list
     `infrastructure/network-policies/86-iscsi-autorecover.yaml`.
   - `DeadlineExceeded`: a run with many recreates went past 25 minutes;
     the next run carries on.
3. No Jobs: the CronJob is suspended or missing; it must be in
   `ci/active-cronjobs.txt` and synced.
4. A dry run now: [iscsi-autorecover.md: Check it](../iscsi-autorecover.md#check-it).

## Resolved when

A run pushes; the alert clears at that push.

## Links

- [iscsi-autorecover.md](../iscsi-autorecover.md)
- [ISCSIAutorecoverGaveUp](ISCSIAutorecoverGaveUp.md)
