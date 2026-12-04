# Tasks: canary-tokens

One PR per task, in this order, each `Spec: canary-tokens#<n>`, merged with
`scripts/pr-merge.sh` from an up-to-date worktree; CI is the gate. Rebase
before each merge; other runs deploy at the same time, and their work is
never reverted here. Tasks marked **live** create or plant a decoy: they
merge only on weekdays 08:00-21:00Z, one at a time. Before the merge, the
agent runs `scripts/canary-drill.sh <canary> --marker-only`, so a touch
during rollout pages as a drill. If `pr-merge.sh` has not returned 60
minutes after that marker, re-run `--marker-only` (it does not touch).
Re-run it again as soon as `pr-merge.sh` returns merged; the 30-minute
check starts after that marker, so the rollout and the check sit inside
one 90-minute window. `scripts/pr-merge.sh` starts only before 19:00Z
(task 3: 17:00Z); if GitHub has not merged by 20:15Z (task 3: 18:15Z),
stop the script by its PID and run `gh pr merge <n> --repo
ned-si/homelab --disable-auto`, and the task waits for the next weekday.
After the sync, the 30-minute check and the drill run; the drill's
output (no values) is a comment on the PR, and the next live task starts
only after a passed drill. A drill that fails: the
cause in the PR, fixed in a new PR, the drill run again. Checks and drills
never read a decoy by name except through `scripts/canary-drill.sh`.
Requirement numbers in brackets. The spec PR itself comments the spec
path (`.kiro/specs/canary-tokens/`) on #1618, so the issue links the spec.

- [x] 1. `feat(security): CanaryTokenTouched alert, route and drill script`:
      `platform/kube-prometheus-stack/routes/canary-alerts.yaml` (the two
      recording rules, both `CanaryTokenTouched` rules, `CanaryDetectionBlind`
      with its `drill-stale` reason only (`audit` comes with the tailer in
      task 2, `aws` with the exporter loop in task 5: each fires on a
      missing metric, so it cannot ship before its source), as in [design, The alert](design.md#the-alert));
      the `ntfy-urgent` route and the receiver's templated headers with the
      `DRILL` and `[canary]` title parts in
      `platform/kube-prometheus-stack/values.yaml`; `tests/prometheus/canary_test.yaml`;
      `tests/alertmanager/routes.txt` lines for `drill=false` and
      `drill=true`, and the `scripts/ci/alertmanager-test.sh` expectations
      for the new `ntfy-urgent` route; `platform/canary-tokens/decoys.yaml`
      with its schema, the allowlist and no canary yet;
      `tests/test_canary_tokens.py` (schema, references, RBAC, the
      one-`drill-stale`-term-per-canary rule); `scripts/canary-drill.sh`
      ([design, Drills](design.md#drills)) and
      `tests/bash/test_canary_drill.sh`; `alertname!="CanaryTokenTouched"`
      in the `<namespace>` and `node/<node>` matchers of
      `scripts/maintenance-silence.sh` and `alertname!~"Watchdog|CanaryTokenTouched"`
      for `cluster`, with a case per target in
      `tests/bash/test_maintenance_silence.sh`; a comment at the
      alert-triage receiver (`platform/alert-triage/`) that its future
      route must leave `CanaryTokenTouched` out; `docs/runbooks/alerts/CanaryTokenTouched.md`,
      `docs/runbooks/alerts/CanaryDetectionBlind.md` and their README lines;
      `docs/sre.md` (PAGE Security row, quiet-hours exceptions, review
      table). Check: `ci` green; after the sync, the rules are loaded
      (`/api/v1/rules`), nothing of them fires, `amtool config routes test
      alertname=CanaryTokenTouched canary=kube-token drill=true` inside the
      Alertmanager pod answers `ntfy-urgent`,
      `alertmanager_notifications_total{receiver_name="ntfy-urgent"}`
      returns a series in Prometheus (checked before the PR opens as well;
      if the label is missing, the drill exits 6 by design, and task 2
      waits for a PR that gives the script another per-receiver count),
      and `scripts/canary-drill.sh kube-token --dry-run`
      refuses the unknown canary with exit 64. [3,
      4.2-4.8, 6.2, 6.6, 7.1, 7.2, 8, 9.2] (#2119)
- [x] 2. Dropped (2026-12-03): `feat(security): kube-system decoy token and
      audit tailer` merged, then reverted: on Talos the tailer needed a
      control-plane kubelet mount (#2127, closed) and a pod reading every
      API request, a bigger target than the decoy protects ([design,
      Overview](design.md#overview)). (#2124, #2129)
- [x] 3. **live** `feat(security): decoy tokens planted in exposed app pods`:
      `components/canary-plant/`; the component and the plant patch in the
      kustomizations of `mealie`, `paperless`, `books`, `home`, `theater`
      and `seerr`, and the chart values of `immich` (or Immich left out,
      recorded, as in [design, Tetragon](design.md#detection-tetragon-on-the-planted-files));
      `platform/tetragon/canary/canary-files.yaml`, the Tetragon
      kustomization and its `controls.yaml` entry; `pod-token` (`kinds: [read]`) and its plants in `decoys.yaml`; the
      read allowlist out of `decoys.yaml` and the test schema, and the two
      audit terms out of `canary:touches:active` (dropped with task 2); the plant checks in `tests/test_canary_tokens.py` (label,
      volume with `defaultMode` 0644, mount, `automountServiceAccountToken:
      false`, no pod running as `ops-admin`); `task render`; `docs/runbooks/canary-tokens.md`
      (decoys, the `pod-token` drill, response, rotation, the plant
      how-to, the never-touch list) and its README line; the never-touch
      line in the agents' standing rules (local, outside git); `docs/observability.md` (Runtime) and
      `docs/threat-model.md`. The rollout restarts the nine pods, Plex and
      Jellyfin included: `pr-merge.sh` started before 17:00Z; not merged
      by 18:15Z: stop it by its PID, `gh pr merge <n> --repo
      ned-si/homelab --disable-auto`, next weekday. Check: every planted pod Ready and every Application
      Synced and Healthy; each of the four Tetragon agents lists
      `homelab-canary-files` enabled (`tetra tracingpolicy list` by
      `kubectl exec`, allowed for this check only); no
      `homelab-canary-files` event in the 30 minutes after the rollout (an
      event is a false positive: exclude or drop that plant in a new PR
      first). The same PR: `docs/pentest/runbooks/internal.md` starts the
      run with `scripts/canary-drill.sh pod-token --marker-only`, renewed
      every 60 minutes while it lasts, and reports a found decoy as a
      finding; the pentest in the runbook's never-touch section.
      **Drill** `scripts/canary-drill.sh pod-token`. Passing: exit 0; `CanaryTokenTouched{canary="pod-token", drill="true"}` fired with
      one `kind="read"` series per plant (its namespace, workload and the
      `cat` binary); the decoy token authenticated as
      `system:serviceaccount:<ns>:ops-admin` and was refused (403) on
      secrets; no
      `drill="false"` series; one sent `ntfy-urgent` notification titled
      `DRILL CRITICAL: CanaryTokenTouched [pod-token]`, none failed. [1.3, 2.2, 2.3, 2.6,
      2.7, 5.1, 6.4, 6.6, 7.2, 9.1, 9.2, 10] (#2137)
- [x] 4. `feat(bootstrap): AWS decoy user and CloudTrail read`: in
      `bootstrap/aws-backup/main.tf`, `aws_iam_user.canary`
      (`ned-si-homelab-backups-admin`, tag `Purpose` naming the runbook)
      and `aws_iam_access_key.canary`, no policy; `cloudtrail:LookupEvents`
      and `account:ListRegions` in the metrics user's policy; the sensitive
      output `canary_access_key` (`id`, `secret`) in `outputs.tf`; the tofu
      guard in `tests/test_canary_tokens.py`; `scripts/canary-aws-seal.sh`
      and `tests/bash/test_canary_aws_seal.sh`; `docs/secrets.md` (the
      sealing step). Check: the PR's `tofu` plan adds two resources and
      changes one policy, destroys nothing; after the merge the `tofu`
      workflow applies green. [1.4, 2.5, 5.2, 7.3] (#2142)
- [x] 5. **live**, operator step `feat(security): AWS decoy key and CloudTrail polling`:
      the operator, in this task's worktree, runs `aws login --profile
      homelab` then `scripts/canary-aws-seal.sh`, which writes
      `platform/secrets/s3-backup-admin.sops.yaml`; the agent adds the
      `.example`, the generator entry, the `static` row in
      `ci/secret-rotation.tsv`, the CloudTrail loop in
      `platform/aws-exporter/exporter.py` with its tests in
      `tests/test_aws_exporter.py`, `CANARY_USER` and `CANARY_INTERVAL` in
      its deployment, `aws-key` (`kinds: [use]`) in `decoys.yaml`, the `reason: aws` terms of
      `CanaryDetectionBlind` with `absent(aws_canary_configured)` and the
      CI rule that requires it, `platform/canary-tokens/drill/aws-key-job.yaml`
      (a `batch/v1` Job, as in [design, Drills](design.md#drills)),
      `job_name!~"canary-drill-.+"` in the two restore-test event rules of
      `platform/kube-prometheus-stack/routes/automation.yaml` with a
      promtool case, the runbook's `aws-key` drill, `docs/threat-model.md`. Check:
      `aws_canary_configured` is 1, `aws_canary_last_success_timestamp_seconds`
      under 10 minutes old, at least 17 regions polled, no
      `aws_canary_key_events` series. **Drill** `scripts/canary-drill.sh
      aws-key`. Passing: exit 0; `CanaryTokenTouched{canary="aws-key",
      drill="true"}` fired with `kind="use"` (`GetCallerIdentity` and
      `ListBuckets` in `eu-central-1`) within 30 minutes; the drill Job completed and printed `arn:aws:iam::<account>:user/ned-si-homelab-backups-admin`
      and `AccessDenied` for `s3 ls`; no `drill="false"` series; sent
      `ntfy-urgent` notifications titled `DRILL CRITICAL: CanaryTokenTouched [aws-key]`,
      none failed. [1.4, 2.1, 2.4, 2.6, 2.7, 5.2-5.5, 7.4, 8.1, 9.2, 10.4] (#2164)
- [x] 6. `docs(specs): canary-tokens done`: the area spec
      [observability-alerting](../observability-alerting/) updated (the
      canary page, its route through quiet hours, the blind alert, a
      history line with the PRs of tasks 1 to 5); every task ticked with its
      PR; this spec `status: done` with `closed:`; the index in
      [../README.md](../README.md) moved to done; issue #1618 closed and
      its board item set to Done. Check: `ci` green (`spec-lifecycle`).
      [9] (#2180)
