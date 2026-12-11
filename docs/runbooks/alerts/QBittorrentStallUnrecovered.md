# QBittorrentStallUnrecovered

`warning`, `action: human`: notifies ntfy outside quiet hours. Rule: [`platform/kube-prometheus-stack/routes/arr-alerts.yaml`](../../../platform/kube-prometheus-stack/routes/arr-alerts.yaml).
Shell: [Before you start](README.md#before-you-start).

## What it means

The CronJob `theater/qbittorrent-watchdog` (every 5 minutes) has found
qBittorrent's downloads stalled at every check for an hour: at least 3
downloads with 10 or more seeds in their swarm, active within 2 hours,
should move and under 2 MiB/s arrives in both 2-minute intervals of a check.
Such a check restarts qBittorrent, at most twice an hour; the 15 minutes
after a restart count as stalled until a check says otherwise. So either
the restarts did not bring the downloads back, the budget is spent (`no
restart: 2 in the last hour already`: a stall each time, or a session that
is healthy but under 2 MiB/s), or the restart itself fails.

## Confirm

```sh
q 'qbittorrent_watchdog_stalled{job="qbittorrent-watchdog"}'
q 'time() - qbittorrent_watchdog_restart_timestamp_seconds{job="qbittorrent-watchdog"}'
kubectl -n theater get pods -l app.kubernetes.io/name=qbittorrent
kubectl -n theater logs -l app.kubernetes.io/name=qbittorrent-watchdog --tail=20
```

Expected while it fires: `1`, a restart under an hour ago, and the
watchdog's `sample <n>/3: stalled, <k> of <n> downloads with a seed, <x> MiB/s`
lines. `ERROR restart: ...` means the restart is what fails. The
`threads over 3 s` line before each restart names the busiest threads: one
at ~100 % is the stall of 2026-12-11.

## Fix

1. `ERROR restart: PATCH ...: HTTP 403`: the Role `qbittorrent-watchdog`
   (`apps/theater/qbittorrent-watchdog.yaml`) no longer allows the patch;
   restore it. A timeout points at the network rule `qbittorrent-watchdog`
   in `infrastructure/network-policies/10-theater.yaml`.
2. The restarts happen but the stall stays:
   - The WAN: a browser on the LAN, or `q 'outside_probe_up'` (the
     outside probe reaches the public names). Nothing to do in qBittorrent
     while it is down.
   - The share: `kubectl -n theater exec deploy/qbittorrent -- df -h /data/torrents`
     answers within seconds and is under 85 % full.
   - Slow but healthy: the qBittorrent WebUI shows downloads moving at
     their swarm's speed (few or slow seeds). Nothing is broken; the alert
     clears at the next check above 2 MiB/s.
   - qBittorrent itself: one thread at 100 % of a core with no disk or
     network traffic is the stall of 2026-12-11
     ([theater.md: Download stalls](../../theater.md#download-stalls)).
     Stop the private-seed and cleanup CronJobs only if they fail too; a
     downgrade or another libtorrent build is a pull request.
3. Restart by hand once the cause is gone:
   `kubectl -n theater rollout restart deploy/qbittorrent`.

## Resolved when

A watchdog check finds downloads flowing (or none to judge) and pushes
`qbittorrent_watchdog_stalled 0`; the alert clears at that push.

## Links

- [theater.md: Download stalls](../../theater.md#download-stalls)
- [`apps/theater/qbittorrent-watchdog.yaml`](../../../apps/theater/qbittorrent-watchdog.yaml)
- [QBittorrentWatchdogStale](QBittorrentWatchdogStale.md)
