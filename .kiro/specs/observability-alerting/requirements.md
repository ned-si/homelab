---
kind: area
status: living
created: 2026-10-16
---
# Requirements: observability-alerting (as-is)

## Introduction

kube-prometheus-stack collects metrics; Alertmanager pages the operator on
ntfy only when a person has to act; Grafana shows everything else. Each
user-facing app has one availability SLO and an error budget. This spec
records that behaviour. Policy: [docs/sre.md](../../../docs/sre.md); how it
is measured: [docs/observability.md](../../../docs/observability.md).

Non-goals:
- Choosing the log and trace store: no store keeps logs today (SigNoz was
  removed on 2026-12-23), and the active change spec
  observability-stack-choice (#801) chooses one.
- Paging from logs or from a log store's own alert rules: paging stays in
  Prometheus and Alertmanager.
- Deciding anything with AI: thresholds and triggers are fixed rules.

## Glossary

- **PAGE**: an alert labelled `action: human`, urgent and actionable, sent
  to ntfy.
- **ALERT**: an alert labelled `action: review`, actionable but not urgent,
  on the Homelab / Alerts dashboard with no notification.
- **INFO**: an alert labelled `action: auto`, shown in Grafana only.

## Requirements

### Requirement 1: One SLO per user-facing app

**User story:** As a user, I want the apps up; as the operator, I want one
number that says whether they are up enough.

#### Acceptance criteria

1. THE system SHALL measure availability per app as the share of successful
   `blackbox-public` probes, against 99.5% over 30 days, and publish
   `slo:error_budget_remaining:ratio_rate30d{app}`.
   (`platform/kube-prometheus-stack/routes/slo.yaml`, `tests/prometheus/slo_test.yaml`)
2. WHEN a budget burns fast or slow, THE system SHALL raise the INFO alerts
   `SLOErrorBudgetBurnFast` / `SLOErrorBudgetBurnSlow`; IF the burn persists
   (30 min, or a day for a slow burn), THEN it SHALL page with the
   `...Persistent` alert. (`tests/prometheus/slo_test.yaml`)
3. IF the probes or one app's probe stop reporting, THEN THE system SHALL page
   with `SLOProbesAbsent` or `SLOTargetProbeAbsent`. (`slo_test.yaml`)
4. THE budget states (healthy, at risk, exhausted) and what each changes SHALL
   follow [sre.md](../../../docs/sre.md#error-budget-policy); budget
   exhaustion changes the work, never the deploys.
5. Unmeasured time SHALL count as down: a failed probe scrape and the
   probes missing between two public probe scrapes more than 2 minutes
   apart are failed probes, for every app and the observability figure,
   from the deploy of the rules on, and the 2026-12-06 outage and earlier
   gaps are not counted (operator, 2026-12-07;
   [sre.md](../../../docs/sre.md#service-level)). (`slo.yaml`,
   `tests/prometheus/slo_test.yaml`: a public target with 120 minutes
   without results is at 0.5 and its budget at -99)
6. THE system SHALL publish a platform figure measured from the internet,
   `slo:availability:ratio_rate30d{app="platform"}` and its budget, from the
   outside probe, and raise `OutsideProbeBlind` (review) when it stops
   learning. (`slo.yaml`, `tests/prometheus/slo_test.yaml`,
   `tests/prometheus/slo_platform_window_test.yaml`,
   `tests/test_outside_probe_exporter.py`)
7. THE outside probe SHALL run a round every 5 minutes from AWS against the
   public names of the SLO apps the public dashboard names, down when half
   or more fail; it SHALL probe no hidden app, log no hidden URL and no
   secret, and its roles SHALL be bound by a permissions boundary that
   allows only its own logs and invoking itself; its healthchecks.io check
   notifies nobody. (`tests/test_outside_probe_lambda.py`, repo-policy
   `outside-probe` in `tests/test_repo_policy.py`, the `tofu` plan of
   `bootstrap/github-oidc`; the check's integrations: review)
8. THE Grafana dashboard Homelab (`homelab-overview`) SHALL show the platform's 30-day
   availability, its budget and the age of the last outside round (panels
   43 to 45), and the public dashboard SHALL show a Platform card first in
   its Availability section, its daily bars built with the rules'
   expression. (`tests/test_dashboards.py`, `dashboard/internal/collector`
   tests, the dashboard goldens)

### Requirement 2: Page only when a person has to act

**User story:** As the operator, I want a notification to mean "do
something", once per cause.

#### Acceptance criteria

1. EVERY alert of a homelab PrometheusRule SHALL carry `action: human`,
   `action: review` or `action: auto`, one per alert name; CI fails a rule
   without it. (`scripts/ci/alertmanager-test.sh`)
2. WHEN an alert is PAGE, THE system SHALL send it to ntfy; WHEN ALERT or
   INFO, to no receiver, Grafana only. (`tests/alertmanager/routes.txt`)
3. THE inhibition rules SHALL hide causes behind the alert that notified;
   replayed scenarios (a Keycloak outage, an auto-rollback that works or
   fails, a node reboot, a NAS flap, a node or NAS down) SHALL send the
   expected number of notifications. (`tests/alertmanager/*.json`,
   `alertmanager-test.sh` against a real Alertmanager)
4. THE alert rules SHALL have promtool unit tests. (`tests/prometheus/`,
   `scripts/ci/promtool-check.sh`)

### Requirement 3: Quiet nights, loud outages

**User story:** As the operator, I want to sleep through what can wait, and
still hear when the house is down.

#### Acceptance criteria

1. WHILE it is 23:00-08:00 Europe/Zurich, EVERY ntfy route SHALL mute
   (`quiet-hours`); a group still firing at 08:00 notifies once. Only the
   `ntfy-urgent` receiver (same topic) stays unmuted, for `GatewayDown`
   and `CanaryTokenTouched` (Requirement 7).
   (`alertmanager-test.sh` checks every ntfy route and the 08:00 flush)
2. THE GitHub Actions workflows SHALL NOT post to ntfy; a failure on `main`
   SHALL be `GitHubWorkflowFailed` (`action: review`). (2026-12-03,
   `tests/prometheus/github_test.yaml`; docs/decisions.md "One paging path:
   Alertmanager")
3. THE `Watchdog` SHALL ping healthchecks.io every 5 minutes; WHEN it stops,
   healthchecks.io SHALL notify ntfy directly, quiet hours included.
4. THE node (NotReady, DiskPressure) and NAS outage alerts SHALL also reach
   the unmuted guard topic the auto-rollback outage guard reads. (`ntfy-guard-url`; scenario tests)

### Requirement 4: Planned work does not page

**User story:** As the operator or an agent, I want to silence a planned
disruption narrowly and for a bounded time.

#### Acceptance criteria

1. WHEN `scripts/maintenance-silence.sh <namespace|node/<node>|cluster>
   <duration> <reason>` runs, THE system SHALL create a silence of 1m-12h
   and print its ID; `--expire <id>` ends it. (`tests/bash/test_maintenance_silence.sh`)
2. THE `cluster` target SHALL never silence `Watchdog`, and no target
   SHALL silence `CanaryTokenTouched`. (`maintenance-silence.sh`,
   `tests/bash/test_maintenance_silence.sh`)

### Requirement 5: Dashboards as code

**User story:** As the operator, I want one start page and a timeline of
what automation did, from my phone.

#### Acceptance criteria

1. THE dashboards SHALL be JSON in `platform/kube-prometheus-stack/dashboards/`,
   loaded by the Grafana sidecar, with `${datasource}` everywhere and PromQL
   that parses. (`tests/test_dashboards.py`)
2. THE Homelab dashboard (`homelab-overview`) SHALL open the Platform
   folder and link every Platform dashboard and Home; Home (`home`) SHALL
   open the Home folder and link the Home dashboards (tag `home`). A panel
   SHALL live on one dashboard; an overview links down instead of
   repeating it. (review of `homelab-overview.json` and `home.json`)
3. THE Homelab / Automation dashboard SHALL list the last 7 days of automated
   events (merges, reverts, syncs, backups, upgrades, silences) from
   `automation:event:timestamp_seconds`, with INFO and PAGE alerts as
   annotations. (`routes/automation.yaml`, `tests/prometheus/automation_test.yaml`,
   `tests/test_github_exporter.py`)
4. THE `grafana.db` SHALL persist on a volume, so service accounts survive
   restarts. (PVC `monitoring/kube-prometheus-stack-grafana`)

### Requirement 6: Resource metrics API

**User story:** As the operator, I want `kubectl top` and Headlamp's CPU and
memory views to work, without trusting unverified kubelets.

#### Acceptance criteria

1. THE cluster SHALL serve `metrics.k8s.io` from metrics-server, so
   `kubectl top nodes` and `kubectl top pods -A` return data.
   (`infrastructure/metrics-server/`)
2. metrics-server SHALL verify every kubelet's serving certificate against
   the cluster CA; `--kubelet-insecure-tls` SHALL NOT be set. The kubelets
   SHALL request their serving certificates by CSR, and only
   kubelet-serving-cert-approver SHALL approve them.
   (`talos/patches/kubelet-serving-certs.yaml`,
   `infrastructure/kubelet-serving-cert-approver/`)
3. THE API server SHALL verify metrics-server through the CA bundle on the
   APIService, not `insecureSkipTLSVerify`.

### Requirement 7: A touched decoy pages

**User story:** As the operator, I want the first read or use of a decoy
credential to reach me at once, since it means someone is inside or has
stolen something, and a drill to read as a drill.

#### Acceptance criteria

1. WHEN a decoy of `platform/canary-tokens/decoys.yaml` is read
   (`pod-token`: Tetragon policy `homelab-canary-files` on the planted
   token file) or used (`aws-key`: CloudTrail event history, polled by
   `platform/aws-exporter/`), THE system SHALL raise `CanaryTokenTouched`
   (`severity: critical`, `category: security`, `action: human`).
   (`routes/canary-alerts.yaml`, `tests/prometheus/canary_test.yaml`,
   `tests/test_aws_exporter.py`)
2. THE page SHALL go to `ntfy-urgent`, through quiet hours, one group per
   canary and drill flag. (`tests/alertmanager/routes.txt`,
   `alertmanager-test.sh`)
3. WHILE a `canary-drill-<canary>` marker made by `scripts/canary-drill.sh`
   is under 90 minutes old, the alert SHALL carry `drill="true"` and the
   ntfy title SHALL start with `DRILL`. (`canary_test.yaml`,
   `tests/bash/test_canary_drill.sh`)
4. IF a detection source goes blind (the AWS poll not configured, older
   than 30 minutes or absent) or a canary has not been drilled in 100 days,
   THEN THE system SHALL raise `CanaryDetectionBlind` (`action: review`).
   (`canary_test.yaml`, `tests/test_canary_tokens.py`)

### Requirement 8: A runbook and a test for every alert

**User story:** As the operator, I want each notification to link the steps
for that exact alert, and CI to refuse an alert without a runbook or a test,
so that the guarantee does not rot.

#### Acceptance criteria

1. EVERY homelab rule with `action: human` or `action: review` SHALL carry
   `runbook_url:
   https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/<AlertName>.md`,
   and that page SHALL exist and be linked from
   `docs/runbooks/alerts/README.md`; a page naming no such alert SHALL fail.
   (repo-policy `alert-runbooks`)
2. EVERY chart rule that pages by name (an `ntfy` line of
   `tests/alertmanager/routes.txt` with no homelab rule) SHALL have a row in
   the index. (repo-policy `alert-runbooks`)
3. WHEN a notification reaches ntfy for an alert with a `runbook_url`, ITS
   last line SHALL be that URL. (`X-Message` of the `ntfy` receiver in
   `platform/kube-prometheus-stack/values.yaml`)
4. EVERY homelab alert name SHALL be the `alertname` of at least one
   `alert_rule_test` in `tests/prometheus/*_test.yaml`. (repo-policy
   `alert-tests`)
5. EACH runbook page SHALL state what the alert means, the checks with
   their expected output, the fix, how to verify it and what to do when it
   does not work. ([runbooks/alerts/README.md](../../../docs/runbooks/alerts/README.md))

### Requirement 9: Latency and backup freshness as objectives

**User story:** As the operator, I want "up but slow" and "the backup
silently stopped" measured against an objective, so that neither is found
during a restore or by a user.

#### Acceptance criteria

1. THE system SHALL record per SLO app `slo:probe_fast` (the last public
   probe succeeded within `slo:latency_threshold_seconds{app}`, else 0) and
   `slo:latency_budget_remaining:ratio_rate30d` against 99% over 30 days.
   (`routes/slo.yaml`, `tests/prometheus/slo_test.yaml`)
2. EACH app's latency threshold SHALL be a static value, the smallest of
   0.25, 0.5, 1, 2 and 5 s that is at least twice its p95 probe duration, as
   `scripts/slo-latency-thresholds.sh` prints it.
   ([sre.md](../../../docs/sre.md#latency))
3. WHEN the latency budget burns at the slow-burn rates,
   `SLOLatencyBudgetBurnSlow` SHALL fire (`action: auto`), and after a day
   `SLOLatencyBudgetBurnSlowPersistent` SHALL page; WHILE an availability
   burn of the same app is pending or firing, neither SHALL fire.
   (`slo_test.yaml`)
4. THE latency objective SHALL stay internal: the self-SLA and the
   error-budget policy act on availability only.
   ([sre.md](../../../docs/sre.md#error-budget-policy))
5. THE system SHALL record per backup target (each restic backup CronJob of
   `routes/backup-slo-targets.yaml` and each CNPG cluster) whether its last
   successful backup is younger than 26 hours, and
   `slo:backup_freshness:ratio_rate30d{kind, namespace, target}` against 99%
   over 30 days; a target with no series counts as stale.
   (`routes/backup-slo.yaml`, `tests/prometheus/backup_slo_test.yaml`)
6. THE restic targets SHALL equal the `-backup` CronJobs of
   `ci/active-cronjobs.txt`. (repo-policy `backup-slo-targets`)
7. WHEN a restic target has been stale for 15 minutes, `BackupNotFresh`
   SHALL page, except while a failed Job of the same CronJob exists
   (`KubeJobFailed` pages for it) or kube-state-metrics reports no CronJob;
   CNPG staleness SHALL stay `CNPGBaseBackupTooOld`. (`backup_slo_test.yaml`)
8. THE Homelab dashboard SHALL show each app's latency SLI and
   budget next to its availability (`slo:latency*`), and the Data Protection
   dashboard the freshness and 30-day objective per backup target
   (`slo:backup_fresh*`). (`homelab-overview.json`,
   `homelab-data-protection.json`; `tests/test_dashboards.py`)

### Requirement 10: Logs counted until a store is chosen, and a blind pipeline shows

**User story:** As the operator, I want pod and node logs parsed and
counted until #801 chooses where they are kept, and to know when the
pipeline drops them.

#### Acceptance criteria

1. A Vector pod SHALL run on every node (namespace `logging`) and collect
   every container log in `/var/log/pods`, the Talos service logs
   (`127.0.0.1:6050`) and the kernel logs (`127.0.0.1:6051`), with in-memory
   buffers only. (`platform/vector/values.yaml`,
   `talos/patches/logging.yaml`, `talos/patches/talosctl/kmsg-log.yaml`;
   `kubectl -n logging get ds vector`: 4 ready)
2. Vector SHALL parse JSON, then logfmt, keep any other line as a message
   with `parse_failed=true`, and count every event; it SHALL export metrics
   only, with no log sink until #801 chooses the store.
   (`platform/vector/values.yaml`, compiled by `scripts/ci/vector-validate.sh`;
   [decisions.md](../../../docs/decisions.md#no-log-store-until-the-stack-is-chosen))
3. Nothing in git SHALL deploy SigNoz, ClickHouse or ZooKeeper, and the
   Keycloak client `signoz` SHALL stay deleted.
   (`platform/keycloak/realm/platform.conf` `removed_clients`;
   [decisions.md](../../../docs/decisions.md#signoz-removed))
4. THE restic repository `signoz/metadata` SHALL be kept, marked
   `# retained` and with no writer job, until the operator removes it
   (#2887), and SigNoz's three volumes SHALL stay as Released PVs with
   reclaim policy `Retain` and the label
   `homelab.lilalala.com/kept-for=o11y-article`. (`bootstrap/aws-backup/main.tf`,
   `scripts/check-restic-repos.sh`;
   [backups.md](../../../docs/backups.md#kept-volumes))
5. WHEN Vector discards events for an hour, `LogPipelineDiscarding` SHALL
   fire (`action: review`). (`routes/vector.yaml`,
   `tests/prometheus/vector_test.yaml`)
### Requirement 11: The house's energy in Grafana
**User story:** As the operator, I want the house's solar, consumption,
grid, car, heating and import costs over days, months and seasons, with
the numbers Home Assistant shows.
([home-automation.md](../../../docs/home-automation.md#energy))
#### Acceptance criteria
1. THE dashboard `Home / Energy` (uid `home-energy`) SHALL have the rows
   Now, Today, Power, Days, Months and seasons, Costs, Car and Heating, and
   the Home overview SHALL link it (tag `home`). (`tests/test_dashboards.py`
   `EXPECTED_UIDS`; review of `home.json`)
2. Panels for now and up to 30 days SHALL query Prometheus through the
   variable `datasource`; panels for today, days, months, seasons and costs
   SHALL query Home Assistant's long-term statistics through the variable
   `statistics`, never a datasource uid or Mixed.
   (`tests/test_dashboards.py::test_datasource_is_the_variable`)
3. Every SQL target SHALL read only the tables the reader is granted:
   `statistics`, `statistics_short_term`, `statistics_meta` and
   `homelab.tariffs`. (`tests/test_dashboards.py::test_sql_reads_only_granted_tables`)
4. Every PromQL target SHALL aggregate over the `pod` and `instance`
   labels (`max by (...)` or `max(...)`), so a Home Assistant restart does
   not split a line. (review of `home-energy.json`)
5. House consumption SHALL be import plus solar minus export, and
   self-consumed solar solar minus export, never below 0. (review of the
   SQL)
6. THE cost of an hour SHALL be register 1's import times the normal price
   plus register 2's import times the reduced price, from the tariff
   period whose `valid_from` is the latest on or before that Zurich day;
   hours before the first period SHALL have no cost, and export SHALL show
   in kWh with no revenue. (review of the SQL)
7. THE datasource `ha-statistics` SHALL be the Secret
   `monitoring/grafana-datasource-ha-statistics`, labelled
   `grafana_datasource: "1"`, logging in as `ha_statistics_reader`
   (media-home Requirement 5.14); Grafana's egress on 5432 SHALL reach
   `home-assistant-postgresql` only.
   (`platform/secrets/grafana-datasource-ha-statistics.sops.yaml.example`,
   `infrastructure/network-policies/88-monitoring.yaml`, `task render:check`)
8. No dashboard SHALL hold a tariff price, the utility's name or a room
   name; legends SHALL come from labels at run time. (review;
   `tests/test_dashboards.py` reads no price)
