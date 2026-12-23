---
kind: change
status: active
created: 2026-12-23
issue: 737
---
# Requirements: selinux-enforcing

## Introduction

The four Talos nodes run SELinux in permissive mode: the policy is loaded,
every access it would refuse is logged as an AVC record, and nothing is
refused (`talosctl get securitystate`: `selinuxState: enabled, permissive`
on all four, 2026-12-23; the kernel command line has `selinux=1` and no
`enforcing=`). Enforcing mode turns those records into refusals. The Talos
policy protects the OS from workloads, privileged pods included: it denies
access to the machine configuration and stops debuggers from attaching to
system processes ([Talos SELinux](https://docs.siderolabs.com/talos/v1.14/security/selinux)).
Issue [#737](https://github.com/ned-si/homelab/issues/737) asks for enforcing
on the nodes, proven in the Talos CI cluster first. It was platform-talos
task 13 and builds on the iSCSI labels of
[wave3-network-logs](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-network-logs/)
requirement 9, now
[platform-talos Requirement 6](../platform-talos/requirements.md#requirement-6-iscsi-volumes-carry-the-selinux-label-talos-expects).

Enforcing today would break things. On 2026-12-23 the nodes logged, per
24 h, 40,428 AVC records (cp-1), 23,067 (w-1), 443 (cp-3) and 75 (cp-2)
(`sum by (node) (increase(vector_audit_records_total{type="AVC"}[1d]))`),
mostly in a few bursts of several thousand. The records point to these
causes ([design, Today's denials](design.md#todays-denials)):

- NFS mounts: pods write the media and book library (`network_fs_t`). The
  NFS volumes carry no SELinux mount option, and 14 workloads mount NFS
  inline, where a pod cannot set one; #1117 moves them to claims.
- `immich-data`: the photo library is the one iSCSI volume left
  unlabelled (41 of 42 iSCSI PersistentVolumes carry the label), by the
  decision [SELinux labels on CSI volumes](../../../docs/decisions.md#selinux-labels-on-csi-volumes).
- Privileged platform pods: the Cilium agent running BPF programs, node
  exporter's filesystem collector reading host mounts, the Tetragon agent
  reading `init`'s process, a pod running `lsblk`.
- The system extensions `iscsi-tools` (`iscsid`) and `tailscale`
  (`tailscaled`). Talos documents that extensions do not support enforcing
  mode yet.
- Talos itself: the kubelet mounting NFS and connecting to a plugin
  socket, `init` (`capability2 syslog`), a kernel worker executing
  `init`.

So the order is: denials to zero first, with nodes untouched, then
enforcing in the CI Talos cluster, then the nodes one at a time, the worker
first.

Already decided elsewhere: the iSCSI StorageClasses and 41 volumes carry
`context=system_u:object_r:ephemeral_t:s0`; `immich-data` waits for the
operator (the question in [Decided defaults](#decided-defaults)). The issue
also asks to record why the `STATE` and `EPHEMERAL` partitions are not
encrypted without a TPM: [threat-model.md](../../../docs/threat-model.md#accepted-not-planned)
already records it, and this spec only links it.

Non-goals: writing or loading a custom SELinux policy (Talos ships one
policy, not ours to fork); AppArmor (it excludes SELinux); Secure Boot and
disk encryption (no TPM, no Secure Boot on the RK1); moving NFS mounts to
claims (#1117 does it).

## Glossary

- **AVC record**: an SELinux access-vector denial in the Talos `auditd`
  log, counted by Vector as `vector_audit_records_total{type="AVC", node}`.
  In permissive mode it records an access enforcing would refuse; in
  enforcing mode it records a refusal.
- **Cause**: one distinct denial: source context, target context, class
  and permission, with the process name (`comm`) that points to the
  workload.
- **Ready node**: a node with no AVC record for 7 days while Vector
  scraped it, `selinux:ready_to_enforce{node}` 1.
- **Enforcing schematic**: the Image Factory schematic of the nodes (the
  `turingrk1` overlay, `iscsi-tools`, `tailscale`) plus
  `customization.extraKernelArgs: [enforcing=1]`.
- **Flip**: the pull request that gives one node the enforcing schematic,
  then `task talos:apply -- <node>` and `task talos:upgrade -- <node>`,
  which boot it.
- **CI cluster**: the QEMU Talos cluster of the `talos-upgrade` CI job
  (`scripts/ci/talos-upgrade-rehearsal.sh`), one control plane and one
  worker on the Image Factory's empty schematic.

## Requirements

### Requirement 1: Readiness per node is a number

**User story:** As the operator, I want each node's readiness for enforcing
read from one series, so the gate is a query and not a judgement.

#### Acceptance criteria

1. THE recording rule `selinux:ready_to_enforce{node}` SHALL be 1 only WHEN
   no AVC record was counted on that node in the last 7 days, a counter
   series that appeared once and never changed included, AND Vector on
   that node was scraped for at least 99% of the 7 days, a missing target
   counted as down (`selinux:vector:up{node}`, 0 for a node of
   `node_uname_info` without an `up{job="monitoring/vector"}` series), AND
   that series holds at least 99% of 7 days of samples; 0 otherwise, one
   series per node. (promtool cases in `tests/prometheus/audit_test.yaml`:
   no AVC series and Vector up for 7 days gives 1; a series that appears
   once at 1 gives 0 for 7 days; a series that rose and vanished inside
   the window gives 0; Vector `up` 0 for a day gives 0; the Vector target
   absent for a day gives 0; under 7 days of history gives 0)
2. THE recording rule `selinux:enforcing{node}` SHALL be 1 for a node whose
   `node_selinux_current_mode` is 1, joined to the node name through
   `node_uname_info`, and 0 for a permissive one. (promtool case; a live
   read after the merge returns 4 series at 0)
3. `scripts/selinux-avc-report.sh` SHALL list the causes per node from
   `talosctl logs auditd`, with a count each, and no file path or file
   name. (`tests/bash/test_selinux_avc_report.sh` on a recorded fixture)

### Requirement 2: Every cause fixed or tracked

**User story:** As the operator, I want each denial either removed at its
cause or tracked as an issue, so enforcing refuses nothing the household
uses.

#### Acceptance criteria

1. EACH cause the report lists SHALL become a fix in git (a mount option,
   a chart value, a Talos version), or an issue labelled `blocked` with
   the upstream report linked when the fix is not ours (the Talos policy,
   an extension). (the task's pull request lists each cause and its
   outcome)
2. THE fix SHALL NOT be a custom SELinux policy, `chcon` inside a volume or
   dropping the records in Vector. (review of the diff)
3. WHERE a fix sets `seLinuxOptions` on a pod, THE workload SHALL get a
   PolicyException for `disallow-selinux` in `policies/kyverno/exceptions/`
   naming the reason, as that policy admits only the `container_*` types.
   (`scripts/ci/kyverno.sh`)
4. EVERY NFS PersistentVolume SHALL carry the mount option
   `context=system_u:object_r:ephemeral_t:s0` once #1117 has moved every
   NFS mount to a claim. (repo-policy rule `nfs-selinux-label`, its test in
   `tests/test_repo_policy.py`; after the restarts, for one pod per
   workload group, `talosctl -n <ip> read /proc/mounts` on the pod's node
   shows the volume's line with the option)
5. WHEN the operator accepts the default for `immich-data`, ITS
   PersistentVolume SHALL carry the same option, set by
   `scripts/pv-selinux-label.sh`, with a ZFS snapshot of its zvol taken the
   same day and a restic snapshot of the library under 24 h old before the
   change. (`tests/bash/test_pv_selinux_label.sh`; the snapshot names in the
   pull request; `talosctl -n <ip> read /proc/mounts` on the node of
   `immich-server` shows the volume's line with the option)

### Requirement 3: Enforcing proven in CI before any node

**User story:** As the operator, I want enforcing booted and exercised on a
throwaway cluster first, so the nodes only meet a mode CI has run.

#### Acceptance criteria

1. THE CI cluster SHALL boot in the mode of the base branch and upgrade
   to the mode of the pull request: enforcing WHEN any node in
   `talos/talconfig.yaml` carries `enforcing=1`; and permissive to
   enforcing WHEN the pull request changes the rehearsal before the first
   flip, or a manual run names `selinux: enforcing`.
   (`scripts/ci/talos-upgrade-rehearsal.sh plan` prints both modes;
   `talosctl get securitystate` in `verify` reads `enabled, enforcing` on
   both CI nodes)
2. IN enforcing mode THE `verify` stage SHALL pass its existing checks
   (nodes Ready, Cilium OK, the smoke Service and the Gateway answer, the
   metrics firewall holds) and SHALL fail on any `avc:` line in
   `talosctl logs auditd` of either CI node that matches no line of
   `ci/talos-rehearsal/avc-known.txt`. Each line of that file is one
   cause (source context, target context, class, permission) and the URL
   of its open issue labelled `blocked`. WHEN the pull request is a flip
   (it changes the kernel arguments of a node in `talos/talconfig.yaml`,
   which `plan` reports; the first flip prints
   `selinux permissive -> enforcing`), THE file SHALL be empty. (the
   `talos-upgrade` job of the pull request; `verify` prints each line it
   matched or failed on)
3. WHILE the CI cluster runs permissive, THE smoke SHALL mount the
   runner's NFS export through a PersistentVolume with the `context=`
   option and one without, on one node, and write and read a file through
   each (two mounts of one export with different contexts coexist). The
   pod of the unlabelled mount is a Job that the smoke deletes, with its
   PersistentVolume and claim, before `upgrade`. WHILE the CI cluster
   runs enforcing, THE smoke SHALL create only the labelled
   PersistentVolume. `verify` SHALL read the file back through the
   labelled mount after the upgrade. (the `talos-upgrade` job)
4. THE `talos-upgrade` job SHALL run on a pull request that changes the
   kernel arguments of any node in `talos/talconfig.yaml`. (the `plan`
   output of the first flip's pull request: `rehearse=true`,
   `selinux permissive -> enforcing`)

### Requirement 4: Node by node, worker first

**User story:** As the operator, I want one node at a time in enforcing,
with the worker first, so a mistake costs one node for one boot.

#### Acceptance criteria

1. A flip SHALL give one node a schematic override in
   `talos/talconfig.yaml` and change nothing else under `talos/`, except
   the last flip, which makes the enforcing schematic the default and
   removes the overrides, with the node IDs unchanged;
   `scripts/ci/talos-validate.sh` SHALL pin both schematic IDs and the
   node each applies to. (the `talos` CI job; review of the diff)
2. A flip SHALL open only WHEN its node's `selinux:ready_to_enforce` is 1,
   every node runs `talosVersion` of `talos/talconfig.yaml`, tuppr's
   `TalosUpgrade` is not rolling out, `talos_config_drift` is 0 on every
   node, and etcd has 3 healthy members. (the flip pull request quotes the
   queries, their values and the time, and the last line of a manual
   `talos-drift` run ([docs/talos.md, Drift check](../../../docs/talos.md#drift-check)):
   `talos-drift: 0 node(s) differ from main`)
3. FOR EACH monthly CronJob (the restic prunes on the 1st,
   `backup-verify-paperless` on the 3rd), THE flip pull request SHALL show
   that its last run fell inside the node's AVC-free stretch, or that it
   runs the image and mounts the volume types of a job that ran inside
   the 7 days. (the flip pull request lists each with its last run)
4. THE order SHALL be `homelab-w-1`, `homelab-cp-2`, `homelab-cp-3`,
   `homelab-cp-1`; the next flip SHALL wait 7 days after the worker's and
   48 hours after a control plane's, with no `SELinuxDenied` in between.
   (the next flip pull request links the previous one)
5. A flip SHALL run Monday to Friday, 09:00-16:59 Europe/Zurich, after
   `task talos:etcd-snapshot`,
   `scripts/maintenance-silence.sh node/<node> 1h "<PR>"` and
   `kubectl cordon <node>` (admin kubeconfig; it also keeps
   node-autorecover off that node), through `task talos:apply -- <node>`
   (the new `install.image`, no reboot) and then
   `task talos:upgrade -- <node>`, and SHALL end with
   `kubectl uncordon <node>` once the node is Ready. (the flip pull
   request's after-boot comment)
6. AFTER the boot, THE runner SHALL record: `talosctl get securitystate`
   reads `enabled, enforcing`; `talosctl -n <ip> read /proc/cmdline`
   contains `enforcing=1`; the node is Ready; every pod on it Running or
   Completed, the democratic-csi node plugin among them;
   `talosctl -n <ip> read /proc/mounts` shows one iSCSI line and, where a
   pod on the node mounts NFS, one NFS line, each with
   `context=system_u:object_r:ephemeral_t:s0` (every mount is new after
   the reboot); `talosctl version` answers over the LAN and the tailnet;
   a manual `talos-drift` run
   ([docs/talos.md, Drift check](../../../docs/talos.md#drift-check))
   prints `homelab-<node> (<ip>) matches main`;
   no AVC record from the node for 60 minutes. (the after-boot comment)

### Requirement 5: A way back from every flip

**User story:** As the operator, I want a flip undone in one boot, so a
denial is an incident and not an outage.

#### Acceptance criteria

1. EVERY flip pull request SHALL carry a `## Rollback` section: on a booted
   node that misbehaves, `talosctl -n <ip> rollback` (the previous boot
   slot, permissive), then the `git revert` of the flip and
   `task talos:apply -- <node>` so the machine config matches `main`; on
   a failed boot, the automatic A/B fallback, read on the UART
   (`tpi uart`); on a node that booted enforcing but answers no
   `talosctl`: if the worker flip recorded the GRUB menu on the UART,
   `tpi --host turingpi.local uart -n <slot> set --cmd <key>` at the menu
   to choose the previous entry, else the reflash of
   `docs/runbooks/node-replacement.md`. (review of the pull request)
2. THE rollback SHALL depend only on the admin `talosconfig` over the LAN
   and the BMC: not on Kubernetes, Argo CD, Keycloak or the tailnet.
   (review)
3. WHEN a denial breaks an app after a flip, THE runner SHALL roll the
   node back first and look for the cause after. (the runbook
   `docs/runbooks/alerts/SELinuxDenied.md`)

### Requirement 6: Denials on an enforcing node are seen

**User story:** As the operator, I want a refusal on an enforcing node
listed with its runbook, so a broken access is found before the
household reports it.

#### Acceptance criteria

1. WHEN a node with `selinux:enforcing` 1 logs an AVC record (an increase,
   or a new counter series) within 10 minutes, `SELinuxDenied{node}` SHALL
   fire, `severity: warning`, `action: review`, with `runbook_url`
   `https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/SELinuxDenied.md`,
   the page linked from `docs/runbooks/alerts/README.md`. (promtool cases:
   a denial on an enforcing node fires, on a permissive node does not;
   repo-policy `alert-runbooks`; the line
   `null alertname=SELinuxDenied severity=warning node=homelab-w-1` in
   `tests/alertmanager/routes.txt`, `scripts/ci/alertmanager-test.sh`)
2. `AuditAVCRateHigh` SHALL count only nodes whose `selinux:enforcing` is
   not 1 (`... > 10 unless on (node) selinux:enforcing == 1`), as
   `SELinuxDenied` covers enforcing nodes. (the existing cases of
   `tests/prometheus/audit_test.yaml` pass; a new case: silent on an
   enforcing node)
3. AFTER the last flip, `SELinuxNotEnforcing{node}` SHALL fire WHEN a node
   reports `selinux:enforcing` 0 for 30 minutes (a rollback boot or a
   reflash), `severity: warning`, `action: review`, with `runbook_url`
   `https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/SELinuxNotEnforcing.md`,
   linked from `docs/runbooks/alerts/README.md`. (promtool case;
   repo-policy `alert-runbooks`; its `null` line in
   `tests/alertmanager/routes.txt`, `scripts/ci/alertmanager-test.sh`)
4. AN app that a denial breaks SHALL page through its existing alerts
   (`SLOErrorBudgetBurnFastPersistent`, `ArgoCDAppStillDegraded`, the
   backup pages); no new page. (review of the rule labels)

### Requirement 7: Documentation follows the state

**User story:** As the operator, I want the docs to say which node runs in
which mode, so nobody has to read the kernel command line to know.

#### Acceptance criteria

1. THE "SELinux" section of `docs/talos.md` SHALL list the mode of each
   node and every open upstream cause, updated by each flip and by task 6;
   `docs/decisions.md` (SELinux labels on CSI volumes),
   `docs/runbooks/pv-selinux-label.md` and `docs/observability.md` SHALL
   change in the task that changes what they describe; the planned
   SELinux line of `docs/threat-model.md` SHALL become its current state
   in the last flip. (review of each pull request)
2. THE closing pull request SHALL fold the requirements that hold into
   [platform-talos](../platform-talos/) and the decisions into
   `docs/decisions.md`. (README "Closing a change spec")

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| `immich-data` label | **Proposed, awaiting the operator:** yes. The PersistentVolume gets `context=system_u:object_r:ephemeral_t:s0` through `scripts/pv-selinux-label.sh`, then Immich restarts; no file is written. On a weekday, with a fresh ZFS snapshot of its zvol and a restic snapshot under 24 h, as its own task (task 5). | Without it, Immich's writes to the photo library are refused on any node in enforcing mode. `immich-server` prefers the worker but may run on any node, so no node can flip. |
| How the mode is set | `enforcing=1` in the schematic's `extraKernelArgs`, one node override at a time | The mechanism the Talos SELinux page names; tuppr keeps each node's schematic, so version upgrades do not undo it ([design](design.md#the-switch)) |
| Gate | 7 days without an AVC record per node; monthly CronJobs shown separately | Permissive mode logs what enforcing would refuse. 7 days cover the daily and weekly jobs (the restore tests run on Saturday and Sunday); the monthly prunes share their image and volumes with the daily restic backups |
| Order | `w-1`, `cp-2`, `cp-3`, `cp-1` | The worker first: losing it loses no etcd member. Then the control planes, the one with the most denials on 2026-12-23 last |
| Soak | 7 days after the worker, 48 hours after each control plane | The worker's week covers a full cycle of CronJobs; the control planes already passed the same 7-day gate |
| Window | Monday to Friday, 09:00-16:59 Europe/Zurich | Node work (run-conventions) |
| Alert class | `SELinuxDenied` and `SELinuxNotEnforcing` are `action: review` | A person fixes a label within days; an app a denial breaks already pages |
| Upstream causes | An issue labelled `blocked` and a report upstream; no flip while one is open for that node. A cause the CI cluster shows goes in `ci/talos-rehearsal/avc-known.txt` with its issue, so task 3 merges; a flip needs that file empty. If one is still open 30 days after task 6 merges, every task not ticked at that point, task 4 included, moves to that issue (the procedure and links to this design at the closing commit), and task 11 closes the spec | Talos documents that extensions do not support enforcing yet; we do not fork the policy. Blocked work is an issue, not an unticked task. Rejected: task 3 waiting for upstream (a red rehearsal for a cause we cannot fix) |
| node-autorecover during a flip | Off for the flipped node, by the cordon | The window is attended and a hung boot is read on the UART; a power cycle of a boot Talos marked good comes back enforcing, so it would not help |

## Out of scope

- A custom or extended SELinux policy, loaded or compiled here.
- AppArmor, Secure Boot, `STATE` and `EPHEMERAL` encryption
  ([threat-model.md](../../../docs/threat-model.md#accepted-not-planned)).
- Moving NFS mounts to claims and Plex and Jellyfin read-only (#1117).
- Encrypting the storage traffic (#1855).
- Tetragon enforcement and runtime detections (the [security](../security/)
  area).
