---
kind: change
status: active
created: 2026-12-23
issue: 1116
---
# Requirements: read-only-root-filesystem

## Introduction

The application containers can write anywhere in their image's file
system. A process that is taken over can then plant a binary, rewrite a
script the image runs at the next start, or edit `/etc`, and nothing in
the cluster stops it. Issue #1116 asks for `readOnlyRootFilesystem: true`
on the application containers. The Kyverno policy `require-ro-rootfs` has
reported the gap in Audit since the per-app hardening (#726, closed
2026-11-13), which left it out on purpose
([architecture.md](../../../docs/architecture.md#workload-hardening), "Why
it is like this"): each image needs a writable `emptyDir` for every path
it writes outside its volumes, found per app, and Pod Security
`restricted` does not ask for it.

The live PolicyReports of 2026-12-23 show 19 application workloads that
fail `require-ro-rootfs`, one container each; every other container in the
application namespaces already passes:

| Namespace | Workload (container) |
| --- | --- |
| `books` | `audiobookshelf`, `calibre-web` |
| `immich` | `immich-server` (`main`), `immich-machine-learning` (`main`), `valkey` |
| `keycloak` | `keycloak` |
| `mealie` | `mealie` |
| `paperless` | `paperless`, `valkey` |
| `syncthing` | `syncthing` (StatefulSet) |
| `theater` | `bazarr`, `jellyfin`, `lazylibrarian`, `lidarr`, `plex`, `prowlarr`, `qbittorrent`, `radarr`, `sonarr` |

The same day, a read-only listing of each running container's writable
layer on its node (`talosctl ls` of the overlay upper directory) showed
what each one writes outside its volumes. Ten write only scratch paths
(`/tmp`, caches, a Redis dump, Keycloak's start-time build) and can run
read-only with an `emptyDir` per path. Nine run images whose start script
rewrites `/etc` as root: the hotio images (`bazarr`, `lidarr`, `prowlarr`,
`qbittorrent`, `radarr`, `sonarr`), the LinuxServer image
(`lazylibrarian`), Calibre-Web Automated (`calibre-web`) and
`plexinc/pms-docker` (`plex`). They write `/etc/passwd`, `/etc/group` and
`/etc/shadow` to map `PUID`, and some write their own init scripts under
`/etc` or files under `/app`. Those nine stay writable in this spec: each
keeps a gap line and a Kyverno exception that names the follow-up issue,
blocked on non-root for the NFS root-profile containers (#1407).

This spec makes the ten containers read-only, adds a CI check that keeps
it so, and moves `require-ro-rootfs` to Deny with exceptions for the nine
and for the chart workloads outside the application namespaces. No
question is open for the operator: the issue fixes the goal, and the
scope follows from the evidence. Non-goals are under
[Out of scope](#out-of-scope).

## Glossary

- **Read-only root**: `securityContext.readOnlyRootFilesystem: true` on a
  container. Its volumes stay writable as they are mounted.
- **Writable layer**: the overlay upper directory the container runtime
  gives a container. Everything the container writes outside its volumes
  lands there; it survives a container restart and is lost when the Pod
  is deleted, exactly like an `emptyDir`.
- **Scratch volume**: an `emptyDir` this spec adds for one path a
  container writes, disk-backed (on the node's eMMC, like the writable
  layer today), with a `sizeLimit`.
- **Inventory**: the output of `scripts/ro-rootfs-inventory.sh` for one
  running container: every path in its writable layer that is not a
  volume or kubelet mount point, with its size.
- **In scope**: the ten containers this spec makes read-only:
  `books/audiobookshelf`, `immich/immich-server`,
  `immich/immich-machine-learning`, `immich/valkey`, `keycloak/keycloak`,
  `mealie/mealie`, `paperless/paperless`, `paperless/valkey`,
  `syncthing/syncthing`, `theater/jellyfin`.
- **Root-profile s6 images**: the nine containers above that rewrite
  `/etc` at start: `books/calibre-web`, `theater/bazarr`,
  `theater/lazylibrarian`, `theater/lidarr`, `theater/plex`,
  `theater/prowlarr`, `theater/qbittorrent`, `theater/radarr`,
  `theater/sonarr`.
- **Chart workloads**: the containers outside the application namespaces
  that fail `require-ro-rootfs`: in `democratic-csi`, `signoz` and
  `tetragon`, which admission sees, and in `kube-system` (Cilium, Hubble)
  and `tailscale`, which the Kyverno webhooks skip.
- **READY**: the output of `scripts/kyverno-deny-readiness.sh
  require-ro-rootfs`, the existing gate for an Audit-to-Deny move
  ([security Requirement 8.3](../security/requirements.md#requirement-8-requests-limits-and-probes-reach-deny)).

## Requirement 1: CI keeps every application container read-only or listed

**User story:** As the operator, I want CI to fail a change that gives an
application container a writable root without a stated reason, so that
the hardening only grows.

#### Acceptance criteria

1. THE repo-policy rule `pod-hardening` SHALL have a check `ro-rootfs`:
   in `APP_NAMESPACES`, every container of every rendered pod template
   (init containers and Helm charts included) WHERE
   `securityContext.readOnlyRootFilesystem` is not `true` SHALL have a
   line `<namespace>/<kind>/<name>/<container> ro-rootfs <reason>` in
   `ci/pod-hardening-gaps.txt`, ELSE the rule SHALL fail.
   (`tests/test_repo_policy.py`)
2. WHEN a `ro-rootfs` line names a container that sets
   `readOnlyRootFilesystem: true`, or no rendered container, THE rule
   SHALL fail, like every other gap line. (`tests/test_repo_policy.py`)
3. THE first version of the file SHALL hold one `ro-rootfs` line for each
   of the 19 containers of the Introduction and no other: the ten in
   scope with the reason "writes `<paths>` outside its volumes (#1116)",
   the nine root-profile s6 images with "root profile: the s6 init
   rewrites /etc/passwd, /etc/group and /etc/shadow" and the follow-up
   issue. (rule `pod-hardening` on the render)
4. THE repo-policy rule `restic-readonly-root` SHALL stay as it is: it
   covers the restic CronJobs in every namespace, `ro-rootfs` only the
   application namespaces. (`scripts/ci/repo_policy.py`)

## Requirement 2: The written paths are found from evidence

**User story:** As the operator, I want each scratch volume to come from
what the container actually writes, so that no app breaks on a path we
guessed wrong and no volume is mounted for nothing.

#### Acceptance criteria

1. `scripts/ro-rootfs-inventory.sh <namespace>/<pod>/<container>` SHALL
   print, read-only, every path the running container has written outside
   its volumes and the kubelet's own mount points, with its size in bytes,
   from the overlay upper directory found through `talosctl` (the
   container's `init.pid`, its `/proc/<pid>/mountinfo`, then `talosctl ls
   -l -r`). For every directory it reports, it SHALL also print the
   image's files at that path, read from the `lowerdir=` layers, as the
   files a scratch volume there would hide. It SHALL make only `kubectl
   get` and `talosctl read`/`ls` calls, list names and sizes and never
   read a file's content. (`tests/bash/test_ro_rootfs_inventory.sh` with
   fake `kubectl` and `talosctl`)
2. WHEN the container already has a read-only root, or the inventory
   cannot find its upper directory, THE script SHALL say so and exit 1
   rather than print an empty list. (`tests/bash/test_ro_rootfs_inventory.sh`)
3. BEFORE a container is switched, its task SHALL record its inventory,
   taken at least 24 hours after its last restart, in the PR body, and
   SHALL start the pinned image with `docker run --read-only` on the
   operator's Mac (arm64), with the pod's uid, capabilities,
   `no-new-privileges` and non-secret environment, and a root-owned,
   non-sticky, executable tmpfs (`mode=0777`, like an `emptyDir`) per
   scratch path, to show that the start gets past the point where it
   writes ([design, Inventory](design.md#inventory); Keycloak's seeded
   lib with a Docker volume). (the PR body)
4. NO inventory step SHALL `exec` into a pod, search a file system
   (`find /`, `grep -r /`) or read a canary decoy.
   (review; `docs/runbooks/canary-tokens.md#never-touch`)

## Requirement 3: The ten containers run read-only

**User story:** As the operator, I want the ten containers whose images
allow it to run with a read-only root, so that a compromised process
cannot change what the image runs.

#### Acceptance criteria

1. EACH in-scope container SHALL set `readOnlyRootFilesystem: true` and
   mount a scratch volume at `/tmp` and, for each path of its inventory,
   one at the highest directory on that path that holds no image file
   (one the image does not ship, or ships empty), shared by the paths
   beneath it, except the three mounts of 3.3; its `ro-rootfs` gap line
   SHALL be gone. (rule `pod-hardening`; the render against the
   inventory's `image` lines)
2. EACH scratch volume SHALL be a disk-backed `emptyDir` with a
   `sizeLimit` of at least four times the size in the inventory, rounded
   up to a power of two in MiB, and at least 64Mi, or the larger size its
   row in [design, Per container](design.md#per-container) gives. (the
   render, read in the task's PR)
3. A scratch volume SHALL never be mounted over a directory that holds
   files of the image, except (a) Keycloak's `/opt/keycloak/lib`, which
   an init container of the same image fills before the app starts and
   the app mounts read-only ([design, Keycloak](design.md#keycloak)),
   (b) a cache the app rebuilds at start (Jellyfin's
   `/var/cache/fontconfig`), and (c) runtime state the init recreates
   (Paperless's `/run`: an empty marker file and an empty lock
   directory). Each task's PR body SHALL list the image files its mounts
   hide, from the inventory's listing of the lower directories.
   (the render; the inventory against the image)
4. WHEN a task's pull request syncs THEN its PostSync smoke test SHALL
   pass and the Pod's PolicyReport SHALL show `pass` for
   `require-ro-rootfs` within 15 minutes, and 24 hours after the sync
   the container's log over those 24 hours SHALL hold no `Read-only file
   system` line. The `kubectl logs` read SHALL count only WHEN the Pod
   started more than 24 hours earlier, its restart counter
   `increase(kube_pod_container_status_restarts_total{namespace="<namespace>",pod="<pod>",container="<container>"}[24h])`
   is 0 and the first line of `kubectl logs --timestamps --since=24h` is
   within an hour of the window's start; otherwise the cluster log store
   SHALL be read over the window for that namespace and container
   ([design, Log reads](design.md#log-reads)). That read SHALL be
   recorded, with the source it used, in the PR body of the next
   container task, which SHALL start only after it finds no line; the
   read for the last container goes into the PR body of the Deny move.
   (live read in each task)
5. A switched container SHALL keep its behaviour: what it wrote to its
   writable layer it writes to a scratch volume with the same lifetime
   (kept across container restarts, lost with the Pod), and its volumes,
   uid, capabilities, probes and environment SHALL be unchanged except
   Keycloak's start command ([design, Keycloak](design.md#keycloak)) and
   Paperless's s6 variable for an `emptyDir` `/run`
   ([design, Per container](design.md#per-container)).
   (the render diff in the task's PR)

## Requirement 4: The policy reaches Deny

**User story:** As the operator, I want a new container without a
read-only root refused at admission, with every known exception written
down, so that the policy means what it says.

#### Acceptance criteria

1. BEFORE the move to Deny, every workload that is not in scope and that
   admission sees SHALL have a `PolicyException` for `require-ro-rootfs`
   in `policies/kyverno/exceptions/`, one new file per Application with a
   `homelab/reason`, matching on namespace and a name prefix
   (`democratic-csi`, `tetragon`), or the whole namespace (`signoz`), or
   the `app.kubernetes.io/name` label (root-profile images), so that
   the workload's ReplicaSets and Pods with hashed names are covered and
   no neighbour that passes today is:
   the nine root-profile s6 images (naming the follow-up issue) and the
   chart workloads in `democratic-csi`, `signoz` and `tetragon`. The
   existing probes exceptions SHALL stay as they are. (a
   `policies/kyverno/tests/exceptions` case for a hashed Pod name;
   `scripts/ci/kyverno.sh` with the Helm renders; READY's K1 prints `ok`)
2. `require-ro-rootfs` SHALL move to Deny only WHEN READY prints `READY`
   on a day at least 7 days after the last in-scope container was
   switched, and over those 7 days no in-scope container logged `Read-only
   file system`. For each one, the `kubectl -n <namespace> logs <pod> -c
   <container> --since=168h | grep -c 'Read-only file system'` read
   (printing 0) SHALL count only WHEN (a) the Pod's `.status.startTime`
   is more than 7 days old, (b)
   `increase(kube_pod_container_status_restarts_total{namespace="<namespace>",pod="<pod>",container="<container>"}[7d])`
   is 0, and (c) the first line of `kubectl logs --timestamps
   --since=168h` is within an hour of the window's start, so that no
   replaced Pod, earlier instance or rotated log file is missed;
   otherwise the cluster log store (SigNoz `body CONTAINS 'Read-only
   file system'` today, or the store #801 keeps) SHALL return nothing
   for that namespace and container over the 7 days, and the PR body
   SHALL name the store used
   ([design, Log reads](design.md#log-reads)). The move SHALL
   be one pull request that adds the policy to the `[Deny]` patch of
   `infrastructure/kyverno-policies/kustomization.yaml` and to `BLOCKING`
   in `scripts/ci/kyverno.sh`. (`scripts/kyverno-deny-readiness.sh` and
   the outputs of those reads in the PR body)
3. WHILE `require-ro-rootfs` is in Deny, WHEN a Pod without a read-only
   root and without an exception is created outside the webhook-excluded
   namespaces THEN Kyverno SHALL reject it, and `KyvernoDenied` SHALL page
   when it keeps rejecting. (`policies/kyverno/tests` case; the existing
   `KyvernoDenied` rule and `tests/prometheus/kyverno_test.yaml`)
4. WHEN the move is in place, the live `ValidatingPolicy`
   `require-ro-rootfs` SHALL show `validationActions: [Deny]`, and READY
   SHALL still print `READY` an hour after the sync. (live read)

## Requirement 5: Documented where the hardening lives

**User story:** As someone rebuilding the cluster, I want to know which
containers are read-only, why the others are not, and how to add a path
when an image starts writing a new one.

#### Acceptance criteria

1. `docs/architecture.md`, Workload hardening, SHALL describe the
   read-only root, the scratch volumes and their size rule, and SHALL
   replace the "not required" line of "Why it is like this" with the
   decision and its rejected options. (review)
2. A runbook SHALL say what to do when an image update fails with
   `Read-only file system` after the auto-rollback: read the path from
   the log, add a scratch volume in a new PR, and run the inventory on
   the old version when the log names none. (`docs/runbooks/read-only-root.md`;
   repo-policy link checks)
3. WHEN the spec closes, the security area spec SHALL carry the
   `ro-rootfs` check under Requirement 7 and the Deny move under
   Requirement 8, each criterion naming its check.
   (`.kiro/specs/security/requirements.md`; rule `spec-lifecycle`)

## Out of scope

- The nine root-profile s6 images: read-only needs them off root first
  (#1407), and then a per-image check of what their non-root start still
  writes. Task 1 opens the follow-up issue, labelled `blocked` on #1407.
  Rejected here: an `emptyDir` over `/etc` seeded from the image (it
  makes `/etc/passwd` and `/etc/shadow` writable, the very files a
  read-only root protects) and LinuxServer's read-only mode (it ignores
  `PUID`, runs the app as uid 911 and gives `/config` to that uid, which
  rewrites the ownership of the app's config volume and of the files it
  writes on the media share).
- The chart workloads: Cilium, Hubble and the Tailscale operator and
  proxies run in namespaces the Kyverno webhooks skip; democratic-csi is
  the storage driver of every volume, Tetragon a privileged eBPF agent,
  and SigNoz is on trial (#801). Each keeps its exception with its reason.
- A `sizeLimit` on the `emptyDir`s that already exist without one (the
  `presync-backup` Jobs, `evcc`, `seerr`, `keycloak-realm-settings`): a
  new issue, opened by task 1.
- Pod Security `restricted` for the application namespaces (#1020) and
  the restricted Kyverno policies in Deny (#1021): neither asks for a
  read-only root.
- Memory-backed scratch volumes: they would count against each memory
  limit ([design, Scratch volumes](design.md#scratch-volumes)).

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Scope | The ten containers whose images write only scratch paths | Evidence of 2026-12-23: the other nine rewrite `/etc` at start as root ([Introduction](#introduction)) |
| Finding the paths | The live writable layer through `talosctl`, then a local `docker run --read-only` | Read-only, steady state, no `exec` ([design, Inventory](design.md#inventory)) |
| Scratch volumes | Disk-backed `emptyDir`, `sizeLimit` four times the inventory, at least 64Mi | Same medium and lifetime as the writable layer, now bounded ([design, Scratch volumes](design.md#scratch-volumes)) |
| Keycloak | Two init containers build into an `emptyDir`; `kc.sh start --optimized` mounts it read-only | The start-time build rewrites `/opt/keycloak/lib` ([design, Keycloak](design.md#keycloak)) |
| Order | Both Valkeys, Mealie, Syncthing, Keycloak, Paperless, Audiobookshelf, Immich, Jellyfin | Smallest and best-tested first; Keycloak before the larger apps so a problem with the one shared login shows early and alone |
| Pull requests | One per namespace; both Valkeys in one | Same image, same change, both booted by the `preprod` kind job |
| CI check | `ro-rootfs` in `pod-hardening`, gap lines with reasons | The ratchet the other hardening checks use |
| Deny | After 7 days READY with no `Read-only file system` line; one exception file per Application, matched by name prefix, namespace or app label | The existing gate (security Requirement 8.3); both cover the hashed Pod and ReplicaSet names the policy also matches ([design, Exceptions and Deny](design.md#exceptions-and-deny)) |
| Window | Live tasks on weekdays 09:00-16:59 Zurich; Keycloak and the Deny move with the operator reachable | Run conventions; Keycloak is every app's login |
| Operator questions | None | The issue fixes the goal; the scope follows from the inventory |
