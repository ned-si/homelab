# NASSnapshotJanitorStale

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/nas-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/nas-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `democratic-csi/nas-snapshot-janitor` runs daily at 09:00 UTC
and pushes `nas_snapshot_janitor_last_run_timestamp_seconds` to the
Pushgateway. For a day, its last push has been over 2 days old, or none is
recorded in 3 days. Expired pre-change snapshots stay on the NAS until it
runs again, and [NASSnapshotsPastExpiry](NASSnapshotsPastExpiry.md) cannot
fire. The policy: [backups.md: Pre-change snapshots](../../backups.md#pre-change-snapshots).

## Confirm

```sh
q 'time() - nas_snapshot_janitor_last_run_timestamp_seconds'
kubectl -n democratic-csi get cronjob nas-snapshot-janitor
kubectl -n democratic-csi get jobs -l app.kubernetes.io/name=nas-snapshot-janitor
kubectl -n democratic-csi logs -l app.kubernetes.io/name=nas-snapshot-janitor --tail=50
```

Expected while it fires: an age over `172800` (or no result), and either
`SUSPEND True`, no recent Job, or `error` lines in the log.

## Fix

1. `SUSPEND True`: the CronJob was suspended by hand. Argo CD's automated
   sync restores `suspend: false`; check the `truenas-exporter` Application
   is Synced.
2. The run fails (the chart's `KubeJobFailed` lists it):
   - `api key rejected`: the key in the democratic-csi Secret was rotated or
     revoked; [NASExporterFailing](NASExporterFailing.md) fires too and has
     the fix.
   - `prometheus query failed` or `push failed` with a timeout or a refused
     connection: a network policy blocks it. The janitor's egress is the
     CiliumNetworkPolicy `nas-snapshot-janitor` in
     `platform/truenas-exporter/snapshot-janitor.yaml`; Prometheus and the
     Pushgateway admit it in
     `infrastructure/network-policies/88-monitoring.yaml` (CNP
     `prometheus`), `infrastructure/network-policies/80-backup-verify.yaml`
     (CNP `pushgateway`) and `platform/backup-verify/pushgateway.yaml`
     (NetworkPolicy `pushgateway`).
   - `unexpected answer`: the NAS API answer changed shape, or a snapshot
     has no readable `creation`. Open an issue for the janitor with the log
     line.
3. No Job at all and not suspended: `kubectl -n democratic-csi describe
   cronjob nas-snapshot-janitor` for missed-schedule events.

Then run the janitor once:

```sh
kubectl -n democratic-csi create job --from=cronjob/nas-snapshot-janitor nas-snapshot-janitor-manual
kubectl -n democratic-csi logs -f job/nas-snapshot-janitor-manual
# expected: {"msg": "done", "level": "info", ...}
kubectl -n democratic-csi delete job nas-snapshot-janitor-manual
```

## Resolved when

`q 'time() - nas_snapshot_janitor_last_run_timestamp_seconds'` is under
`172800`; the alert clears.

## Links

- [backups.md: Pre-change snapshots](../../backups.md#pre-change-snapshots)
- [NASSnapshotsPastExpiry](NASSnapshotsPastExpiry.md)
