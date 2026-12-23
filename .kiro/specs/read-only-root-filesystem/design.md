# Design: read-only-root-filesystem

## Overview

Ten application containers get `readOnlyRootFilesystem: true` and a
disk-backed `emptyDir` for each path they write outside their volumes.
The paths come from the containers' own writable layers, read on the
nodes with `talosctl`, and are confirmed by starting the pinned image
read-only with Docker on the operator's Mac. A new check `ro-rootfs` in the
repo-policy rule `pod-hardening` lists every application container that
is still writable, with its reason, and fails CI on a regression. Once
the ten have run read-only for 7 days, `require-ro-rootfs` moves to Deny
through the existing gate, with a `PolicyException` for each workload
that stays writable.

Technology, locked by this design: Kubernetes `emptyDir` volumes and the
container `securityContext`, rendered by Kustomize into `deploy/` (Helm
values for Immich); the repo-policy rule in `scripts/ci/repo_policy.py`
with pytest; a bash script over `kubectl` and `talosctl`, tested with
fakes like `tests/bash/test_kyverno_deny_readiness.sh`; Kyverno
`ValidatingPolicy` and `PolicyException`; `scripts/kyverno-deny-readiness.sh`
as the Deny gate.

## Inventory

What a container writes outside its volumes is in its writable layer:
the overlay upper directory on the node. `scripts/ro-rootfs-inventory.sh
<namespace>/<pod>/<container>` reads it without touching the pod:

1. `kubectl get pod -o json`: the node, the container's ID, and that the
   container is running; `kubectl get node`: the node's InternalIP.
2. `talosctl -n <ip> read /run/containerd/io.containerd.runtime.v2.task/k8s.io/<id>/init.pid`:
   the container's first process.
3. `talosctl -n <ip> read /proc/<pid>/mountinfo`: the root mount's
   `upperdir=` and `lowerdir=` layers and every mount point of the
   container. A root mounted `ro` means the container is already
   read-only: exit 1.
4. `talosctl -n <ip> ls -l -r <upperdir>`: every entry with its size.
5. Drop the mount points and the empty directories the runtime created to
   hold them (`/etc/hosts`, `/etc/hostname`, `/etc/resolv.conf`,
   `/run/secrets/kubernetes.io`, each volume's mount path), keep overlay
   whiteouts as `deleted` (a deletion is a write too), and print
   `<path> <bytes>` with a total per top-level directory.
6. For every directory printed in step 5, `talosctl -n <ip> ls -l -r
   <lowerdir>/<path>` over each lower layer: the image's own files at
   that path, printed as `image <path> <bytes>` (none means the app
   created the directory). These are the files a scratch volume at that
   path would hide, the evidence for Requirement 3.3.

Every call is a read; the script lists names and sizes and never reads a
file's content. It is the same evidence `docker diff` gives locally, from
the container as it runs in production, after hours of real use rather
than a first start.

The run of 2026-12-23 (by hand, with the commands above) on the 19
failing containers, kubelet and volume mount points left out:

| Container | Writes outside its volumes |
| --- | --- |
| `immich/valkey` | `/data/dump.rdb` (180 kB) |
| `paperless/valkey` | `/data/dump.rdb` (1 kB) |
| `mealie/mealie` | nothing |
| `syncthing/syncthing` | nothing |
| `keycloak/keycloak` | `/opt/keycloak/lib` (176 MB, the start-time build), `/opt/keycloak/data` (0.8 MB: `tmp/kc-gzip-cache`, `transaction-logs`), `/tmp` (`hsperfdata_keycloak`, `uploads`, `vertx-cache`) |
| `paperless/paperless` | `/run` (s6 service and state files, about 30 kB; the image ships only an empty `/run/adduser` and an empty `/run/lock`), `/tmp` (`paperless/`, `pymp-*`) |
| `books/audiobookshelf` | `/app/client-react/.next/cache` (an empty directory it created) |
| `immich/immich-server` (`main`) | `/tmp`; empty directories `/cache`, `/config`, `/data` |
| `immich/immich-machine-learning` (`main`) | `/tmp` |
| `theater/jellyfin` | `/jellyfin/Dictionaries` (empty, created by the app: the image does not ship it), `/root/.aspnet/DataProtection-Keys` (one key, 1 kB), `/var/cache/fontconfig` (243 kB; the image ships three `*-le64.cache-9` files there, which Jellyfin's font cache rebuilds), `/tmp/jellyfin`, `/var/tmp` |
| `theater/{bazarr,lidarr,prowlarr,qbittorrent,radarr,sonarr}` (hotio) | `/etc/passwd`, `/etc/group`, `/etc/shadow`, `/etc/s6-overlay/...`, `/run`, `/tmp`, `/var/tmp` |
| `theater/lazylibrarian` (LinuxServer) | `/etc/passwd`, `/etc/group`, `/etc/shadow`, `/etc/s6-overlay/...`, `/app`, `/defaults`, `/run`, `/tmp` |
| `books/calibre-web` (Calibre-Web Automated) | `/etc/passwd`, `/etc/group`, `/etc/shadow`, `/etc/localtime`, `/etc/timezone`, `/etc/ImageMagick-6/policy.xml`, files under `/app/calibre-web-automated`, `/root/.config` |
| `theater/plex` (`plexinc/pms-docker`) | `/.firstRunComplete`, `/etc/cont-init.d/*`, `/etc/services.d/plex`, `/tmp`, `/var/tmp` |

Each task re-runs the script before it switches a container (the
inventory may have changed with an image update) and puts the output in
its PR body.

The local check runs on the operator's Mac (Docker 29.10.2, arm64, so
the same image variant as the nodes) and reproduces the container's
`securityContext` and its `emptyDir`s:

```sh
docker run --rm --read-only --user <uid>:<gid> \
  --cap-drop ALL [--cap-add <each capabilities.add of the pod>] \
  --security-opt no-new-privileges \
  --tmpfs /tmp:rw,exec,mode=0777 --tmpfs <path>:rw,exec,mode=0777 ... \
  -e <non-secret env> ... <image>@<digest>
```

A plain `--tmpfs <path>` is not enough: it gives a sticky 1777
directory mounted `noexec`, while an `emptyDir` is a root-owned 0777
directory without the sticky bit, executable, on disk. The difference
decides whether an s6 image boots under a non-root uid (Paperless,
[Per container](#per-container)). The run is watched until the app has
gone past the start steps that write. A start that later fails on a
missing database or Secret is expected; a `Read-only file system` line
names a path the inventory missed.

Keycloak's seeded, read-only lib needs a Docker volume, because a tmpfs
cannot be filled and then mounted read-only. A new named volume is
root-owned 0755, so step 1 gives it the `emptyDir` mode first; every
later run uses `--read-only` and the flags above:

1. `docker volume create kc-lib`, then `docker run --rm --user 0:0 -v
   kc-lib:/v --entrypoint chmod <image>@<digest> 0777 /v`.
2. The seed: `-v kc-lib:/seed`, entrypoint `cp`, arguments `-R
   /opt/keycloak/lib/. /seed/`. It also shows that the image has `cp`.
3. The build: `-v kc-lib:/opt/keycloak/lib`, tmpfs at
   `/opt/keycloak/data` and `/tmp`, the build options only, `build`.
4. The start: `-v kc-lib:/opt/keycloak/lib:ro`, the same tmpfs mounts,
   `start --optimized` with the start options (the start fails later on
   the missing database, which is expected), then `docker volume rm
   kc-lib`.

Rejected:

- `find /` or `grep -r` in the live pods: Tetragon pages on it, and the
  run conventions forbid it.
- Trying read-only in the cluster and reading the errors: each failed try
  is an outage of a `Recreate` app.
- Only a local start with empty volumes: the first-run path differs from
  the steady state (the same reason the per-app hardening rejected it for
  non-root, [architecture.md](../../../docs/architecture.md#workload-hardening)),
  and it misses what the app writes after hours of use.
- The `preprod` kind boot for every app: it takes only stateless
  workloads without Secrets (`ci/kind-workloads.txt`). It does boot both
  Valkeys, so their task is checked there too.

## Scratch volumes

Each path gets an `emptyDir` with `sizeLimit` and no `medium`, mounted at
that path. Every in-scope container also gets one at `/tmp`, written or
not in the inventory: it is where any library puts a temporary file, and
an inventory taken on a quiet day may not show it.

- Disk-backed: the writable layer is on the node's eMMC today, so the
  medium does not change. Memory-backed (`medium: Memory`) was rejected:
  its use counts against the container's memory limit, so a large
  Paperless OCR run or the Keycloak build would OOM-kill the container
  instead of using disk.
- `sizeLimit`: four times the inventory, rounded up to a power of two in
  MiB, at least 64Mi. The writable layer has no bound today; a scratch
  volume over its limit gets the Pod evicted, which is a restart of a
  Recreate app rather than a full `/var` on a 29 GB eMMC node. No limit
  was rejected for that reason.
- Same lifetime as the writable layer: kept across container restarts,
  lost when the Pod is deleted. Nothing that survives a Pod today is lost.
- One rule for the paths, 64Mi unless the row below says otherwise:
  for each written path, the volume goes at the highest directory on
  that path that holds no image file, because the image does not ship
  it (`/root/.aspnet`, `/jellyfin/Dictionaries`,
  `/app/client-react/.next/cache`, Immich's `/cache`, `/config`,
  `/data`) or ships it empty (`/tmp`, `/var/tmp`, Valkey's `/data`,
  `/opt/keycloak/data`). The parent of each holds image files (the
  Jellyfin image's `/root` has `.bashrc` and `.profile`, read on cp-1),
  so the volume would hide them one level up. Paths under one such
  directory share its volume.
- A volume is never mounted over an image directory that holds files
  (it would hide them), with three exceptions placed where their row
  says, outside the rule above: Keycloak's lib, seeded
  below; Jellyfin's `/var/cache/fontconfig`, a font cache that
  fontconfig rebuilds when it finds none; Paperless's `/run`, whose
  image content (an empty `/run/adduser`, an empty `/run/lock`) is
  runtime state the s6 init recreates. Step 6 of the inventory lists
  what each mount hides, and the task's PR body carries that list.

## Per container

| Container | Change | Size override |
| --- | --- | --- |
| `immich/valkey`, `paperless/valkey` | `/data`, `/tmp` | `/data` 256Mi: the RDB holds the job queues, which grow during an Immich import backlog, and Valkey has no memory limit to bound it |
| `mealie/mealie` | `/tmp` | |
| `syncthing/syncthing` | `/tmp` | |
| `keycloak/keycloak` | see [Keycloak](#keycloak) | `kc-lib` 1Gi |
| `paperless/paperless` | `/run`, `/tmp`; env `S6_YES_I_WANT_A_WORLD_WRITABLE_RUN_BECAUSE_KUBERNETES=1` | `/tmp` 2Gi: Paperless's scratch directory (`/tmp/paperless`) holds the pages of a document while it is OCR'd, far above what a quiet day shows |
| `books/audiobookshelf` | `/app/client-react/.next/cache`, `/tmp` | |
| `immich/immich-server` | `/tmp`, `/cache`, `/config`, `/data` | |
| `immich/immich-machine-learning` | `/tmp` | |
| `theater/jellyfin` | `/tmp`, `/var/tmp`, `/var/cache/fontconfig`, `/root/.aspnet`, `/jellyfin/Dictionaries` | |

Paperless runs s6-overlay v3 as uid 1000. An `emptyDir` at `/run` is
owned by uid 0 with mode 0777 and no sticky bit, and the s6-overlay
preinit refuses to boot on such a `/run` under a non-root uid unless
`S6_YES_I_WANT_A_WORLD_WRITABLE_RUN_BECAUSE_KUBERNETES` is non-zero. The
s6-overlay README documents the variable for exactly this case; s6 then
boots and logs a warning that `/run` belongs to uid 0, is world-writable
and that it was instructed to accept it. The `/run` volume is private to
the container, so "world-writable" reaches only its own processes.
Rejected: `fsGroup` on the pod, which does not make the directory sticky
and changes the group of every file on the Paperless claims.

Immich's two containers change through `apps/immich/values.yaml` (the
chart's `persistence` and `securityContext`); the others through their
manifests under `apps/` and `platform/keycloak/`. Nothing touches
`immich-data` or any other claim. Jellyfin's ASP.NET data-protection key
is lost with every Pod today and stays so: it moves from the writable
layer to a scratch volume with the same lifetime.

## Keycloak

`kc.sh start` without `--optimized` rebuilds Keycloak at every start,
because the Deployment sets build options (for example `KC_DB`,
`KC_CACHE`, `KC_HEALTH_ENABLED`, `KC_METRICS_ENABLED`, `KC_FEATURES`,
`KC_FEATURES_DISABLED`, and possibly `KC_EVENT_METRICS_USER_ENABLED`);
the build rewrites `/opt/keycloak/lib` (176 MB in the inventory). The
Deployment becomes:

- Volume `kc-lib` (`emptyDir`, 1Gi), `kc-data` (`/opt/keycloak/data`,
  64Mi), `tmp` (`/tmp`, 64Mi).
- Init container `kc-seed` (the same image and digest, read-only root):
  `command: ["cp", "-R", "/opt/keycloak/lib/.", "/seed/"]` with `kc-lib`
  at `/seed`. Without preserve flags, `cp` leaves the mode and times of
  the existing `/seed` alone, and the files land owned by 1000:0, which
  `kc-build` (the same uid) can rewrite; `kc.sh build` does not read jar
  times.
- Init container `kc-build` (the same image, read-only root): `kc.sh
  build` with `kc-lib` at `/opt/keycloak/lib`, `kc-data` and `tmp`
  mounted, and only the build options in its environment (no database
  URL, no admin credentials).
- Container `keycloak`: `kc.sh start --optimized`, `kc-lib` mounted
  `readOnly: true`, `kc-data` and `tmp` writable, the same environment as
  today. Its probes and resources do not change; it starts faster, as
  the build now runs before it.

The task lists the build options from `kc.sh show-config` or Keycloak's
configuration reference at the pinned version (26.8.4), and the local
Docker run ([Inventory](#inventory)) checks that `start --optimized`
raises no "build-time option changed" warning and starts with the lib
read-only.

Every image update repeats the build in `kc-build`, as long as all three
containers move together. The Renovate digest manager in
`.github/renovate.json5` matches only an `image:` line right after a
`# renovate: datasource=docker depName=...` comment, so each of the three
`image:` lines (`kc-seed`, `kc-build`, `keycloak`) carries the same
`# renovate: datasource=docker depName=quay.io/keycloak/keycloak` comment
and the same `tag@digest`. Renovate puts updates of one dependency in one
file into one branch, so a bump moves all three. An unannotated init
image would stay on the old version, and `start --optimized` would run
the new server against a lib built by the old one.

Rejected:

- An own optimized image (`FROM quay.io/keycloak/keycloak` plus `kc.sh
  build`), as Keycloak's documentation recommends: a new image pipeline
  with signing and the smoke-after-image chain, and a second PR for every
  Keycloak release, for the login of every app.
- An `emptyDir` over `/opt/keycloak/lib` without the seed: it hides the
  jars the build reads.
- `cp -a` for the seed: as uid 1000 without capabilities it cannot set
  the times of the root-owned `emptyDir` itself, and GNU cp then exits 1
  (`preserving times for '/seed/.': Operation not permitted`, reproduced
  with `ubuntu:24.04` and a root-owned 0777 tmpfs), so the init container
  fails and Keycloak stays down.
- `cp -a /opt/keycloak/lib /seed/` into a new `/seed/lib`, mounted with
  `subPath: lib`: it works, but adds a `subPath` to three mounts for no
  gain.
- Leaving Keycloak writable: it is the login of every app, the most
  valuable container to protect.

## Root-profile s6 images

The nine containers that rewrite `/etc` keep a writable root. Their s6
start scripts map `PUID` and `PGID` with `usermod` and `groupmod` as root,
which writes `/etc/passwd`, `/etc/group` and `/etc/shadow`; Calibre-Web
Automated and LazyLibrarian also write under `/app`, and `pms-docker`
writes its own init scripts under `/etc`. Each keeps its `ro-rootfs` line,
reason "root profile: the s6 init rewrites /etc/passwd, /etc/group and
/etc/shadow (#<follow-up>)", and gets a `PolicyException` before the Deny
move. The follow-up issue (opened in task 1, `type/task`, `area/security`,
`blocked` on #1407) takes each one read-only once it runs non-root and a
new inventory shows it writes only scratch paths.

Rejected: an `emptyDir` over `/etc` seeded from the image (it makes
`/etc/passwd` and `/etc/shadow` writable, what a read-only root is there
to prevent); LinuxServer's documented read-only mode (it ignores `PUID`,
runs the app as uid 911 and gives `/config` to that uid, so the config
volume and the files on the media share change owner).

## The ro-rootfs check

`HARDENING_CHECKS` in `scripts/ci/repo_policy.py` gains `ro-rootfs`. In
`APP_NAMESPACES`, for every init and app container of every rendered pod
template, `securityContext.readOnlyRootFilesystem` not `true` is a gap
`readOnlyRootFilesystem is not true`. The existing machinery does the
rest: a gap without a line fails, a line without a gap fails, lines are
`<namespace>/<kind>/<name>/<container> ro-rootfs <reason>`. The rule's
docstring and the header of `ci/pod-hardening-gaps.txt` name the new
check. Today's render has exactly the 19 containers of the inventory
(17 in `deploy/`, the two Immich containers in the Helm render); every
other container of the application namespaces, init containers and
CronJobs included, already sets it.

Rejected: a separate rule (the gap file and its ratchet already exist);
enforcing it only through Kyverno in CI (`BLOCKING`), which cannot carry
a reason per container and would block before the ten are done.

The check does not require a `sizeLimit`: ten existing `emptyDir`s in the
application namespaces have none (the `presync-backup` Jobs, `evcc`,
`seerr`, `keycloak-realm-settings`). Task 1 opens an issue for them; each
volume this spec adds sets one, read in its PR.

## Exceptions and Deny

`require-ro-rootfs` matches Pods, and its autogen variant matches
Deployments, ReplicaSets, StatefulSets, DaemonSets, Jobs and CronJobs.
The live reports fail it on hashed names such as
`iscsi-democratic-csi-controller-6788959c75-qd5jx`. An exception that
names a Deployment exactly leaves its ReplicaSets and Pods failing, so
READY's K1 would never print `ok`, and Deny would reject the next
controller Pod of the storage driver. The existing probes exceptions
(`democratic-csi-controller.yaml`, `signoz-clickhouse-operator.yaml`) do
name Deployments exactly, because `require-probes` matches Deployments
only; they stay as they are.

Before the move, new `PolicyException`s in `policies/kyverno/exceptions/`
(namespace `kyverno`, one file per Application, each with
`homelab/reason` and its kustomization line) turn the remaining findings
into `skip`:

| File | Matches | Reason |
| --- | --- | --- |
| `democratic-csi-ro-rootfs.yaml` | namespace `democratic-csi`, name `startsWith('iscsi-democratic-csi-')` | the storage driver of every volume (controller and node plugin); its chart sets no read-only root |
| `signoz-ro-rootfs.yaml` | namespace `signoz`, any name | the whole Application is chart workloads (SigNoz, its collector, ClickHouse and its operator, ZooKeeper, the migrator Jobs, the helm test Pod `signoz-test-connection`); SigNoz is on trial (#801) |
| `tetragon-ro-rootfs.yaml` | namespace `tetragon`, name `startsWith('tetragon')` | the Tetragon agent (a privileged eBPF agent) and the Tetragon operator, both from the chart |
| `calibre-web-ro-rootfs.yaml` | namespace `books`, label `app.kubernetes.io/name` `calibre-web` | root-profile s6 image (#<follow-up>) |
| `theater-ro-rootfs.yaml` | namespace `theater`, label `app.kubernetes.io/name` in `bazarr`, `lazylibrarian`, `lidarr`, `plex`, `prowlarr`, `qbittorrent`, `radarr`, `sonarr` | the same; never Jellyfin |

The two root-profile files match on the `app.kubernetes.io/name` label,
which the Deployment carries and its ReplicaSets and Pods inherit from
the pod template, guarded with `has(object.metadata.labels)` and a key
check. A name prefix would not do there: `radarr-` also matches the
CloudNativePG Pods `radarr-postgresql-<n>`, and `bazarr-`, `plex-` and
`qbittorrent-` match the `bazarr-nightly`, `bazarr-settings`,
`plex-label-sync`, `qbittorrent-cleanup`, `qbittorrent-private-seed` and
`qbittorrent-watchdog` Jobs, which all pass today and must stay checked.
In the chart namespaces every workload is excepted anyway, so a prefix is
enough.

`kube-system` and `tailscale` need none: the webhooks skip them, and so
does the readiness script. The exceptions sync in Audit; the live reports
then show `skip` for those workloads, and READY's K1 prints `ok`.

Pods that operators create at run time are not in any report when READY
runs, so they meet Deny untested unless their creator sets the field.
Those creators already do: trivy-operator's scan Jobs
(`scanJobPodTemplateContainerSecurityContext.readOnlyRootFilesystem:
true` in `platform/trivy-operator/values.yaml`), tuppr's upgrade Jobs in
`system-upgrade` (its job builder sets `ReadOnlyRootFilesystem`) and
CloudNativePG's instance and Job Pods (read-only root by default). The
Deny PR confirms each at the pinned version.

The move is one PR, when READY has printed `READY` at least 7 days after
the last container switch and no in-scope container logged `Read-only
file system` over those 7 days, read per in-scope container as
[Log reads](#log-reads) says with a 7-day window. Then add
`require-ro-rootfs` to the `[Deny]` patch of
`infrastructure/kyverno-policies/kustomization.yaml` and to `BLOCKING` in
`scripts/ci/kyverno.sh`, and a `policies/kyverno/tests` case (a Pod
without a read-only root fails, one with it passes). With `BLOCKING`, CI
then fails on any rendered container without a read-only root and
without an exception, Helm renders included. The webhooks still fail
open (`failurePolicy: Ignore`, 3 s timeout), and `KyvernoDenied` pages
on a policy that keeps rejecting.

Rejected: Deny only in the application namespaces through a
`namespaceSelector` (a new namespace would start unprotected, and the
exceptions already say what is left); a second, Audit-only copy of the
policy for the chart workloads (two sources of truth); waiting for the
nine (they depend on #1407, and Deny protects every new workload now).

## Log reads

Two reads prove that a container logged no `Read-only file system`
line over a window: 24 hours after its switch (Requirement 3.4) and 7
days before the Deny move (Requirement 4.2). `kubectl logs` shows only
the current Pod's current log file, so it misses a Pod replaced by a
rollout or a drain (the new Pod's restart counter starts at 0), an
earlier container instance, and a file the kubelet rotated
(`containerLogMaxSize`, 10Mi by default; nothing under `talos/` sets
it). The `kubectl` read counts for a container only when all three
hold for its current Pod `<pod>` and window `<w>` (`24h` or `168h`):

1. `kubectl -n <namespace> get pod <pod> -o
   jsonpath='{.status.startTime}'` is older than `<w>`.
2. `increase(kube_pod_container_status_restarts_total{namespace="<namespace>",pod="<pod>",container="<container>"}[<w>])`
   is 0.
3. The first line of `kubectl -n <namespace> logs <pod> -c <container>
   --timestamps --since=<w>` is within an hour of the window's start.

Then `kubectl -n <namespace> logs <pod> -c <container> --since=<w> |
grep -c 'Read-only file system'` prints 0. Otherwise the read goes to
the cluster log store over the window for that namespace and container:
SigNoz today (`body CONTAINS 'Read-only file system'`), or the store
#801 keeps. The PR body carries the outputs and names the source used.

## Docs

At the close: `docs/architecture.md`, Workload hardening, gets the
read-only root and the scratch-volume rule, and its "Why it is like this"
line on `readOnlyRootFilesystem` becomes the decision with the rejected
options above. `docs/runbooks/read-only-root.md` (task 2) covers an
update that fails with `Read-only file system`: the auto-rollback has
reverted it; read the path from the log of the failed Pod; add a scratch
volume in a new PR; when the log names no path, run the inventory on the
running old version and compare. The security area spec takes the check
(Requirement 7) and the Deny move (Requirement 8).

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Check and gaps (task 1) | `ci` green; `tests/test_repo_policy.py` covers a missing line, a stale line and an init container | revert the PR |
| Inventory script (task 2) | `tests/bash/test_ro_rootfs_inventory.sh`; one real run on `immich/valkey` prints `/data/dump.rdb` | revert the PR |
| Each container switch (tasks 3-10) | `ci` green (render, kubeconform, Kyverno, repo policy; `preprod` for the Valkeys); within 15 minutes: PostSync smoke passes, the Pod's PolicyReport shows `pass` for `require-ro-rootfs`, `kubectl get pod -o jsonpath='{.spec.containers[*].securityContext.readOnlyRootFilesystem}'` prints `true`, no new alerts; 24 hours later, the 24-hour [log read](#log-reads) finds no `Read-only file system` line (recorded in the next container task's PR body) | auto-rollback on a degraded or failed sync; otherwise a revert PR. Nothing is one-way: the revert gives back the writable layer, and no data lives on a scratch volume |
| Keycloak (task 6) | also: a sign-in to an app through `auth.lilalala.com`; the log has `--optimized` and no build step; three annotated Keycloak `image:` lines | as above; if Keycloak is down, Argo CD's UI login is too, so the revert goes through GitHub and the auto-rollback, and `kubectl` over the tailnet still works |
| Paperless (task 7) | also: the log has the s6 warning that it was instructed to accept a world-writable `/run`, and no `fatal` | as above |
| Exceptions (task 11) | `scripts/ci/kyverno.sh` green with the Helm renders; the exceptions test skips a hashed Pod name and fails a neighbour; the live reports show `skip` for the excepted workloads; READY's K1 prints `ok` | revert the PR |
| Deny (task 12) | the 7-day [log reads](#log-reads); READY before the merge and an hour after; the live policy shows `validationActions: [Deny]`; no `KyvernoDenied` | revert the PR (Audit again); if admission blocks a needed Pod, the Kyverno break-glass in `docs/runbooks/alerts/KyvernoDenied.md` |
