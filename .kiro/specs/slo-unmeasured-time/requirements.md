---
kind: change
status: active
created: 2026-12-23
issue: 2260
---

# Requirements: slo-unmeasured-time

## Introduction

Since #2251 the availability SLO counts unmeasured time as down: a probe
scrape that returned nothing is a failed probe, and so is every probe
missing in a gap of two public probe scrapes more than 2 minutes apart
([sre.md, Service level](../../../docs/sre.md#service-level)). Two other
objectives still divide by the samples that exist, so time that nobody
measured weighs nothing (#2260):

- **Latency** (`homelab.slo.latency` and `-long` in
  `platform/kube-prometheus-stack/routes/slo.yaml`): `slo:probe_slow:ratio_rate<w>`
  is `1 - avg_over_time(slo:probe_fast[w])`, and `slo:probe_fast` exists
  only where a `probe_success` sample exists. A failed scrape and a gap
  drop out of the latency figure while availability counts them, so an
  app can read faster than it was up.
- **Backup freshness** (`routes/backup-slo.yaml`):
  `slo:backup_freshness:ratio_rate30d` is `avg_over_time(slo:backup_fresh[30d])`.
  While Prometheus is dead nothing is evaluated, so a stretch in which a
  backup went stale weighs nothing.

This spec decides how unmeasured time counts for each, and applies it
with promtool cases. It reuses #2251's definition of a gap and its "from
now on" mechanism: new recorded series that start empty at deploy.

No operator decision is open. The defaults are decided in the
[design](design.md#decisions) with their reasons and rejected options;
the operator can overrule any of them in the spec review.

## Glossary

- **Gap**: two consecutive `blackbox-public` scrapes more than 2 minutes
  apart, recorded once as `slo:sli_gap_seconds` (its length less one
  30-second probe interval) at the first scrape after it. Defined by
  #2251 (`routes/slo.yaml`, group `homelab.slo.sli`).
- **Scrape failure**: a probe scrape with `up` 0 and no `probe_success`,
  recorded as `slo:probe_scrape_failed` (a 0).
- **Latency app**: an app with a `slo:latency_threshold_seconds` series.
- **Backup target**: a series of `slo:backup_fresh{kind, namespace, target}`:
  each restic backup CronJob of `routes/backup-slo-targets.yaml` and each
  CloudNativePG cluster.
- **Age**: the seconds since a backup target's last successful backup.
  Fresh means an age under 26 hours (93,600 s).
- **From deploy**: counted only for gaps and scrape failures after the
  rules of the task are live; nothing earlier moves.

## Requirement 1: Latency counts unmeasured time as slow

**User story:** As the operator, I want the latency objective to count
time without measurements as slow, so that the latency figure never reads
better than availability for the same probes.

1. WHEN a probe scrape of a latency app fails, THE latency rules SHALL
   count it as a slow probe in every window (2h, 6h, 1d, 3d, 30d).
2. WHEN a gap is recorded, THE latency rules SHALL count its length less
   one probe interval as slow probes for every latency app, in every
   window that holds the gap.
3. Two consecutive scrapes 2 minutes apart or less SHALL NOT count, as
   for availability.
4. Gaps and scrape failures from before the latency rules are live SHALL
   NOT count: deploying them SHALL NOT change any latency figure or
   budget.
5. FOR every latency app, `slo:latency:ratio_rate30d` SHALL NOT exceed
   `slo:availability:ratio_rate30d` over the same inputs (a fast probe is
   a successful one). Until the deploy leaves the 30-day window,
   availability still counts the gaps from before it and latency does
   not.
6. THE latency alerts SHALL keep their behaviour: quiet while an
   availability burn of the app is pending or firing and for a day after
   a fast one, so an outage that also stops the measurement notifies once.

## Requirement 2: Backup freshness counts a gap as stale only past 26 hours

**User story:** As the operator, I want a gap in the measurement to count
against backup freshness only for the time a target was really past its
26-hour bound, so that a dead Prometheus neither hides a stale backup nor
spends the budget of backups that ran.

1. WHEN a gap is recorded, THE freshness rules SHALL count, per backup
   target, the part of the gap after the target's age passed 26 hours as
   not fresh, and the rest as fresh, from the target's age at the first
   evaluation after the gap.
2. WHEN a backup target has no age after the gap (a restic CronJob
   without a successful run, or no series), THE rules SHALL count the
   whole gap as not fresh, as "no series counts as stale" does today.
3. WHEN a target's last success falls inside the gap, THE rules SHALL
   count the whole gap as fresh.
4. Gaps from before the freshness rules are live SHALL NOT count:
   deploying them SHALL NOT change any freshness figure.
5. WITHOUT a gap, `slo:backup_freshness:ratio_rate30d` SHALL equal
   today's `avg_over_time(slo:backup_fresh[30d])`.
6. `slo:backup_freshness:ratio_rate30d{kind, namespace, target}` and
   `slo:backup_fresh` SHALL keep their names and labels: the Data
   protection dashboard, the public dashboard's databases card and
   `BackupNotFresh` read them unchanged.

## Requirement 3: Documentation and dashboards

1. `docs/sre.md` (Latency, RPO) SHALL say how unmeasured time counts for
   each objective, and `docs/backups.md` (Freshness) the 26-hour rule for
   gaps.
2. The Grafana panel descriptions of `slo:latency*` (Homelab, `homelab-overview`)
   and `slo:backup_freshness*` (Homelab / Data protection) SHALL say the
   same in one sentence.
3. `docs/observability.md` (SLOs) SHALL list the new recorded series.

## Non-functional requirements

1. Cost: no new per-target lookback longer than the windows the rules
   already read; the new series hold one sample per gap, per failed
   scrape or per evaluation.
2. Every behaviour of Requirements 1 and 2 SHALL have a promtool case in
   `tests/prometheus/slo_test.yaml` or `tests/prometheus/backup_slo_test.yaml`.
3. No new alert, no new page.

## Acceptance criteria

1. `scripts/ci/promtool-check.sh` passes with the cases of the
   [design, Testing](design.md#testing).
2. After each deploy, every 30-day latency and freshness figure equals
   its value before the deploy (read with the same query within 10
   minutes, differences below 1e-4 from the window moving).
3. The rule groups report `health: ok` in `/api/v1/rules`, and their
   `prometheus_rule_group_last_duration_seconds` stays under 1 s.

## Out of scope

- Availability: done by #2251.
- A CloudNativePG cluster whose metrics vanish while Prometheus runs:
  `slo:backup_fresh{kind="cnpg"}` then has no sample, as today;
  `CNPGBaseBackupTooOld` covers the backups themselves.
- kube-state-metrics down while Prometheus runs: the restic targets
  already count as stale (`or slo:backup_target:info * 0`), unchanged.
- The weighting of a probe target replaced inside the 30-day window
  (seen on the way, its own issue): the latency rules copy the
  availability form as it is when task 1 starts.

## Decisions

Decided in the design, each with its reason and rejected options:
latency counts unmeasured time as slow, from deploy, through copies of
the gap and scrape-failure series that start empty; freshness counts a
gap as not fresh only past the 26-hour bound, judged from the target's
age after the gap; both reuse #2251's gap definition.
