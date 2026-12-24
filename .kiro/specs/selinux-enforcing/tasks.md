# Tasks: selinux-enforcing

One PR per task, in order unless a task says otherwise, each `Spec: selinux-enforcing#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks 5 and 6 may merge before
task 4 while #1117 is open; task 7 waits for all three. Tasks marked **live** change the
nodes or restart apps: Monday to Friday, 09:00-16:59 Europe/Zurich, after
`scripts/maintenance-silence.sh` on the narrowest target, with an etcd
snapshot (`task talos:etcd-snapshot`) before node work. Backups follow the
24 h freshness rule, except `immich-data` (task 5), which gets a fresh ZFS
snapshot of its zvol. Live reads use the admin `talosconfig` and the
read-only kubeconfig. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it; every task here is outside the
CI-strong areas. Requirement numbers in brackets.

- [ ] 1. `feat(scripts): SELinux denial report per node`. Areas:
      `scripts/`, `tests/`. Model: claude-opus-5.5 high.
      Files: `scripts/selinux-avc-report.sh`
      ([design, Attribution script](design.md#attribution-script)),
      `tests/bash/test_selinux_avc_report.sh` with a recorded fixture
      (contexts and process names only, no file names).
      Check: the bash test; one live run on all four nodes, its table in
      the pull request in place of
      [Today's denials](design.md#todays-denials), each row with its
      planned fix. [1.3, 2.1]
- [ ] 2. `feat(monitoring): SELinux readiness and denial alerts`. Areas:
      `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: group `audit.selinux` in
      `platform/kube-prometheus-stack/routes/audit-records.yaml`
      ([design, The readiness gate](design.md#the-readiness-gate),
      [Alerts](design.md#alerts)) without `SELinuxNotEnforcing`;
      `AuditAVCRateHigh` limited to nodes not enforcing, its description
      with the NFS case; the six readiness cases, the
      `selinux:enforcing` case, the `SELinuxDenied` cases and the
      `AuditAVCRateHigh` case on an enforcing node in
      `tests/prometheus/audit_test.yaml`;
      `docs/runbooks/alerts/SELinuxDenied.md` and its line in
      `docs/runbooks/alerts/README.md` ("Not urgent");
      `null alertname=SELinuxDenied severity=warning node=homelab-w-1` in
      `tests/alertmanager/routes.txt`; the audit records section of
      `docs/observability.md`; the review table in `docs/sre.md`.
      Check: `scripts/ci/promtool-check.sh`;
      `scripts/ci/alertmanager-test.sh`; repo-policy `alert-runbooks`;
      after the sync, 4 `selinux:ready_to_enforce` and 4
      `selinux:enforcing` series, all 0. [1.1, 1.2, 5.3, 6.1, 6.2, 6.4]
- [ ] 3. `ci(talos): rehearse SELinux enforcing and NFS mounts`. Areas:
      `scripts/ci/`, `ci/`, `.github/`, `docs/`. Model: claude-opus-5.5
      high.
      Files: `scripts/ci/talos-upgrade-rehearsal.sh` (modes in `plan`,
      `create` and `upgrade`, the NFS check in `smoke`, the SELinux checks
      in `verify`; [design, CI rehearsal](design.md#ci-rehearsal)),
      `ci/talos-rehearsal/nfs.yaml` (in permissive mode the labelled
      PersistentVolume with its pod and the unlabelled one with a Job,
      the Job, PV and claim deleted before `upgrade`; in enforcing mode
      the labelled one only), `ci/talos-rehearsal/avc-known.txt` (one line
      per cause: source, target, class, permission, the URL of its open
      `blocked` issue; empty on a flip, which `plan` checks), the
      `nfs-kernel-server` install in the `talos-upgrade` job and the
      `selinux` input of `workflow_dispatch` in
      `.github/workflows/ci.yaml`, `docs/talos.md` ("Upgrades", step 2).
      Check: the `talos-upgrade` job of the pull request rehearses
      `permissive -> enforcing` and passes: `verify` reads the file back
      through the labelled mount and fails on no `avc:` line. A refusal
      ours to fix (the Cilium chart) moves to task 6, whose pull request
      merges first, proven by a manual run of this branch. A cause that is
      Talos's (such as the kubelet's NFS mount, `init`, a kernel worker)
      gets its upstream report and `blocked` issue now, as task 6
      describes, and a line in `avc-known.txt`; the pull request lists
      each line. The kubelet-to-CSI path is not in CI (no CSI driver); the
      7-day gate and task 7 prove it. [3.1, 3.2, 3.3]
- [ ] 4. `feat(storage): SELinux label on the NFS volumes` (**live**),
      after the last move of #1117. Areas: `infrastructure/`,
      `scripts/ci/`, `tests/`, `deploy/`, `docs/`. Model: claude-opus-5.5
      high.
      Files: `context=system_u:object_r:ephemeral_t:s0` in `mountOptions`
      of every PersistentVolume in `infrastructure/nfs-storage/`
      ([design, NFS volumes](design.md#nfs-volumes)); repo-policy rule
      `nfs-selinux-label` in `scripts/ci/repo_policy.py` with its test in
      `tests/test_repo_policy.py`; `deploy/` from `task render`;
      `docs/decisions.md` ("SELinux labels on CSI volumes" covers NFS),
      `docs/runbooks/pv-selinux-label.md`.
      Live: after the sync, restart each workload group on the exports
      (books, theater, Immich's local backup at its next run,
      backup-verify at its next run), silenced per namespace.
      Check: for one pod per workload group, `talosctl -n <ip> read
      /proc/mounts` on the pod's node shows the volume's line with the
      option;
      the report shows no row 1 on any node 24 h later. [2.4]
- [ ] 5. `feat(immich): SELinux label on immich-data` (**live**), only once
      the operator accepts the default. Areas: `scripts/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Files: the refusal removed from `scripts/pv-selinux-label.sh` and
      from `tests/bash/test_pv_selinux_label.sh`,
      `docs/runbooks/pv-selinux-label.md` (an `immich-data` section with
      its preconditions), `docs/decisions.md` (the exception removed),
      `docs/threat-model.md` (the "still unlabelled" note removed).
      Live: [design, immich-data](design.md#immich-data): the ZFS
      snapshot and the restic snapshot named in the pull request, then
      the label and the restart of `immich-server`.
      Check: the PV's `mountOptions`; `talosctl -n <ip> read
      /proc/mounts` on the node of `immich-server` shows the volume's line
      with the option; an upload and a photo opened; no row 2 in the
      report 24 h later.
      If the operator declines: this task and tasks 7 to 10 move to one
      issue labelled `deferred`; once task 6 has merged, every task not
      ticked at that point, task 4 included, moves to that issue, and
      task 11 closes the spec. [2.5]
- [ ] 6. `fix(platform): SELinux denials of the platform pods` (**live**
      for a Cilium change). Areas: `infrastructure/`, `platform/`,
      `policies/kyverno/`, `docs/`. Model: claude-opus-5.5 high.
      One PR per chart changed (Cilium, node exporter, Tetragon), each
      `Spec: selinux-enforcing#6`; the task is ticked with all of them.
      Files: per cause in rows 3 to 11 of the report, and any row tasks 4
      and 5 did not remove, the fix of
      [design, Platform pods](design.md#platform-pods) and
      [Extensions and Talos](design.md#extensions-and-talos): a chart
      value (`infrastructure/cilium/values.yaml`; for node exporter,
      `prometheus-node-exporter.defaultArgs` in
      `platform/kube-prometheus-stack/values.yaml`, confirmed first with
      `helm show values` of the `prometheus-node-exporter` subchart of
      kube-prometheus-stack 96.9.4, set to the full list of both filters
      with the `k8s_conf_t` mount points added to the
      `--collector.filesystem.mount-points-exclude` regex, not a second
      flag in `extraArgs`, the exact list in the PR;
      the Tetragon values in `platform/tetragon/`), a PolicyException
      only where a `seLinuxOptions` type is the fix; a "SELinux" section
      in `docs/talos.md` with the mode per node and each open upstream
      cause.
      Live (Cilium): Monday to Friday, 09:00-16:59 Europe/Zurich, after
      `scripts/maintenance-silence.sh cluster 30m "<PR>"` (every agent
      restarts at the sync).
      Outside git: one report upstream per cause that is Talos's, and one
      issue here labelled `blocked`, `area/platform`, on the board. If
      one is still open 30 days after this task merges, every task not
      ticked at that point, task 4 included, moves to it (body: the
      procedure and links to this spec's design at the closing commit),
      and task 11 closes the spec.
      Check: the pull requests list every cause and its outcome; after a
      Cilium change, `kube-system/cilium` 4/4 Ready and `GatewayDown`
      silent; after a node exporter change, the `node_filesystem_*`
      series of each node still present; a manual `ci` run of the branch
      with `selinux: enforcing` passes the `talos-upgrade` job (when task
      6 goes before task 3, the run is of task 3's branch with task 6's
      change on top); the readiness series of each node, read 7 days
      after the merge or after the upstream fix reaches the nodes.
      [2.1, 2.2, 2.3, 7.1]
- [ ] 7. `feat(talos): SELinux enforcing on homelab-w-1` (**live**). Areas:
      `talos/`, `scripts/ci/`, `docs/`. Model: claude-opus-5.5 high.
      Files: the enforcing schematic as an override on `homelab-w-1` in
      `talos/talconfig.yaml` ([design, The switch](design.md#the-switch)),
      registered with the Image Factory; both IDs and their node lists in
      `scripts/ci/talos-validate.sh`; `docs/talos.md` ("Image" and the
      SELinux section).
      Gate: Requirements 4.2 and 4.3, quoted in the pull request; no open
      `blocked` issue of task 6 for this node; `ci/talos-rehearsal/avc-known.txt`
      empty.
      Live (admin kubeconfig): `kubectl annotate talosupgrade cluster
      tuppr.home-operations.com/suspend="true"` if not suspended,
      `task talos:etcd-snapshot`,
      `scripts/maintenance-silence.sh node/homelab-w-1 1h "<PR>"`,
      `kubectl cordon homelab-w-1` (node-autorecover off for it),
      `task talos:apply -- homelab-w-1`,
      `task talos:upgrade -- homelab-w-1` with the boot captured on the
      UART (`tpi --host turingpi.local uart -n 4 get` during the reboot),
      `kubectl uncordon homelab-w-1` once Ready, a manual `talos-drift`
      run ([docs/talos.md, Drift check](../../../docs/talos.md#drift-check)),
      the suspension restored to what it was.
      Check: the after-boot comment of Requirement 4.6, which also records
      whether the GRUB menu showed on the UART (Requirement 5.1 depends
      on it); `## Rollback` of Requirement 5.1 in the body. [3.1, 3.2,
      3.4, 4.1-4.6, 5.1, 5.2, 7.1]
- [ ] 8. `feat(talos): SELinux enforcing on homelab-cp-2` (**live**), 7
      days after task 7 with no `SELinuxDenied`. Areas: `talos/`,
      `scripts/ci/`, `docs/`. Model: claude-opus-5.5 high.
      As task 7 for `homelab-cp-2`, plus etcd 3/3 healthy before and
      after (`talosctl -n 192.168.1.238 etcd status`). [4.1-4.6, 5.1, 5.2,
      7.1]
- [ ] 9. `feat(talos): SELinux enforcing on homelab-cp-3` (**live**), 48
      hours after task 8 with no `SELinuxDenied`. As task 8 for
      `homelab-cp-3` (`192.168.1.239`). Model: claude-opus-5.5 high.
      [4.1-4.6, 5.1, 5.2, 7.1]
- [ ] 10. `feat(talos): SELinux enforcing on homelab-cp-1` (**live**), 48
      hours after task 9 with no `SELinuxDenied`. As task 8 for
      `homelab-cp-1` (`192.168.1.247`), plus `SELinuxNotEnforcing` in
      `audit-records.yaml` with its promtool case,
      `docs/runbooks/alerts/SELinuxNotEnforcing.md` and its line in
      `docs/runbooks/alerts/README.md`, its `null` line in
      `tests/alertmanager/routes.txt` (checks:
      `scripts/ci/alertmanager-test.sh`, repo-policy `alert-runbooks`);
      the nodes' default schematic in `talos/talconfig.yaml`
      becomes the enforcing one and the overrides go; the planned SELinux
      line of `docs/threat-model.md` becomes the current state. Areas:
      `talos/`, `scripts/ci/`, `platform/`, `tests/`, `docs/`. Model:
      claude-opus-5.5 high. [4.1-4.6, 5.1, 5.2, 6.3, 7.1]
- [ ] 11. `docs(spec): close selinux-enforcing`. Areas: `.kiro/specs/`,
      `docs/`. Model: claude-opus-5.5 medium.
      Fold the requirements that hold into
      [platform-talos](../platform-talos/) (Requirement 6 widened to
      enforcing, NFS and the gate), the decisions with their rejected
      options into `docs/decisions.md`; point every link at the new
      places; delete the directory and give it a closed line in the
      index, per README "Closing a change spec" (never `status: done`).
      The pull request closes #737. [7.2]

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 3: two major,
two minor findings, no blocker). Both majors are CI rehearsal rules:
task 3 settles them, and task 7 (the first flip) does not start before.

- A flip must change the CI cluster's mode (major; task 3, Requirements
  3.1 and 3.4). A flip PR changes only `talos/talconfig.yaml`, and
  `upgrade` reinstalls Talos only when the versions differ or
  `FORCE_TALOS=true`, so today the CI cluster would stay permissive.
  Design `plan`: "When the base and head modes differ, or the kernel
  arguments of a node change, `plan` sets `rehearse=true` and
  `force_talos=true`, so `upgrade` reinstalls at the same version with
  the head's schematic." Task 3 adds
  `tests/bash/test_talos_rehearsal_plan.sh`: a function `selinux_mode
  <talconfig>` and the decision on fixture pairs (permissive ->
  permissive, permissive -> enforcing through a node override with
  `enforcing=1`, enforcing -> enforcing), asserting `rehearse=true
  force_talos=true selinux permissive -> enforcing`, and that `plan`
  fails a flip while `avc-known.txt` has a line. It becomes a check of
  3.1 and 3.4.
- `avc-known.txt` stays empty once a node enforces (major; task 3,
  Requirement 3.2, design CI rehearsal, Decided defaults). "WHILE the
  base branch has a node in enforcing mode, `avc-known.txt` SHALL stay
  empty: `plan` fails any pull request that leaves a line in it. A
  Talos-own cause that CI shows then blocks that Talos change, with its
  upstream report and `blocked` issue." Rejected: lines allowed after
  the first flip, because tuppr would roll a known refusal onto
  enforcing nodes.
- The labelled NFS mount in enforcing mode (minor; tasks 3 and 4).
  Today `kubelet_t -> network_fs_t` `filesystem` mount denials show on
  cp-1 and cp-3. The design states why the labelled mount should pass:
  with `context=`, the kernel checks `relabelfrom`, `relabelto` and
  `mount` against the given context, the checks the iSCSI mounts with
  the same option pass today. If CI shows otherwise: "WHILE the base is
  permissive and the labelled mount is refused by a cause listed in
  `avc-known.txt`, `verify` prints `known: <line>` for the read-back
  instead of failing. The flips stay blocked by the non-empty file."
- The GRUB rollback key (minor; task 7, Requirement 5.1). `tpi uart set
  --cmd` sends a string, and GRUB entries take arrow keys and Enter.
  Task 7's after-boot record says whether the menu shows and which
  `--cmd` input moves to and boots the previous entry, or that none
  exists; 5.1 then names that input or goes straight to the reflash.
