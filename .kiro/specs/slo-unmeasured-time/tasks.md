# Tasks: slo-unmeasured-time

One PR per task, in order, each `Spec: slo-unmeasured-time#<n>`, merged
with `scripts/pr-merge.sh` in the day (07:00-21:00Z); CI is the gate. No
task writes to the cluster outside Argo CD. Model and effort per
[agent-models.md](../../steering/agent-models.md): `platform/` is always
Opus.

- [ ] 1. Latency counts unmeasured time as slow. Areas: `platform/`,
      `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `platform/kube-prometheus-stack/routes/slo.yaml` (the copies
      `slo:latency_gap_seconds` and `slo:latency_scrape_failed` in
      `homelab.slo.sli`, the five `slo:probe_slow:ratio_rate<w>` rules),
      `tests/prometheus/slo_test.yaml` (latency cases 1-5 of the
      [design, Testing](design.md#testing)), the `slo:latency*` panel
      descriptions of `platform/kube-prometheus-stack/dashboards/homelab-overview.json`,
      `docs/sre.md` (Latency), `docs/observability.md` (SLOs), `task render`.
      Before: record `slo:latency:ratio_rate30d` and
      `slo:latency_budget_remaining:ratio_rate30d` per app.
      Check: `scripts/ci/promtool-check.sh`, `task render:check`; after
      the sync, `homelab.slo.sli`, `-latency` and `-latency-long`
      `health: ok`, the figures within 1e-4 of the recorded ones, no new
      alert firing 15 minutes after the sync.
      [1, 3.1-3.3; acceptance 1-3]
- [ ] 2. Freshness counts a gap as stale only past 26 hours. Areas:
      `platform/`, `tests/`, `docs/`. Model: claude-opus-5.5 high.
      Files: `platform/kube-prometheus-stack/routes/backup-slo.yaml`
      (`slo:backup_age_seconds`, `slo:backup_fresh` from it,
      `slo:backup_gap_seconds`, `slo:backup_gap_fresh_seconds`, the
      ratio), `tests/prometheus/backup_slo_test.yaml` (freshness cases
      1-6; the existing `BackupNotFresh` cases unchanged), the
      `slo:backup_freshness*` panel description of
      `platform/kube-prometheus-stack/dashboards/homelab-data-protection.json`,
      `docs/backups.md` (Freshness), `docs/sre.md` (RPO),
      `docs/observability.md` (SLOs), `task render`.
      Before: record `slo:backup_freshness:ratio_rate30d` per target.
      Check: `scripts/ci/promtool-check.sh`, `task render:check`,
      `cd dashboard && go test ./...` (the databases card reads the
      ratio); after the sync, `homelab.backup-slo` `health: ok`, every
      target within 1e-4 of the recorded value, `slo:backup_age_seconds`
      present for every target with a last success, no new alert firing
      15 minutes after the sync.
      [2, 3.1-3.3; acceptance 1-3]
- [ ] 3. Close the spec. Areas: `.kiro/specs/`, `docs/`. Model:
      claude-opus-5.5 medium.
      Fold Requirements 1 and 2 into `observability-alerting`
      (Requirement 9, each criterion naming its check), the decisions
      with their rejected options into `docs/sre.md` "Why it is like
      this", repoint every `.kiro/specs/slo-unmeasured-time` link, delete
      the directory and give it a closed line in the index
      ([README](../README.md#closing-a-change-spec)). `Closes #2260`.
      Check: `python3 -m pytest tests/test_repo_policy.py -q`,
      `scripts/ci/repo-policy.sh`.
