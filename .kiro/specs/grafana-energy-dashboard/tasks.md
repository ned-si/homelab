# Tasks: grafana-energy-dashboard

One PR per task, in order, each `Spec: grafana-energy-dashboard#<n>`,
merged with `scripts/pr-merge.sh`; CI is the gate. Model and effort per
[agent-models.md](../../steering/agent-models.md): every task touches
areas outside the CI-strong ones and is written by claude-opus-5.5 high.
Task 3 syncs `home` without restarting Home Assistant; task 4 restarts it
and merges on a weekday during the day.

- [x] 1. Seal the reader's password and the tariff periods. (#2932)
      Files: `apps/secrets/ha-statistics-reader.sops.yaml`,
      `apps/secrets/energy-tariffs.sops.yaml`,
      `platform/secrets/grafana-datasource-ha-statistics.sops.yaml`, their
      `.example` templates, both `secret-generator.yaml`,
      `ci/secret-rotation.tsv`, `docs/secrets.md`.
      Check: `task lint:secrets`, `task secrets:leak-check`,
      `scripts/ci/secret_rotation.py coverage`; after the merge Grafana
      lists the datasource `ha-statistics`. [6]
- [x] 2. Network rules: Grafana and the setup Job to
      `home-assistant-postgresql` on 5432. (#2958)
      Files: `infrastructure/network-policies/70-home.yaml`,
      `88-monitoring.yaml`, their renders.
      Check: `task render:check`, `tests/test_home_energy.py`,
      `tests/test_security_controls.py`. [7]
- [x] 3. The role `ha_statistics_reader` and the Job
      `statistics-reader-setup`. (#2967)
      Files: `apps/home/database.yaml`, `apps/home/statistics-reader.yaml`,
      `apps/home/kustomization.yaml`, `tests/test_ha_statistics_reader.py`,
      the renders, `docs/home-automation.md`.
      Check: the tests; the Job log ends `ok: grants and 1 tariff
      periods`; through Grafana `statistics_meta` returns rows and
      `states` is refused. [1.3, 3.4]
- [x] 4. The solar day and month utility meters and the indoor
      temperature in Home Assistant. (#2971)
      Files: `apps/home/config/configuration.yaml`,
      `tests/test_home_energy.py`, `docs/home-automation.md`, the renders.
      Check: `tests/test_home_energy.py`; after the restart the three
      entities are available. [4.2]
- [x] 5. The solar day and month recording rules. (#3003)
      Files: `platform/kube-prometheus-stack/routes/home-energy.yaml`, its
      render, `tests/prometheus/home_energy_test.yaml`,
      `tests/test_home_energy.py`, `docs/home-automation.md`.
      Check: `scripts/ci/promtool-check.sh`, `tests/test_home_energy.py`;
      after the merge the month rule returns one series. [4]
- [ ] 6. The dashboard `Home / Energy`.
      Files: `platform/kube-prometheus-stack/dashboards/home-energy.json`,
      `homelab-overview.json`, the kustomization, `tests/test_dashboards.py`,
      the renders, `docs/observability.md`, `docs/home-automation.md`.
      Check: `tests/test_dashboards.py`; every query returns rows; a
      screenshot. [1.1, 1.2, 1.4, 1.5, 2, 3.1-3.3, 5]
- [ ] 7. Close this spec: fold it into media-home and
      observability-alerting and the decisions into
      `docs/home-automation.md`. Check: repo-policy `spec-lifecycle`.
