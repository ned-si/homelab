# CNPGRestoreTestMissing

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/backup-verify/alerts.yaml`](../../../platform/backup-verify/alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CNPG cluster `namespace/cluster` has been seen for 8 days or more, and
Prometheus has no `postgres` restore test result for it in 9 days: the
weekly `backup-verify-postgres` run skips it, or its result never reaches
the Pushgateway. Its backups are untested, not known bad.
`BackupVerifyStale` cannot see this case: it needs a first result.

## Confirm

```sh
grep -n '<cluster>' platform/backup-verify/scripts/postgres-targets.txt
q 'max by (target) (max_over_time(backup_verify_last_run_timestamp_seconds{check="postgres"}[9d]))'
kubectl -n backup-verify get cronjobs,jobs
```

Expected while it fires: no line for the cluster, or a line but no
`target="<cluster>"` in the query. When the query returns nothing at all,
`BackupVerifyMissing` fires too: no postgres result reaches Prometheus,
follow [BackupVerifyMissing](BackupVerifyMissing.md) first.

## Fix

1. Not a target: add `<namespace> <cluster>` to
   `platform/backup-verify/scripts/postgres-targets.txt`, and the Cluster and
   `<cluster>-app` Secret names to the two `resourceNames` lists of the Role
   `backup-verify-source` in its namespace in
   `platform/backup-verify/rbac.yaml` (a new namespace gets its own Role and
   RoleBinding). Merge, then run the test now, as in
   [BackupVerifyStale](BackupVerifyStale.md#fix), with
   `cronjob/backup-verify-postgres`.
2. A target, but no result: read the last Job's log for the cluster
   (`kubectl -n backup-verify logs job/<job> --all-containers | grep '<cluster>'`).
   An `ERROR: push of postgres/<cluster>` line is the Pushgateway
   ([BackupVerifyMissing](BackupVerifyMissing.md#fix)); no line at all means
   the Job stopped before it reached the cluster (`kubectl -n backup-verify
   describe job <job>`). A test that runs and fails pushes a result and pages
   `BackupVerifyFailed` instead.
3. A cluster being removed: nothing to do, the alert clears 24 hours after
   its last scrape.

## Resolved when

A `PASS <cluster>` line in the Job log, and the alert clears within the hour.

## Links

- [backups.md: Verification](../../backups.md#verification)
- [backups.md: When a restore test fails](../../backups.md#when-a-restore-test-fails)
