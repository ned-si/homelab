# QBittorrentWatchdogStale

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/arr-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/arr-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `theater/qbittorrent-watchdog` (every 5 minutes) has not
finished a check for over an hour: no run pushed
`qbittorrent_watchdog_last_run_timestamp_seconds` to the Pushgateway in
`backup-verify` for 30 minutes, then 30 minutes of `for`. A download stall
is not restarted meanwhile; the liveness probe still restarts a qBittorrent
whose WebUI stops answering.

## Confirm

```sh
q 'time() - qbittorrent_watchdog_last_run_timestamp_seconds{job="qbittorrent-watchdog"}'
kubectl -n theater get cronjob qbittorrent-watchdog
kubectl -n theater get jobs | grep qbittorrent-watchdog
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-watchdog --tail=20
```

Expected while it fires: an age over 1800 seconds (or nothing), and failed
Jobs or none.

## Fix

1. Failed Jobs: the log names the error.
   - `ERROR GET /api/v1/namespaces/theater/pods: HTTP 403`: the Role or
     RoleBinding `qbittorrent-watchdog` is missing or changed.
   - `ERROR HTTP Error 403` from qBittorrent: the WebUI no longer lets pod
     addresses in without a login; `bypass_auth_subnet_whitelist` in
     `apps/theater/qbittorrent-private.yaml` must stay on.
   - A timeout to the Kubernetes API, qBittorrent or the Pushgateway
     (`WARNING push qbittorrent-watchdog: ...`): the network rules
     (`infrastructure/network-policies/10-theater.yaml`, policy
     `qbittorrent-watchdog`; `80-backup-verify.yaml`; the NetworkPolicy in
     `platform/backup-verify/pushgateway.yaml`).
2. No Jobs: the CronJob is suspended (`SUSPEND True`) or missing; it must be
   in `ci/active-cronjobs.txt` and synced.
3. Run a read-only check now:
   ```sh
   kubectl -n theater create job --from=cronjob/qbittorrent-watchdog qbittorrent-watchdog-manual --dry-run=client -o yaml \
     | yq '(.spec.template.spec.containers[0].env[] | select(.name == "DRY_RUN")).value = "1"' \
     | kubectl apply -f -
   kubectl -n theater wait --for=condition=complete --timeout=540s job/qbittorrent-watchdog-manual
   kubectl -n theater logs job/qbittorrent-watchdog-manual
   ```
   Expected: `sample 1/3: ...` lines and a verdict, no `ERROR`. Then
   `kubectl -n theater delete job qbittorrent-watchdog-manual`.

## Resolved when

A run pushes; the alert clears at that push.

## Links

- [theater.md: Download stalls](../../theater.md#download-stalls)
- [`apps/theater/qbittorrent-watchdog.yaml`](../../../apps/theater/qbittorrent-watchdog.yaml)
- [QBittorrentStallUnrecovered](QBittorrentStallUnrecovered.md)
