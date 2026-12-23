# NASSnapshotsPastExpiry

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/nas-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/nas-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

For a day, the last run of the CronJob `democratic-csi/nas-snapshot-janitor`
left snapshots older than 14 days on pool `homelab`. The janitor destroys
expired pre-change snapshots (`pre-<topic>-<yyyymmdd>`) by itself; what it
leaves is counted by `class`:

| `class` | Left because |
| --- | --- |
| `expired` | the backup gate blocked the run (a stale backup) or the NAS refused a delete |
| `held` | a ZFS hold keeps it |
| `cloned` | a clone depends on it (a restore in progress) |
| `unmanaged` | its name is outside `pre-<topic>-<yyyymmdd>`, so the janitor never deletes it |

Old snapshots hold deleted data and fill the pool slowly. The policy:
[backups.md: Pre-change snapshots](../../backups.md#pre-change-snapshots).

## Confirm

```sh
q 'nas_snapshot_janitor_snapshots'
kubectl -n democratic-csi logs -l app.kubernetes.io/name=nas-snapshot-janitor --tail=50
```

Expected while it fires: a non-`fresh` class above `0`, and the last run's
`done` line with the same counts; a blocked run also logs
`backups not fresh, nothing deleted` with the stale series, a refused
delete logs `delete refused` with the snapshot.

To list the snapshots themselves, in the TrueNAS UI: Datasets → Data
Protection → Manage Snapshots, sorted by date.

## Fix

1. `expired`, blocked by the gate: fix the stale backup the log names
   (its own alert, `BackupNotFresh` or `CNPGBaseBackupTooOld`, has the
   steps). The next run deletes.
2. `expired`, `delete refused`: read the status or answer in the log. A
   `422` usually means the snapshot gained a hold or a clone since the
   listing; the next run counts it as such.
3. `held`: release the hold once the snapshot is no longer needed
   (`POST /api/v2.0/pool/snapshot/release` `{"id": "<dataset>@<name>"}`,
   or the snapshot's Hold option in the UI), or accept it and leave the
   alert listed.
4. `cloned`: finish the restore and destroy the clone; the snapshot then
   expires.
5. `unmanaged`: delete it by its exact name, non-recursive (UI: Delete on
   that one snapshot, no "Recursive"), or, if it is a rollback point still
   needed, rename it into the convention
   (`POST /api/v2.0/pool/snapshot/rename`) so it expires.

Then run the janitor once:

```sh
kubectl -n democratic-csi create job --from=cronjob/nas-snapshot-janitor nas-snapshot-janitor-manual
kubectl -n democratic-csi logs -f job/nas-snapshot-janitor-manual
# expected: {"msg": "done", "deleted": <n>, "expired": 0, ...}
kubectl -n democratic-csi delete job nas-snapshot-janitor-manual
```

## Resolved when

`q 'nas_snapshot_janitor_snapshots{class!="fresh"}'` is `0` for every
class; the alert clears.

## Links

- [backups.md: Pre-change snapshots](../../backups.md#pre-change-snapshots)
- [NASSnapshotJanitorStale](NASSnapshotJanitorStale.md), [NASPoolNearlyFull](NASPoolNearlyFull.md)
