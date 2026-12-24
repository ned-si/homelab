# Tasks: lean-audit-policy

One PR per task, in order, each `Spec: lean-audit-policy#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 are **live**: after
the merge the run applies the patch to each control plane, the same day,
on a weekday between 09:00 and 16:59 Zurich, with an etcd snapshot first,
each node silenced and cordoned while it is applied, and `/readyz` checked
before the next ([design, Rollout](design.md#rollout)). Task 2 starts at
least 24 hours after task 1's rollout. Defaults:
[requirements.md](requirements.md#decided-defaults). Model and effort per
[agent-models.md](../../steering/agent-models.md): every task touches
`talos/` or `scripts/ci/` or is a live change, so every task is on Opus.

- [ ] 1. The lean policy (**live**, node work on the three control planes).
      Areas: `talos/`, `scripts/ci/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `talos/patches/apiserver-audit.yaml` (the
      `KubeAuditPolicyConfig` of [design, The policy](design.md#the-policy)
      and a `KubeAPIServerConfig` with `audit-log-compress: "true"`), its
      line under `controlPlane.patches` in `talos/talconfig.yaml` with a
      one-line comment, the invariants in `scripts/ci/talos-validate.sh`
      and the patch in `PATCHES_CP` plus the `audit` check in
      `scripts/ci/talos-upgrade-rehearsal.sh` ([design, CI](design.md#ci)),
      the "Machine config" and "Validation" bullets in `docs/talos.md`.
      Check: `scripts/ci/talos-validate.sh` passes locally and in the
      `talos` job; the `talos-upgrade` job runs and passes its `audit`
      check, including `--audit-log-compress=true` in the static pod;
      before the rollout, `kubectl get talosupgrade cluster` is `Pending`
      or `Completed`; after the rollout, every control plane answers `/readyz`,
      `talosctl read` of `auditpolicy.yaml` shows the new rules, the last
      1,000 lines of cp-1's log hold no Lease, Event or `RequestReceived`
      event, a rotated file ends in `.gz`, and the manual `talos-drift`
      run reports 0 nodes differing. The PR records the `ls -l` before the
      rollout. [1, 2.1-2.3, 3.1, 5, 6.1]
- [ ] 2. Retention from a day's measurement, and the regression alert
      (**live**, node work on the three control planes). Areas: `talos/`,
      `scripts/ci/`, `platform/`, `tests/`, `docs/`. Model:
      claude-opus-5.5 high. Before writing: per control plane, from lines
      and the rotation size, not from compressed `ls -l` sizes
      ([design, Regression alert](design.md#regression-alert)), `B_node`
      (`104857600 / L_node` of the newest backup that starts after the
      apply, or bytes and lines of the current file's events since the
      apply) and `D_node = B_node x increase(apiserver_audit_event_total{job="apiserver", instance="<ip>:6443"}[24h]) / 1e6`
      over a 24-hour window after the apply; the threshold
      `T = floor(200e6 / max B_node)`; the share of the three service
      accounts people act through; and, from `talosctl ls -l`, the
      largest compressed backup `C`. If a `D_node` exceeds 200 MB a day,
      first add `None` rules for its top talkers and measure again
      ([design, Rotation and retention](design.md#rotation-and-retention)).
      Files: `audit-log-maxage: "30"`, `audit-log-maxsize: "100"` and
      `audit-log-maxbackup: "<n>"` in `talos/patches/apiserver-audit.yaml`,
      their invariants in `scripts/ci/talos-validate.sh` and the three
      static-pod `grep`s in the rehearsal's `audit` check;
      `KubeAuditLogVolumeHigh` in a new group `audit.apiserver` of
      `platform/kube-prometheus-stack/routes/audit-records.yaml` with the
      threshold `T` in the expression and the summary ([design, Regression alert](design.md#regression-alert)),
      its cases in `tests/prometheus/audit_test.yaml`, its line in
      `tests/alertmanager/routes.txt`,
      `docs/runbooks/alerts/KubeAuditLogVolumeHigh.md`, its row in
      `docs/runbooks/alerts/README.md` and in the review table of
      `docs/sre.md`. Check: the PR shows the measurement, the three
      `B_node` and `D_node`, `T`, `n = ceil(1.25 x 30 x D / 104.8576)`
      and the budget check `n x C + 100 MiB <= 1 GiB`; promtool and the Alertmanager
      route test pass; the rollout as in task 1, then `talosctl -n <ip>
      get staticpods kube-apiserver -o yaml` shows the three flags on each
      control plane; the alert is inactive after the rollout. [2.4, 3.2,
      3.3, 4, 5]
- [ ] 3. Docs and close. Areas: `docs/`, `.kiro/specs/`. Model:
      claude-opus-5.5 medium. Files: `docs/talos.md` ("Audit log" section,
      "Why it is like this"), `docs/threat-model.md` ([design,
      Docs](design.md#docs)); then the spec closes per
      [README, Closing a change spec](../README.md#closing-a-change-spec):
      the requirements that hold today folded into
      [platform-talos](../platform-talos/requirements.md) (a new
      requirement "The audit log is lean and local", each criterion naming
      its check), the decisions with their rejected options in
      `docs/talos.md` "Why it is like this", every
      `.kiro/specs/lean-audit-policy` link repointed, the directory
      deleted, the closed line in the index, `Closes #736`. Check:
      `talosctl -n 192.168.1.247,192.168.1.238,192.168.1.239 ls -l
      /var/log/audit/kube` sums under 1 GiB per control plane and holds
      every day since task 1's rollout; `grep -rn 'audit/kube' platform/
      apps/ infrastructure/` prints nothing; the hostPath list of
      Requirement 6.1 prints exactly
      `democratic-csi/iscsi-democratic-csi-node /`, `logging/vector
      /var/log/` and
      `monitoring/kube-prometheus-stack-prometheus-node-exporter /`;
      `docs/threat-model.md` carries the residual of [design, What can
      still read it](design.md#what-can-still-read-it); repo policy `spec-lifecycle` is
      green; `KubeAuditLogVolumeHigh` has not fired since task 2.
      [3.3, 6; all]

The last task closes the spec and #736.

## To settle at implementation

Open points from the spec review (2026-12-23, two nits). Neither changes
what the policy keeps or drops.

- CronJobs in the hostPath check (task 3, Requirement 6.1). The check
  lists `ds,deploy,sts` only; no CronJob or Job had a hostPath on
  2026-12-23. Extend it to `kubectl get ds,deploy,sts,cronjob -A -o json
  | jq -r '.items[] | .metadata.namespace + "/" + .metadata.name + " " +
  ((.spec.jobTemplate.spec.template.spec.volumes //
  .spec.template.spec.volumes)[]? | select(.hostPath) | .hostPath.path |
  select(...same filter...))' | sort`. The expected output stays the
  same three lines.
- One compression ratio (task 2, when the measured figures replace the
  simulated ones). requirements.md Decided defaults says "14 to 23
  times", the design table gives 19, 15 and 23. Write "15 to 23 times",
  or give the design table one decimal if cp-2's ratio was 14.x.
