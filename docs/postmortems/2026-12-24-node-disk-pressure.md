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
| Kubelet image GC 75/70, `imageMinimumGCAge: 6h`, `serializeImagePulls: true`, rolled out node by node; uncordon cp-3 after its apply | prevent | PR #2997; its 6 h age caused the [evening recurrence](#follow-up-evening-recurrence) |
| `manga-ingest` on the cached Python image instead of calibre-web-automated | prevent | open |
| Preferred podAffinity for `paperless-canary` and `mealie-households` next to the pod that shares their image | prevent | open |
| Fewer kube-apiserver audit log backups (about 0.7 GB per control plane) | prevent | open |
| INFO rule on image GC churn (`increase(kubelet_image_garbage_collected_total[1h]) > 10` per node) | detect | open |
| `/var` or etcd off the eMMC, onto an NVMe per control plane | prevent | open |

## Follow-up: evening recurrence

### Summary

From 19:59Z the same day, cp-3 went into DiskPressure and the kubelet
evicted pods. The fix in #2997 had set `imageMinimumGCAge: 6h`. The kubelet
counts that age from the moment it first sees an image and keeps it in
memory only, so the #2997 apply, which restarted every kubelet between 14:27
and 14:39, made every image on every node unremovable until 20:28-20:40.
Neither image GC nor the eviction manager could free an image in that
window. A Home Assistant rollout pulled its 678 MB image onto cp-3, `/var`
reached 98%, and the eviction manager evicted the new Home Assistant pod and
`trivy-server-0`. Home Assistant was down for about 7 minutes.

| | |
| --- | --- |
| Start / end | `2026-12-24 19:59Z` / `20:25Z` (DiskPressure cleared); image GC on every node again from `20:40Z` |
| Detected by | `KubeNodeEviction` (info) and the red `home` probe, during the rollout of #3039 |
| Apps affected | `home`; `homelab` failed 2 samples at 20:32 |
| Budget spent | `home`: 15 failed samples, 19:59-20:06, about 7 minutes of the 216-minute monthly budget (3%) |
| Data lost | none |
| Trigger | the same incident; recorded here because the fix caused it |

### Impact

- Home Assistant was unavailable from 19:59 to 20:06. The replacement pod
  started on cp-2, where the image was present, and was Ready at 20:05:34.
  Home Assistant ran once throughout: the evicted copy on cp-3 never started
  its main container, and its volume detached before cp-2 attached it.
- evcc reported its grid power reading as outdated until 20:05:59.
- etcd on cp-3 had fsync stalls of 1-33 s during the pull, and Talos stopped
  cp-3's apiserver, controller-manager and scheduler three times. The API VIP
  was on cp-2, so the API stayed up.
- Two pods evicted on cp-3 at the first pressure (Home Assistant,
  `trivy-server-0`), one more at 20:20:31 (a trivy-operator scan pod).

### Timeline

| UTC | Event |
| --- | --- |
| 14:27-14:39 | #2997 applied; every kubelet restarts, so no image is removable until 20:28-20:40 |
| 15:40, 16:17 | `manga-ingest` (calibre-web-automated, 612 MB) and `mealie-households` (mealie, 384 MB) pull onto cp-3; `/var` 68% -> 78.7%, above the 75% GC start; every GC run from then on frees 0 bytes |
| 19:55:40 | #3039 merged; Home Assistant rollout |
| 19:58:06 | the new Home Assistant pod is scheduled on cp-3, which no longer has its image |
| 19:58:18-20:04:03 | image pull on cp-3 (678 MB, 5 min 45 s); eMMC 71-99% busy; etcd WAL fsync p99 2.9-8.2 s |
| 19:59:01 | eviction manager starts reclaiming; DiskPressure on cp-3 at 19:59:07 |
| 20:00-20:01 | cp-3 `/var` at 98% (28.5 of 28.9 GB) |
| 20:01:33-20:04:25 | image reclaim frees 0 bytes; the Home Assistant pod is evicted |
| 20:04:46 | `trivy-server-0` evicted, freeing its 2.0 GB vulnerability DB; it restarts on cp-2 |
| 20:05:34 | Home Assistant Ready on cp-2 |
| 20:09:52 | cp-3 DiskPressure clears |
| 20:15:53 | a trivy-operator scan Job for paperless-ngx (919 MB) starts on cp-3 |
| 20:15:57 | mitigation: cp-3 cordoned; the evicted Home Assistant pod deleted |
| 20:16:05 | etcd snapshot |
| 20:17-20:19 | 10 unused images whose digests `main` no longer references removed from cp-3 (1.55 GB freed) |
| 20:17-20:20 | the scan writes 2.3 GB at 15-17 MB/s into an emptyDir with no size limit; etcd fsync stalls of 1-7 s on cp-3 |
| 20:20:31 | the scan pod evicted; its Job deleted at 20:20:34; DiskPressure on cp-3 from 20:20:35 to 20:25:31 |
| 20:39:53 | cp-3 image GC runs for the first time since the restart; `/var` 75% -> 64% |
| 20:41:25 | cp-3 uncordoned, before the 30-minute cordon alert would page |
| 21:11 | #3040 merged: `imageMinimumGCAge: 15m`; rollout planned node by node in #3041 |

### Cause

Confirmed (kubelet logs and events, `talosctl` reads, Prometheus):

- `imageMinimumGCAge` counts from the kubelet's first sighting of an image,
  which it keeps in memory. A kubelet restart (a config apply, a reboot, an
  upgrade) resets it for every image on the node, old ones included. With
  6 h, the #2997 rollout switched image GC off on all four nodes for six
  hours.
- The eviction manager honours the same age. At the imagefs threshold
  (`imagefs.available<15%`, 4.33 GB; images and the node filesystem share
  the one `/var` partition) it could free no image and evicted pods. In the
  morning, the same signal on cp-2 with the 2 min default freed 1.2 GB of
  images and evicted nothing.
- The 75/70 thresholds were not the problem: cp-3 had 20 unused images
  (3.59 GB compressed) that GC was not allowed to remove.
- One pull was enough to cross the threshold: the Home Assistant pull raised
  `/var` by 5.7 GB while it ran, and cp-3 had 6.1 GB free.

Contributing:

- trivy-server keeps its 2.0 GB vulnerability DB in an emptyDir on the
  node's eMMC.
- trivy-operator scan Jobs download the image they scan into an emptyDir
  with no size limit and can land on a control plane.
- The image-heavy CronJobs from the morning's action items still pull onto
  the control planes.

Not proven:

- Why a pull takes 2-3 times its final size on disk while it runs. Talos
  keeps no compressed layers after the unpack; compressed blobs held until
  the unpack ends, plus XFS speculative preallocation, are the likely
  explanation.
- Why cp-2's GC, once allowed again, skipped seven images that look unused
  and still frees 0 bytes at 78%. It is below the eviction threshold.

### What went well

- Home Assistant ran once throughout; the rescheduled pod used the image
  already on cp-2.
- The kubelet evicted the scan pod and ended the second stall within five
  minutes; the cordon and the Job deletion kept a retried scan off cp-3,
  without a Talos change or a restart.
- etcd kept quorum, and the API stayed up because the VIP had moved off cp-3.

### What went badly

- The 6 h age was chosen without checking how the minimum age behaves
  across a kubelet restart; the apply itself started the six blind hours.
- Nothing showed that GC was blocked: every GC run on cp-3 freed 0 bytes
  for over four hours (from about 16:30 until 20:39), and no rule watches
  that.
- The image removal on cp-3 overlapped the first minute of the Trivy scan
  and may have added to that stall. Large deletes should wait until no other
  large writer is active on the node.

### Where we got lucky

- cp-3 stopped at 98%; the eviction freed 2.0 GB from trivy-server, which
  happened to hold the largest emptyDir.
- The Trivy scan started 4 seconds before the cordon. Had it landed on cp-2
  (77%), it would have pushed that node to the eviction threshold too.

### Action items

| Action | Type | Status |
| --- | --- | --- |
| `imageMinimumGCAge: 15m`, so a kubelet restart blinds GC for 15 minutes instead of 6 hours | prevent | PR #3040 (merged, not live) |
| Roll #3040 out node by node, each node cordoned for 15 minutes after its kubelet restart; no Talos apply or tuppr resume before it | prevent | #3041 |
| trivy-server's vulnerability DB on a PVC instead of an emptyDir | prevent | open |
| Trivy scan Jobs off the control planes, their `/tmp` with a size limit | prevent | open |
| INFO rule for blocked GC: `/var` above the GC high threshold for 30 minutes while `increase(kubelet_image_garbage_collected_total[30m]) == 0` | detect | open |
| Find why cp-2's GC skips images that look unused | detect | open |
| Frequent CronJob pods off the control planes | prevent | #2899 |
| `/var` or etcd off the eMMC, onto an NVMe per node | prevent | #738 |
