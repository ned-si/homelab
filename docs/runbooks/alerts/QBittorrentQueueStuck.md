# QBittorrentQueueStuck

`warning`, `action: review`: no notification, listed on the Homelab / Alerts dashboard. Rule: [`platform/kube-prometheus-stack/routes/arr-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/arr-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

For 12 hours, every run of the CronJob `theater/qbittorrent-cleanup` (every
10 minutes) saw qBittorrent's total download rate at 0 B/s while at least
one download that is not force-started waited in `queuedDL`. The cleanup
removes dead downloads that Sonarr, Radarr or LazyLibrarian track
([theater.md: Stale downloads](../../theater.md#stale-downloads)), so the
cause is one it does not handle: dead torrents it protects (private, forced,
tagged, uncategorised, `movies-editions`, `films-4k`) holding the slots,
the WAN down, `/data` full, or a stopped session. New films, episodes and
books do not arrive meanwhile.

## Confirm

```sh
q '{job="qbittorrent-cleanup", __name__=~"qbittorrent_download_speed_bytes|qbittorrent_downloads|qbittorrent_cleanup_protected"}'
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-cleanup --tail=20
```

Expected while it fires: `qbittorrent_download_speed_bytes` `0`,
`qbittorrent_downloads{state="queued"}` above 0, and the last run's summary
`stale <n>, struck <n>, removed <n> (...), protected <n> (<reason> <n>, ...)`.
A `no transfer: no strikes` line means nothing moved at all, upload
included.

## Fix

1. `no transfer: no strikes` in the log: check the WAN first
   (`curl -s -m 10 -o /dev/null -w '%{http_code}\n' https://example.com`
   from the Mac prints `200`). Down: it is the router's or the provider's;
   downloads resume on their own when it is back.
2. `/data` full (85 % rule of [theater.md](../../theater.md)):

   ```sh
   kubectl -n theater exec deploy/radarr -c radarr -- df -k /data
   ```

   qBittorrent stops writing when the share is full. Free space on the NAS
   pool, then the queue moves again.
3. Protected counts above 0 (`private`, `tagged`, `uncategorised`,
   `no-owner`): dead torrents the cleanup must not remove hold the slots.
   In the qBittorrent UI (`https://theater.lilalala.com/arr/qbittorrent`),
   filter Stalled and sort by Added on: remove the dead manual adds
   yourself, never a `private` torrent before its tracker's seeding rule is
   met.
4. Every started download at 0 B/s with peers listed and nothing else
   wrong: the session is stuck. On a weekday in the daytime, restart it:
   `kubectl -n theater rollout restart deploy/qbittorrent`.

## Resolved when

A cleanup run pushes a download rate above 0, or nothing is queued; the
alert clears at that push.

## Links

- [theater.md: Stale downloads](../../theater.md#stale-downloads)
- [arr-qbittorrent runbook](../arr-qbittorrent.md)
- [QBittorrentCleanupStale](QBittorrentCleanupStale.md)
