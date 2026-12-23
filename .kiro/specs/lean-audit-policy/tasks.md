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
      claude-opus-5.5 high. Before writing: per control plane, the audit
      volume over at least 24 hours (`talosctl ls -l` sizes and times, and
      `increase(apiserver_audit_event_total{job="apiserver"}[1d])` over
      the same window), `B_node` for each of the three and the threshold
      `T = floor(200e6 / max B_node)`, the share of the three service
      accounts people act through, and the largest compressed backup; if one exceeds
      200 MB a day, first add `None` rules for its top talkers and measure
      again ([design, Rotation and retention](design.md#rotation-and-retention)).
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
      `B_node`, `T`, `n` and the budget check `n x C + 100 MB <= 1 GiB`; promtool and the Alertmanager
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
      every day since task 1's rollout, with directory `0700`, files
      `0600` and owner 65534; `grep -rn 'audit/kube' platform/ apps/
      infrastructure/` and `grep -rn 'path: /var/log/audit' platform/
      apps/ infrastructure/` print nothing; Vector's container
      `capabilities.drop` is `["ALL"]`; repo policy `spec-lifecycle` is
      green; `KubeAuditLogVolumeHigh` has not fired since task 2.
      [3.3, 6; all]

The last task closes the spec and #736.
