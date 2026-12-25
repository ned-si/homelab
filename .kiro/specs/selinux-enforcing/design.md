# Design: selinux-enforcing

## Overview

Talos ships one SELinux policy and boots it permissive. The design keeps
that policy and changes only where pods meet it: volume labels, chart
values, Talos versions. When a node has logged no AVC record for 7 days,
its schematic gains `enforcing=1`, first in the CI cluster, then on that
node.

Locked by this design:

- The mode comes from the kernel command line, `enforcing=1`, set in the
  Image Factory schematic (`customization.extraKernelArgs`). Talos has no
  runtime switch and no node shell.
- Volume labels are mount options, `context=system_u:object_r:ephemeral_t:s0`,
  the label Talos gives its own user volumes. Never `chcon`, never a
  relabel job, never a policy module.
- The gate and the alerts are Prometheus rules over
  `vector_audit_records_total` and node exporter's `node_selinux_*`
  metrics; the attribution is a script over `talosctl logs auditd`.
- The rollout is `task talos:apply -- <node>` then
  `task talos:upgrade -- <node>`, one cordoned node at a time, outside
  tuppr.

Versions read on 2026-12-23: `talosVersion` v1.14.9 in
`talos/talconfig.yaml`; the four nodes run v1.14.8, with the `cluster`
`TalosUpgrade` to v1.14.9 suspended (phase `Pending`). Schematic
`21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646`.

## Today's denials

Read on 2026-12-23 from the `auditd` log each of the four nodes still
held (`talosctl -n <ip> logs auditd --tail 20000`), grouped by cause.
The counts are of one sample, not rates.

| Row | Source -> target, class | Processes | Nodes | Fix |
| --- | --- | --- | --- | --- |
| 1 | `pod_t` -> `network_fs_t`, `dir` and `file` writes | `calibredb`, `python3`, `qbittorrent-nox`, `ln`, `.NET TP Worker`, `POSTPROCESS` (books and theater apps) | cp-1 (670 of 670), w-1, cp-3 | The NFS label ([NFS volumes](#nfs-volumes)) |
| 2 | `pod_t` -> `unlabeled_t`, `dir` and `file` | `immich-api`, `libuv-worker`, `perl`, `WorkerThread` | w-1 | The `immich-data` label ([immich-data](#immich-data)) |
| 3 | `pod_t` -> `sys_containerd_t`, `pod_containerd_t`, `bpf prog_run` | `cilium-agent` | cp-3 | [Platform pods](#platform-pods) |
| 4 | `pod_t` -> `init_t` `file open`, -> `k8s_conf_t` `filesystem getattr` | `node_exporter` | cp-3 | [Platform pods](#platform-pods) |
| 5 | `unconfined_container_t` -> `ephemeral_t` `file write`, -> `sysfs_t` `file write` | `tailscaled`, `iscsid` (system extensions) | cp-3 | [Extensions and Talos](#extensions-and-talos) |
| 6 | `kernel_t` -> `kernel_t`, `capability2 syslog` | `init` | cp-3 | [Extensions and Talos](#extensions-and-talos) |
| 7 | `kubelet_t` -> `network_fs_t`, `filesystem mount` and `unmount` | `mount.nfs`, `umount.nfs` | cp-1 | [Extensions and Talos](#extensions-and-talos) |
| 8 | `kubelet_t` -> `pod_t`, `unix_stream_socket connectto` | `kubelet` (a plugin socket, such as democratic-csi's) | cp-2 | [Extensions and Talos](#extensions-and-talos) |
| 9 | `pod_t` -> `init_t` | `tetragon`, `pgrep` | cp-3 | [Platform pods](#platform-pods) |
| 10 | `pod_t` -> `udev_run_t`, `file read` and `open` | `lsblk` | cp-1 | [Platform pods](#platform-pods) |
| 11 | `kernel_t` -> `init_exec_t`, `file execute` | `kworker` | cp-1 | [Extensions and Talos](#extensions-and-talos) |

Row 1 is most of the volume: on cp-1, 594 of the 670 sampled denials were
`calibredb` writing the book library. Row 7 may change once the NFS
volumes carry the label (the mount then sets a context); the report after
task 4 shows which. Rows 7, 8 and 10 sit on the storage path: a refused
plugin socket or mount breaks every volume on the node. Task 1's script
produces this table; its first live run, in that task's pull request,
replaces this one.

## The readiness gate

Recording rules in `platform/kube-prometheus-stack/routes/audit-records.yaml`,
group `audit.selinux`, evaluated every minute:

- `selinux:avc:seen7d{node}`: AVC records counted on the node in the last 7
  days, counting the presence of a series as well as its increase.
- `selinux:vector:up{node}`: one series per node, 0 when its Vector
  target is down or absent:
  `max by (node) (up{job="monitoring/vector"}) or on (node) (0 * group by (node) (label_replace(node_uname_info, "node", "$1", "nodename", "(.+)")))`.
  `max by (node)` merges the series of a restarted Vector pod (`up`
  carries `pod`), and `group by (node)` leaves both sides with the same
  single label, so an absent target continues the same series at 0.
- `selinux:vector:coverage7d{node}`:
  `avg_over_time(selinux:vector:up[7d])`, only where
  `count_over_time(selinux:vector:up[7d]) >= 0.99 * 10080`, so the first
  7 days after the rule merges cannot read ready.
- `selinux:ready_to_enforce{node}`: 1 when `seen7d` is 0 and `coverage7d`
  is at least 0.99, else 0, for every node of `selinux:vector:up`.
- `selinux:enforcing{node}`: `node_selinux_current_mode`, which carries
  only `instance`, joined to `node_uname_info` on `instance` and renamed
  from `nodename` to `node`.

Why presence: the counter comes from Vector's `log_to_metric` and is
served by the `prometheus` sink (`prometheus_exporter`) in
`platform/vector/values.yaml`, which drops a counter idle for
`flush_period_secs` (default 60 s). Every burst after a quiet minute is a
new series, and Prometheus' first sample of a new series is already 1,
so `increase()` misses at least the first record of each burst, and all
of a cause that happens once. On 2026-12-23 an instant read returned AVC
series for two nodes only, at 1 and 2, while the same day's increase on
cp-1 was 40,428: series come and go.
[netpol-default-deny](../netpol-default-deny/requirements.md) met the same
trap with Hubble's counters (its Requirement 1.4). The exact PromQL is
the task's, held by the six promtool cases of Requirement 1.1.

Why 7 days: one cycle of the weekly jobs (restore tests on Saturday and
Sunday). Monthly CronJobs are shown in the flip pull request instead
(Requirement 4.3); a 31-day gate would hold each flip for a month for jobs
that share images and volumes with daily ones.

Rejected: reading the gate off SigNoz (a query nobody can test in CI, and
SigNoz is on trial, #801); `AuditAVCRateHigh` at a lower threshold (a rate
alert says nothing about 7 quiet days); counting `SYSCALL` records too
(each AVC record has its own companion records, so AVC alone counts each
denial once).

Residual: `dontaudit` rules in the policy hide some refusals in both modes.
Permissive silence does not prove enforcing silence for those, which is
why CI boots enforcing and the worker soaks 7 days before any control
plane.

## Attribution script

`scripts/selinux-avc-report.sh [<node>...] [--tail <n>]` reads
`talosctl -n <ip> logs auditd --tail <n>` (default 20,000) for the named
nodes (default all four from `talos/talconfig.yaml`), keeps the `avc:`
lines, and prints one row per cause: count, source context, target
context, class, permissions, `comm` (hex-encoded names decoded). It drops
`name=`, `path=` and `ino=`: file names of the libraries are household
data and do not help find the cause. Read-only, the admin `talosconfig`.

Rejected: a SigNoz saved query (needs SigNoz up and a login; the script
runs from the Mac over the LAN); Vector extracting contexts into metric
labels (a label per process name and context grows without bound).

## NFS volumes

Every NFS PersistentVolume gets `context=system_u:object_r:ephemeral_t:s0`
in `mountOptions`, next to `nfsvers=4.1, hard, noatime, timeo=600,
retrans=2`: `theater-data` and `books-data` (export `/mnt/homelab/k8s/nfs`),
`backup-local-immich` and `backup-local-verify` (`/mnt/homelab/k8s/backups`),
in `infrastructure/nfs-storage/`. A repo-policy rule `nfs-selinux-label`
fails a rendered NFS PersistentVolume without it, as `iscsi-selinux-label`
does for the iSCSI StorageClasses.

It waits for #1117: on 2026-12-23, 14 workloads mount NFS inline (theater
`bazarr`, `jellyfin`, `lazylibrarian`, `lidarr`, `manga-ingest`, `plex`,
`qbittorrent`, `radarr`, `sonarr`; books `audiobookshelf`, `calibre-web`
and its config backup; Immich's local library backup; backup-verify's file
restore), and an inline `nfs` volume has no mount options. Three of these
PVs exist today; `books-data` arrives with #1117, and only #1117's claims
use them.

The option changes the label the kernel reports for every file of the
mount; it writes nothing on the NAS. Pods pick it up at their next mount:
the PR's sync, then a restart of each workload on the export, on a
weekday. The CI smoke proves first that one node can hold a mount of the
same export with the option and one without (Requirement 3.3), so pods can
restart one by one.

Rejected: NFS security labels (NFSv4.2; the PVs pin 4.1, and the labels
would live on the NAS's files, a change on the NAS); `context=` on inline
volumes (Kubernetes has no field for it); `seLinuxOptions` on each pod
(14 workloads, each with a Kyverno exception, where one PV option covers
every pod of the export).

## immich-data

The PersistentVolume `pvc-b9d3e7d8-0d3e-43d4-b8d3-8f212ede0ea6`
(`immich/immich-data`, 2Ti) gets the same option as every other iSCSI
volume, through `scripts/pv-selinux-label.sh`, which refuses it today. The
task removes that refusal, updates its test and the runbook, and changes
the decision in `docs/decisions.md`. Only after the operator's answer
(the question in [requirements](requirements.md#decided-defaults)).

The steps, on a weekday: a ZFS snapshot of the zvol on the NAS, a restic
snapshot of the library under 24 h (`immich-library-backup` runs daily),
`scripts/maintenance-silence.sh immich 1h "<PR>"`, the dry run, `--apply`,
a restart of `immich-server` (the two library backup CronJobs mount it
at their next run), then the volume's line with the option in
`talosctl -n <ip> read /proc/mounts` on the node of `immich-server`, an
upload and a photo opened in the app, and the
AVC records from `immich-api` and `libuv-worker` gone. Rollback:
`scripts/pv-selinux-label.sh <pv> --revert` and the restarts; the volume's
contents never change in either direction.

Rejected: leaving it unlabelled and keeping Immich off enforcing nodes
(a required node affinity on a 4-node cluster: Immich down whenever its
node is); a new volume and a copy (a 332G migration of the photo library
for a label).

## Platform pods

Rows 3, 4, 9 and 10 come from privileged pods installed from upstream
charts: the Cilium agent, node exporter, the Tetragon agent
(`platform/tetragon/`, reading `init`'s process), and the pod that runs
`lsblk` (task 6 names it from the records). For
each, in order: a chart value that removes the access; a Talos version
whose policy allows it (Renovate brings it; the readiness rule shows
it); else a report to `siderolabs/talos` and an issue labelled `blocked`
here. A Tetragon agent refused on an enforcing node is blind there, so
row 9 is fixed or blocked before any flip.

Node exporter's records are its filesystem collector: it reads
`/proc/1/mounts` (`init_t`) and calls statfs on every mount point
(`k8s_conf_t` is a Talos configuration mount). The `k8s_conf_t` mounts
join the existing `--collector.filesystem.mount-points-exclude` regex.
The filters are `prometheus-node-exporter.defaultArgs`, the value of the
`prometheus-node-exporter` subchart (6.0.1 in kube-prometheus-stack
96.9.4; task 6 confirms it with `helm show values`), and `extraArgs`
comes after them: a second flag in `extraArgs` crash-loops node exporter
(#1824, the comment in `platform/kube-prometheus-stack/values.yaml`;
repo-policy `container-args-unique` fails it). So the task sets
`defaultArgs` in that file to the full list, both filters, with the
mount-point regex widened:

- `--collector.filesystem.mount-points-exclude=^/(dev|proc|sys|run/containerd/.+|var/lib/docker/.+|var/lib/kubelet/.+|<k8s_conf_t mount points>)($|/)`
- `--collector.filesystem.fs-types-exclude=^(autofs|binfmt_misc|bpf|cgroup2?|configfs|debugfs|devpts|devtmpfs|fusectl|hugetlbfs|iso9660|mqueue|nsfs|overlay|proc|procfs|pstore|rpc_pipefs|securityfs|selinuxfs|squashfs|sysfs|tracefs|erofs)$`

The exact mount points are the task's, named in its pull request. The `/proc/1` read stays
and goes the Talos-policy path (upstream report and `blocked` issue).
Rejected: `--no-collector.filesystem`, which blinds
`NodeFilesystemNearlyFull`, `NodeFilesystemCriticallyFull`,
`NodeFilesystemReadOnly` and `NodeFilesystemInodesNearlyFull`. A `seLinuxOptions` type is a last resort,
with a `disallow-selinux` PolicyException that names the reason
(`policies/kyverno/exceptions/`), because that policy admits only the
`container_*` types and the Talos policy defines its own (`pod_t`).

Cilium is the CNI the Talos page does not list as tested in enforcing
(only Flannel). The CI cluster runs the repo's Cilium chart and values, so
it shows a Cilium refusal before any node does.

Rejected: Flannel (gives up kube-proxy replacement, the shared Gateway and
the network policies).

## Extensions and Talos

Rows 5 to 8 and 11 are Talos's. `iscsid` (from `siderolabs/iscsi-tools`,
every iSCSI volume depends on it) and `tailscaled` (from
`siderolabs/tailscale`, the Talos API on the tailnet) run as
`unconfined_container_t`, and the Talos page says extensions do not
support enforcing mode yet. The kubelet (rows 7 and 8), `init` and the
kernel worker run in Talos's own domains. Each cause gets a report
upstream with the records, and an issue labelled `blocked` that the
flips wait on. If one of these issues is still open 30 days after task 6
merges, every task not ticked at that point, task 4 included, moves to
it (body: the procedure and links to this design at the closing commit),
and task 11 closes the spec. A Talos release that fixes it reaches the nodes through
Renovate and tuppr; the readiness rule then turns 1 with no change here.
The CI cluster cannot show the extension rows: its empty schematic has no
extensions, and `iscsi-tools` does not boot on x86 (the rehearsal
script's header). Nor row 8: CI has no CSI driver. The 7-day gate on the
real nodes and the worker flip are the proof.

Rejected: dropping the `tailscale` extension (the Talos API would leave
the tailnet, docs/remote-access.md); a userspace iSCSI initiator in the
CSI node pod (a democratic-csi fork).

## The switch

A second schematic in `talos/talconfig.yaml`, the nodes' schematic plus
`customization.extraKernelArgs: [enforcing=1]`, set as a per-node
`schematic` override on the flipped nodes only (the generator has no
per-node schematic yet: #3097). `scripts/ci/talos-validate.sh`
pins both IDs and fails when a node runs a schematic other than the one
its list names. Each flip moves one node from the first list to the
second. The schematic is registered with the Image Factory before the
flip (the `curl` POST in docs/talos.md, "Image").

tuppr keeps each node's running schematic, so a Talos version upgrade
after a flip keeps the mode, and one before a flip does not change it.

`talos-drift` compares each node's running config with `main`'s through
`talosctl apply-config --dry-run` (`platform/talos-drift/check.sh`), so a
changed `install.image` counts as drift, and `talosctl upgrade --image`
does not rewrite the config's `machine.install.image`. So a flip runs in
this order: merge, then `task talos:apply -- <node>` (the new
`install.image`, applied without a reboot), then
`task talos:upgrade -- <node>`; a manual `talos-drift` run
([docs/talos.md, Drift check](../../../docs/talos.md#drift-check)) after
the boot shows the node matches `main`. The gate asks for no drift
on any node before the flip opens (Requirement 4.2): on 2026-12-23
`TalosConfigDrift` fires on all four nodes (v1.14.8 running, v1.14.9 in
`main`), and a flip's own drift must not hide in it.

Each flip cordons the node first and uncordons it once Ready, as
docs/talos.md ("Commands") asks for both Tasks. The cordon also keeps
node-autorecover off that node
([node-autorecover.md](../../../docs/runbooks/node-autorecover.md#switch-it-off)).
Kept off on purpose: the window is attended and a hung boot is read on
the UART; a power cycle of a boot Talos already marked good comes back
enforcing, so the automatic fallback would not help, and one of a boot
not yet marked good is the A/B fallback the runner can trigger by hand.

The Talos page advises enforcing on new installs, as the upgrade path is
still being worked on. The nodes were installed on Talos 1.14 (2026-10-14,
#295) with SELinux enabled from the first boot, so their files were
labelled when written. The CI cluster repeats exactly that path: installed
permissive, upgraded to enforcing.

Rejected: `machine.install.extraKernelArgs` in the machine config (ignored
on a systemd-boot install, so it would stop working if the boot method
changes; the Talos page names the schematic); one shared schematic for all
nodes (one merge would put every node in enforcing at its next upgrade or
reinstall); a reinstall per node in enforcing (`talosctl reset`, a new
etcd member, more risk than the upgrade CI rehearses; kept as the fallback
if CI shows a labelling problem on upgrade).

## CI rehearsal

`scripts/ci/talos-upgrade-rehearsal.sh` gains a mode:

- `plan` reads a mode from `talos/talconfig.yaml` at the base and at the
  head: `enforcing` when any node carries `enforcing=1`, else
  `permissive`. It rehearses when the kernel arguments of any node change,
  besides today's triggers, and prints `selinux <from> -> <to>`. A pull
  request that changes the rehearsal itself rehearses `permissive ->
  enforcing` until the first flip has merged, and a manual run takes the
  target mode from a new `selinux` input of the `ci` workflow, next to
  `from_talos`: the way to prove a chart change in enforcing mode before
  any node is.
- `create` boots in the base's mode: `--schematic-id` of
  `talosctl cluster create qemu` with the empty schematic or the enforcing
  one (a schematic with only `extraKernelArgs: [enforcing=1]`, its ID
  pinned next to `EMPTY_SCHEMATIC`).
- `upgrade` installs the head's mode
  (`factory.talos.dev/metal-installer/<id>:<TO_TALOS>`). Before the first
  flip this is the flip's path, permissive to enforcing; after the last,
  every Talos upgrade is rehearsed enforcing to enforcing.
- `smoke` adds the NFS check, in `ci/talos-rehearsal/nfs.yaml`: the
  runner exports a directory on the QEMU bridge (`nfs-kernel-server`,
  installed with apt like `qemu-system-x86`). In the base's mode:
  - permissive: two PersistentVolumes on the export, one with the
    `context=` option and one without, both pinned to one node. A pod on
    the labelled one and a Job on the unlabelled one each write and read
    a file, which proves the two contexts coexist on one node. The smoke
    then deletes the Job with its PersistentVolume and claim, before
    `upgrade`: in enforcing mode its write is refused (row 1).
  - enforcing: only the labelled PersistentVolume and its pod.
- `verify` adds `talosctl get securitystate` (`enabled, enforcing` on both
  nodes in enforcing mode) and reads back, through the labelled mount, the
  file the smoke wrote. It reads `talosctl logs auditd` of both nodes,
  which holds only the boot after `upgrade` (Talos keeps its logs in
  memory), and fails on any `avc:` line that matches no line of
  `ci/talos-rehearsal/avc-known.txt`, printing each line with its match
  or failure.
- `ci/talos-rehearsal/avc-known.txt` holds one line per cause the CI
  cluster shows that is not ours to fix (the Talos policy, such as row 7
  or rows 6 and 11): source context, target context, class, permission,
  and the URL of its open issue labelled `blocked`. `plan` fails a flip
  (a change to the kernel arguments of a node in `talos/talconfig.yaml`)
  while the file has a line: a cause CI sees on the nodes' path blocks
  the flip, as its issue does.

Decided: a Talos-own cause in CI is listed with its issue, so the
rehearsal stays green for every other change. Rejected: task 3 waiting
for upstream (a red rehearsal for a cause we cannot fix, and an unticked
task for blocked work); ignoring all `avc:` lines from Talos domains (a
new cause would pass unseen).

The job's 30-minute timeout stays; the NFS check adds about a minute.

Not rehearsed: the CI VMs boot UEFI (OVMF), the RK1 boots GRUB A/B
(`BOOT_IMAGE=/A/vmlinuz`), so neither the GRUB rollback nor the
kernel argument reaching the RK1's command line is proven in CI; the
worker flip is the first proof, read in `/proc/cmdline` (Requirement 4.6).
Nor is the kubelet-to-CSI path (row 8), proven only by the 7-day gate
and the worker flip.

Rejected: `machine.install.extraKernelArgs` in a CI-only patch (the
nodes get the mode from the schematic, so CI would test another
mechanism); a separate SELinux job (a second QEMU cluster per pull request for the
same checks); an in-cluster NFS server pod (a privileged pod and a
Service the kubelet must reach through Cilium before Cilium is checked).

## Alerts

In `audit-records.yaml`, group `audit.selinux`:

- `SELinuxDenied{node}`: an AVC record (an increase, or a series new in
  the last 10 minutes) on a node with `selinux:enforcing` 1.
  `severity: warning`, `action: review`, `runbook_url`
  `https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/SELinuxDenied.md`.
  Review, not page: a person fixes a
  label within days, and an app the refusal breaks pages already
  (`SLOErrorBudgetBurnFastPersistent`, `ArgoCDAppStillDegraded`, the backup
  pages).
- `SELinuxNotEnforcing{node}`: `selinux:enforcing` 0 for 30 minutes,
  `severity: warning`, `action: review`, `runbook_url`
  `https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/SELinuxNotEnforcing.md`,
  added by the last flip (before it, permissive nodes are expected).
- `AuditAVCRateHigh` (`action: auto`) gains
  `unless on (node) selinux:enforcing == 1`: on an enforcing node
  `SELinuxDenied` covers it. Its description gains the NFS case.

Each alert gets its page in `docs/runbooks/alerts/` with the sections of
the others, a line in `docs/runbooks/alerts/README.md` under "Not urgent:
the Alerts dashboard", and a `null` line in
`tests/alertmanager/routes.txt` (`null alertname=SELinuxDenied
severity=warning node=homelab-w-1`), as docs/sre.md ("Paging") asks for
every new alert. `SELinuxDenied.md`: what the alert means, the report
script to find the cause, the rollback of the node when an app is
broken, the label or chart fix otherwise, how to tell it is resolved
(`selinux:avc:seen7d` stops rising). `SELinuxNotEnforcing.md`: a rollback
boot or a reflash, and the way back to enforcing (the node's schematic,
`task talos:upgrade`).

Rejected: `action: human` on every denial (most are a label, not an
outage); parsing the namespace out of the record to page only for SLO apps
(the record has no namespace, and the SLO alerts already page).

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Rules and alerts | promtool cases; a live read of 4 `selinux:ready_to_enforce` and 4 `selinux:enforcing` series | `git revert` |
| Report script | its bash test on a fixture; one live run in the pull request | `git revert` |
| CI rehearsal | the `talos-upgrade` job green in enforcing mode, with the NFS check | `git revert` |
| NFS labels (**live**) | `nfs-selinux-label`; for one pod per workload group, `talosctl -n <ip> read /proc/mounts` on the pod's node shows the volume's line with the option; row 1 gone from the report | `git revert`, then restart the workloads |
| `immich-data` (**live**) | the PV's `mountOptions`; `talosctl -n <ip> read /proc/mounts` on the node of `immich-server` shows the volume's line with the option; an upload; row 2 gone | `scripts/pv-selinux-label.sh <pv> --revert`, restart |
| Platform and upstream causes (Cilium **live**) | rows 3 to 11 gone from the report, or their `blocked` issues; after a Cilium change, `kube-system/cilium` 4/4 Ready and `GatewayDown` silent | `git revert` of a chart change |
| Each flip (**live**) | Requirement 4.6 in the after-boot comment; `SELinuxDenied` silent for the soak | `talosctl -n <ip> rollback`, `git revert`, `task talos:apply -- <node>`; a failed boot falls back to the previous slot on its own |

A node that answers neither `talosctl` nor ping after a flip: read the UART
(`tpi --host turingpi.local uart -n <slot> get`). A boot that failed
before Talos marked it good falls back to the previous slot, permissive,
at the next power cycle
([node-power-cycle.md](../../../docs/runbooks/node-power-cycle.md)). A
node that booted enforcing, was marked good and then lost `apid` or the
network comes back enforcing. Nothing yet shows that the GRUB menu
prints on the BMC UART before its timeout (the command line has
`console=ttyS9,115200 console=ttyS2,115200`), so task 7 captures the
worker's boot on the UART (`uart get` during the upgrade reboot) and
records in its after-boot comment whether the menu shows. If it does:
power-cycle the node and
`tpi --host turingpi.local uart -n <slot> set --cmd <key>` at the menu to
choose the previous entry. Else, and as the last resort, the reflash in
[node-replacement.md](../../../docs/runbooks/node-replacement.md), from the
etcd snapshot taken before the flip.
