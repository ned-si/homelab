# QBittorrentCleanupStale

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/arr-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/arr-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `theater/qbittorrent-cleanup` (every 10 minutes) has not
completed a run for over 90 minutes: no run that exited 0 pushed
`qbittorrent_cleanup_last_success_timestamp_seconds` to the Pushgateway in
`backup-verify` for an hour, then 30 minutes of `for`. Dead downloads are
not removed meanwhile, and
[QBittorrentQueueStuck](QBittorrentQueueStuck.md) reads figures that may
be old.

## Confirm

```sh
q 'time() - qbittorrent_cleanup_last_success_timestamp_seconds{job="qbittorrent-cleanup"}'
q 'time() - push_time_seconds{job="qbittorrent-cleanup"}'
kubectl -n theater get cronjob qbittorrent-cleanup
kubectl -n theater get jobs | grep qbittorrent-cleanup
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-cleanup --tail=20
```

Expected while it fires: a success age over 3600 seconds (or nothing), and
failed Jobs or none. A
push age under 600 means runs still push but fail; a larger one, or none,
means no run reaches the push.

## Fix

1. Failed Jobs: the log names the error.
   - `ERROR qBittorrent unreachable` or `login failed`: qBittorrent is down
     or its WebUI login changed ([arr-qbittorrent runbook](../arr-qbittorrent.md)).
   - `ERROR <owner>: ...`: Sonarr, Radarr or LazyLibrarian did not answer;
     check that app.
   - `ERROR <owner>: <setting> is off: nothing removed for it`, or
     `... no blocked-import action for it` or `... no import for it`: turn
     the setting back on or restore the profile
     ([theater.md: Stale downloads](../../theater.md#stale-downloads),
     [Blocked imports](../../theater.md#blocked-imports)).
   - `ERROR <owner>: ... <downloadId>`, or `import ... <downloadId> <owner>`,
     the same download in every run: the import pass fails on it (a scan,
     an import or a removal). Tag its torrent in qBittorrent (any tag) to
     take it out of the pass, then handle it as in
     [QBittorrentImportReview](QBittorrentImportReview.md).
   - `WARNING push qbittorrent-cleanup: ...`: the Pushgateway refused or
     did not answer. `kubectl -n backup-verify get pods -l app.kubernetes.io/name=pushgateway`
     shows it Running; a timeout points at the network rules
     (`infrastructure/network-policies/10-theater.yaml`, policy
     `qbittorrent-cleanup`; `80-backup-verify.yaml`; the NetworkPolicy in
     `platform/backup-verify/pushgateway.yaml`).
2. No Jobs: the CronJob is suspended (`SUSPEND True`) or missing; it must be
   in `ci/active-cronjobs.txt` and synced.
3. Run it now, which adds one strike early:

   ```sh
   kubectl -n theater create job --from=cronjob/qbittorrent-cleanup qbittorrent-cleanup-manual
   kubectl -n theater wait --for=condition=complete --timeout=300s job/qbittorrent-cleanup-manual
   kubectl -n theater logs job/qbittorrent-cleanup-manual
   ```

   Expected: the summary lines `stale <n>, struck <n>, removed <n> (...)`
   and `imports...: blocked <n>, ...`, and no `ERROR`. Then `kubectl -n theater delete job qbittorrent-cleanup-manual`.

## Resolved when

A run exits 0; the alert clears at that push.

## Links

- [theater.md: Stale downloads](../../theater.md#stale-downloads)
- [`apps/theater/qbittorrent-cleanup.yaml`](../../../apps/theater/qbittorrent-cleanup.yaml)
