# 2026-12-24: Control planes stalled by image pulls on eMMC

## Summary

From 11:45Z, large image pulls on the control planes saturated each node's
single eMMC, which also holds etcd's WAL. etcd fsync went from about 10 ms to
3-8 s, the apiservers failed their probes, and the kubelet and Talos restarted
the control-plane pods on cp-3 and cp-2. The pulls kept coming back because
the kubelet image GC thresholds (70/60) sat below the nodes' in-use floor, so
the GC deleted every unused image every 5 minutes and CronJobs pulled them
again. Home Assistant was down for about 7 minutes; no pod was evicted.

| | |
| --- | --- |
| Start / end | `2026-12-24 11:45Z` / `13:07Z` |
| Detected by | control-plane pod restarts and failed probes during the day's merges |
| Apps affected | `home`; single failed samples on `blog`, `cook`, `nedsi`, `read`, `homelab` |
| Budget spent | `home`: 6 failed samples, 12:40-12:45 (under 3% of the monthly budget); the others one sample each |
| Data lost | none |
| Trigger | none of the [sre.md triggers](../sre.md#postmortems); written because the control planes restarted three times in one day |

## Impact

- Home Assistant was unavailable from about 12:37 to 12:44:38: a rollout
  moved it from cp-3 to cp-2, where its 678 MB image had been GC'd. evcc lost
  its grid power reading over the same window.
- The Kubernetes API answered 500 on `/readyz` on all three control planes
  at 12:43-12:44, and on cp-3 or cp-2 alone during the other stalls.
- Public probes: one failed sample each at 12:09 for `blog`, `cook`,
  `nedsi`, `read` and `homelab`. The blackbox exporter runs on cp-3, so some
  of these may be the prober stalling.
- No eviction. cp-2 hit `EvictionThresholdMet` at 12:40:51 (`/var` at 91%),
  and image GC freed 1.2 GB before any pod was evicted.

## Timeline

| UTC | Event |
| --- | --- |
| before 10:15 | cp-3 `/var` at 74-75%; image GC runs every 5 minutes |
| 11:42-11:47 | cp-3 pulls Keycloak 26.8.4 and Grafana 13.4.1; eMMC writes 2.4 GB in 5 minutes |
| 11:45-11:50 | cp-3 etcd WAL fsync p99 2.2 s; apiserver, controller-manager and scheduler restart at 11:49 |
| 12:07 | `manga-ingest` on cp-2 pulls calibre-web-automated (612 MB); etcd requests time out |
| 12:09 | cp-2 control-plane pods restart; single failed public probe samples |
| 12:37 | Home Assistant rollout; the new pod lands on cp-2 and pulls its image |
| 12:40-12:41 | cp-2 `/var` 63% -> 91%; `EvictionThresholdMet`; GC frees 1.2 GB, no eviction |
| 12:40-12:45 | cp-2 fsync p99 3.2-3.8 s; `/readyz` 500 on all three apiservers; `home` probe red |
| 12:44:38 | Home Assistant Ready |
| 13:00-13:02 | `paperless-canary` on cp-3 pulls paperless-ngx (919 MB, GC'd since its 07:00 run); fsync p99 4.4-8.2 s |
| 13:01:25 | Talos removes the cp-3 static pods and moves the API VIP `.11` to cp-1 |
| 13:04:25 | mitigated: cp-3 cordoned, so no new pods pull onto it |
| 13:07 | etcd snapshot; fsync p99 6 ms on cp-3, `/readyz` passes on all three, etcd 3/3 |

## Cause

Confirmed (Prometheus, `talosctl` reads, kubelet logs):

- Every node keeps etcd's WAL, container images, pod logs and emptyDirs on
  one 29 GB eMMC partition (`/var`). A pull of 0.5-0.9 GB compressed
  saturated it for 2-6 minutes (utilisation 58-99%), and etcd's fsync went to
  seconds. The apiserver's etcd checks failed and the kubelet killed it.
- [`talos/patches/kubelet-image-gc.yaml`](../../talos/patches/kubelet-image-gc.yaml)
  set `imageGCHighThresholdPercent: 70` and `imageGCLowThresholdPercent: 60`.
  The control planes' in-use floor is 61-70%, so the GC never reached its low
  mark and removed every unused image on each pass. In 24 h, cp-3 GC'd 41
  images and pulled 8 of 500 MB-1 GB.
- Image-heavy CronJobs re-pulled what the GC removed: `manga-ingest`
  (612 MB, twice an hour, a stdlib-only script), `paperless-canary` (919 MB,
  4 times a day), `mealie-households` (384 MB, hourly).
- `serializeImagePulls: false` let several pulls run on one node at once.

Contributing: the day's merges (Grafana, Keycloak, Loki, five Home Assistant
rollouts) added pulls; `/var/log/audit` holds 1.1 GB per control plane; cp-3
has the most worn eMMC of the control planes and held the API VIP until
13:01.

Not proven: cp-2's `/var` grew 8 GB in 60 s at 12:40 and was back within
3 minutes. The Home Assistant unpack explains part of it; XFS speculative
preallocation is the likely rest.

## What went well

- The kubelet freed space with image GC and evicted nothing.
- etcd kept quorum; every control-plane component recovered by itself.
- Cordoning one node stopped the stalls within 3 minutes, without a Talos
  change or a restart.

## What went badly

- No page pointed at the eMMC: image GC churn has no alert, and the cause
  was found from the control-plane restarts.
- The GC thresholds were set without checking them against the nodes'
  in-use floor.
- Per-pod ephemeral storage is not visible: cAdvisor exports no
  `container_fs_usage_bytes`.

## Where we got lucky

- The `/var` spike on cp-2 stopped at 91%; a little more would have evicted
  pods.
- The pending Talos upgrade was suspended, so no node rebooted and pulled
  its installer during the stalls.

## Action items

| Action | Type | Status |
| --- | --- | --- |
| Kubelet image GC 75/70, `imageMinimumGCAge: 6h`, `serializeImagePulls: true`, rolled out node by node; uncordon cp-3 after its apply | prevent | PR #2997 |
| `manga-ingest` on the cached Python image instead of calibre-web-automated | prevent | open |
| Preferred podAffinity for `paperless-canary` and `mealie-households` next to the pod that shares their image | prevent | open |
| Fewer kube-apiserver audit log backups (about 0.7 GB per control plane) | prevent | open |
| INFO rule on image GC churn (`increase(kubelet_image_garbage_collected_total[1h]) > 10` per node) | detect | open |
| `/var` or etcd off the eMMC, onto an NVMe per control plane | prevent | open |
