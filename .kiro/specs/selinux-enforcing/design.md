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
- The rollout is `task talos:upgrade -- <node>`, one node at a time,
  outside tuppr.

Versions read on 2026-12-23: `talosVersion` v1.14.9 in
`talos/talconfig.yaml`; the four nodes run v1.14.8, with the `cluster`
`TalosUpgrade` to v1.14.9 suspended (phase `Pending`). Schematic
`21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646`.

## Today's denials

Read on 2026-12-23 from the `auditd` log each node still held (4,000 to
6,000 lines) on cp-1, w-1 and cp-3
(`talosctl -n <ip> logs auditd --tail 20000`), grouped by cause. The
counts are of one sample, not rates; cp-2 (75 records a day) was not
sampled.

| Row | Source -> target, class | Processes | Nodes | Fix |
| --- | --- | --- | --- | --- |
| 1 | `pod_t` -> `network_fs_t`, `dir` and `file` writes | `calibredb`, `python3`, `qbittorrent-nox`, `ln`, `.NET TP Worker`, `POSTPROCESS` (books and theater apps) | cp-1 (670 of 670), w-1, cp-3 | The NFS label ([NFS volumes](#nfs-volumes)) |
| 2 | `pod_t` -> `unlabeled_t`, `dir` and `file` | `immich-api`, `libuv-worker`, `perl`, `WorkerThread` | w-1 | The `immich-data` label ([immich-data](#immich-data)) |
| 3 | `pod_t` -> `sys_containerd_t`, `pod_containerd_t`, `bpf prog_run` | `cilium-agent` | cp-3 | [Platform pods](#platform-pods) |
| 4 | `pod_t` -> `init_t` `file open`, -> `k8s_conf_t` `filesystem getattr` | `node_exporter` | cp-3 | [Platform pods](#platform-pods) |
| 5 | `unconfined_container_t` -> `ephemeral_t` `file write`, -> `sysfs_t` `file write` | `tailscaled`, `iscsid` (system extensions) | cp-3 | [Extensions and Talos](#extensions-and-talos) |
| 6 | `kernel_t` -> `kernel_t`, `capability2 syslog` | `init` | cp-3 | [Extensions and Talos](#extensions-and-talos) |

Row 1 is most of the volume: on cp-1, 594 of the 670 sampled denials were
`calibredb` writing the book library. Task 1's script produces this table;
its first live run, in that task's pull request, replaces this one.

## The readiness gate

Recording rules in `platform/kube-prometheus-stack/routes/audit-records.yaml`,
group `audit.selinux`, evaluated every minute:

- `selinux:avc:seen7d{node}`: AVC records counted on the node in the last 7
  days, counting the presence of a series as well as its increase.
- `selinux:vector:coverage7d{node}`:
  `avg_over_time(up{job="monitoring/vector"}[7d])`.
- `selinux:ready_to_enforce{node}`: 1 when `seen7d` is 0 and `coverage7d`
  is at least 0.99, else 0.
- `selinux:enforcing{node}`: `node_selinux_current_mode`, which carries
  only `instance`, joined to `node_uname_info` on `instance` and renamed
  from `nodename` to `node`.

Why presence: the counter comes from Vector's `log_to_metric`, which
creates a series at the first record. Prometheus' first sample of a new
series is already 1, so `increase()` never counts a cause that happens
once, or once per Vector restart. On 2026-12-23 an instant read returned
AVC series for two nodes only, at 1 and 2, while the same day's increase
on cp-1 was 40,428: series come and go.
[netpol-default-deny](../netpol-default-deny/requirements.md) met the same
trap with Hubble's counters (its Requirement 1.4). The exact PromQL is
the task's, held by five promtool cases (Requirement 1.1).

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

It waits for #1117: on 2026-12-23, 13 workloads mount NFS inline (theater
`bazarr`, `jellyfin`, `lazylibrarian`, `lidarr`, `manga-ingest`, `plex`,
`qbittorrent`, `radarr`, `sonarr`; books `audiobookshelf`, `calibre-web`
and its config backup; Immich's local library backup; backup-verify's file
restore), and an inline `nfs` volume has no mount options. The four PVs
above exist (`books-data` arrives with #1117), and only #1117's claims use
them.

The option changes the label the kernel reports for every file of the
mount; it writes nothing on the NAS. Pods pick it up at their next mount:
the PR's sync, then a restart of each workload on the export, on a
weekday. The CI smoke proves first that one node can hold a mount of the
same export with the option and one without (Requirement 3.3), so pods can
restart one by one.

Rejected: NFS security labels (NFSv4.2; the PVs pin 4.1, and the labels
would live on the NAS's files, a change on the NAS); `context=` on inline
volumes (Kubernetes has no field for it); `seLinuxOptions` on each pod
(13 workloads, each with a Kyverno exception, where one PV option covers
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
at their next run), then the
`/proc/mounts` line, an upload and a photo opened in the app, and the
AVC records from `immich-api` and `libuv-worker` gone. Rollback:
`scripts/pv-selinux-label.sh <pv> --revert` and the restarts; the volume's
contents never change in either direction.

Rejected: leaving it unlabelled and keeping Immich off enforcing nodes
(a required node affinity on a 4-node cluster: Immich down whenever its
node is); a new volume and a copy (a 332G migration of the photo library
for a label).

## Platform pods

Rows 3 and 4 come from privileged DaemonSets installed from upstream
charts: the Cilium agent and node exporter. For each, in order: a chart
value that removes the access (node exporter: the collector that reads
the file); a Talos version whose policy allows it (Renovate brings it;
the readiness rule shows it); else a report to `siderolabs/talos` and an
issue labelled `blocked` here. A `seLinuxOptions` type is a last resort,
with a `disallow-selinux` PolicyException that names the reason
(`policies/kyverno/exceptions/`), because that policy admits only the
`container_*` types and the Talos policy defines its own (`pod_t`).

Cilium is the CNI the Talos page does not list as tested in enforcing
(only Flannel). The CI cluster runs the repo's Cilium chart and values, so
it shows a Cilium refusal before any node does.

Rejected: Flannel (gives up kube-proxy replacement, the shared Gateway and
the network policies).

## Extensions and Talos

Rows 5 and 6 are Talos's: `iscsid` (from `siderolabs/iscsi-tools`, every
iSCSI volume depends on it) and `tailscaled` (from `siderolabs/tailscale`,
the Talos API on the tailnet) run as `unconfined_container_t`, and the
Talos page says extensions do not support enforcing mode yet. Each gets a
report upstream with the records, and an issue labelled `blocked` that the
flips wait on. A Talos release that fixes it reaches the nodes through
Renovate and tuppr; the readiness rule then turns 1 with no change here.
The CI cluster cannot show these: its empty schematic has no extensions,
and `iscsi-tools` does not boot on x86 (the rehearsal script's header).
The 7-day gate on the real nodes is the proof.

Rejected: dropping the `tailscale` extension (the Talos API would leave
the tailnet, docs/remote-access.md); a userspace iSCSI initiator in the
CSI node pod (a democratic-csi fork).

## The switch

A second schematic in `talos/talconfig.yaml`, the nodes' schematic plus
`customization.extraKernelArgs: [enforcing=1]`, set as a per-node
`schematic` override on the flipped nodes only. `scripts/ci/talos-validate.sh`
pins both IDs and fails when a node runs a schematic other than the one
its list names. Each flip moves one node from the first list to the
second. The schematic is registered with the Image Factory before the
flip (`talhelper genurl` without `--offline-mode`, docs/talos.md, "Image").

tuppr keeps each node's running schematic, so a Talos version upgrade
after a flip keeps the mode, and one before a flip does not change it.
`talos-drift` compares machine configs: between the merge of a flip and
its `task talos:upgrade`, `TalosConfigDrift` fires for that node, as for
any merged Talos change; the upgrade clears it.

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
- `smoke` adds the NFS check: the runner exports a directory on the QEMU
  bridge (`nfs-kernel-server`, installed with apt like `qemu-system-x86`);
  two PersistentVolumes on it, one with the `context=` option and one
  without; two pods on one node write and read a file through each.
- `verify` adds `talosctl get securitystate` (`enabled, enforcing` on both
  nodes in enforcing mode) and fails on any `avc:` line in
  `talosctl logs auditd` of either node, printing them.

The job's 30-minute timeout stays; the NFS check adds about a minute.

Rejected: `--extra-boot-kernel-args` on `talosctl cluster create` (sets
the first boot only, where the nodes get the mode from the installer
image);
a separate SELinux job (a second QEMU cluster per pull request for the
same checks); an in-cluster NFS server pod (a privileged pod and a
Service the kubelet must reach through Cilium before Cilium is checked).

## Alerts

In `audit-records.yaml`, group `audit.selinux`:

- `SELinuxDenied{node}`: an AVC record (an increase, or a series new in
  the last 10 minutes) on a node with `selinux:enforcing` 1.
  `severity: warning`, `action: review`, `runbook_url`
  `docs/runbooks/selinux-denied.md`. Review, not page: a person fixes a
  label within days, and an app the refusal breaks pages already
  (`SLOErrorBudgetBurnFastPersistent`, `ArgoCDAppStillDegraded`, the backup
  pages).
- `SELinuxNotEnforcing{node}`: `selinux:enforcing` 0 for 30 minutes,
  `action: review`, added by the last flip (before it, permissive nodes are
  expected).
- `AuditAVCRateHigh` stays for permissive nodes; its description gains the
  NFS case.

The runbook `docs/runbooks/selinux-denied.md`: what the alert means, the
report script to find the cause, the rollback of the node when an app is
broken, the label or chart fix otherwise, how to tell it is resolved
(`selinux:avc:seen7d` stops rising).

Rejected: `action: human` on every denial (most are a label, not an
outage); parsing the namespace out of the record to page only for SLO apps
(the record has no namespace, and the SLO alerts already page).

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| Rules and alerts | promtool cases; a live read of 4 `selinux:ready_to_enforce` and 4 `selinux:enforcing` series | `git revert` |
| Report script | its bash test on a fixture; one live run in the pull request | `git revert` |
| CI rehearsal | the `talos-upgrade` job green in enforcing mode, with the NFS check | `git revert` |
| NFS labels (**live**) | `nfs-selinux-label`; `/proc/mounts` of one pod per workload group; row 1 gone from the report | `git revert`, then restart the workloads |
| `immich-data` (**live**) | the PV's `mountOptions`, `/proc/mounts` of `immich-server`, an upload, row 2 gone | `scripts/pv-selinux-label.sh <pv> --revert`, restart |
| Platform and upstream causes | rows 3 to 6 gone from the report, or their `blocked` issues | `git revert` of a chart change |
| Each flip (**live**) | Requirement 4.6 in the after-boot comment; `SELinuxDenied` silent for the soak | `talosctl -n <ip> rollback`, `git revert`, `task talos:apply -- <node>`; a failed boot falls back to the previous slot on its own |

A node that answers neither `talosctl` nor ping after a flip: read the UART
(`tpi --host turingpi.local uart -n <slot> get`), power-cycle the slot
([node-power-cycle.md](../../../docs/runbooks/node-power-cycle.md)); the
fallback slot is permissive. The last resort is the reflash in
[node-replacement.md](../../../docs/runbooks/node-replacement.md), from the
etcd snapshot taken before the flip.
