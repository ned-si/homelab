---
kind: change
status: active
created: 2026-12-04
issue: 801
---
# Requirements: observability-stack-choice

## Introduction

The homelab runs two observability stacks side by side and compares
nothing: Vector ships logs to SigNoz (on trial since October, #801), and
kube-prometheus-stack holds the metrics, the SLO recording rules, the
dashboards and the paging (Prometheus 30 days, Grafana, Alertmanager to
ntfy). Nothing emits traces. SigNoz costs about 2 cores, 2.2 GiB and a
50 GiB volume for logs alone, 93% of them Tetragon events.

The operator wants to choose one stack, from measurements on this
cluster rather than from vendor claims (2026-12-04): "let's try to have
the same data (logs + metrics + traces) for one service in both stacks,
with the same dashboards", then compare the disk space ("the main selling
point of ClickHouse"), the query response times, and whether both work.
Then, "OR, maybe AND afterwards", the Grafana stack with logs, metrics and
traces against SigNoz holding only wide traces, with the same SLO
dashboards and an injected fault, to see whether wide traces find it
faster.

This spec runs both experiments on one small service, `homelab-dashboard`.
Experiment A comes first, ends with a results report, and stops for the
operator's go. Experiment B runs only after that go: the Grafana stack
with logs, metrics and traces against Honeycomb (BubbleUp, #734) with
wide traces only. The choice itself, and the migration it implies, are a
later change.

Operator decisions of 2026-12-04 that this spec records as requirements:
Honeycomb is a contender in experiment B, on its free tier only;
the experiments run first on a service with a small data volume, and a
bigger service is a later, separate decision; the operator checks every
dashboard himself before an experiment closes; SigNoz disk use is compared
per service, because a separate change trims Tetragon's volume in SigNoz at
the same time. Standing decisions: Alertmanager stays the only paging
path, no paid service, household apps keep their 99.5% SLO
([docs/sre.md](../../../docs/sre.md)).

Operator decisions of 2026-12-21, with his go on experiment B: SigNoz is
left out of experiment B and not repaired for it (its ClickHouse has
crash-looped since that morning), so B is the Grafana stack (logs, metrics,
traces) against Honeycomb (traces only, free plan); B adds three checks:
the SLO dashboards built from spans in Honeycomb, alerts written as span
queries, and the events a month the whole homelab would send against the
free plan's 20 million; the soak stays 72 hours; he signs up to Honeycomb
and checks B's dashboards on 2026-12-24.

## Glossary

- **Experiment service**: `homelab-dashboard`, both roles: the collector
  (`homelab-dashboard-collector`) and the web role
  (`homelab-dashboard-web`), namespace `homelab-dashboard`.
- **Grafana stack**: the Grafana that runs today, plus Loki (logs), Tempo
  (traces) and a separate Prometheus named `o11y-compare` (metrics), all
  three new and used by the experiments only. It stands for "LGTM", with
  Prometheus as the M.
- **SigNoz**: the release that runs today in namespace `signoz`.
- **Honeycomb**: the vendor service at `ui.eu1.honeycomb.io`, free plan.
- **Contender**: SigNoz and the Grafana stack in experiment A; the Grafana
  stack and Honeycomb in experiment B.
- **Fan-out collector**: `otel-fanout`, an OpenTelemetry Collector in
  namespace `o11y-compare` that receives the experiment service's
  telemetry once and sends the same batches to every contender.
- **Wide span**: a span that carries many attributes describing the unit
  of work (route, language, block, query, sizes, results), so that a
  question can be answered by filtering and grouping on any of them.
- **Synthetic request**: a request from the load generator `o11y-loadgen`,
  marked by the header `X-Homelab-Synthetic: o11y-loadgen`.
- **Soak**: the time data must accumulate before a measurement.
- **Measurement window**: the closed time range all figures of one
  measurement refer to.
- **Operator check**: the pause in which the operator opens every
  dashboard, board and saved query of the experiment himself.
- **Results directory**: the operator's local, git-ignored directory for
  the experiment's results; the measurement writes its raw figures and
  report there, never into git.
- **Weekday window**: Monday to Friday, 08:00-21:00Z.
- **Fault window**: the six hours in which experiment B's fault is on,
  2026-12-24T10:00:00Z to 2026-12-24T16:00:00Z unless a fallback of
  [design, The fault](design.md#the-fault) moves it.
- **Hunt range**: `[H0, fault end + 1 h)`, where `H0` is the first whole
  hour with Honeycomb spans; the range every B figure about the fault
  (hunt, SLO agreement, alerts) refers to, the same for both contenders.

## Requirements

### Requirement 1: One small service first

**User story:** As the operator, I want the experiments on a service with
little data, so that they are cheap, quick to soak and cannot hurt what the
household uses.

#### Acceptance criteria

1. THE experiments SHALL instrument `homelab-dashboard` and no other
   service ([design, The experiment service](design.md#the-experiment-service)
   gives the reason and the rejected candidates).
2. THE experiment service SHALL emit no more than 300,000 spans, 50,000
   log records and 1,000 active metric series a day, load generator
   included; the measurement SHALL record the actual daily figures.
3. MOVING the experiments to a bigger service SHALL be a separate owner
   decision after experiment A's report, out of this spec.

### Requirement 2: The same data in every contender

**User story:** As the operator, I want each stack to receive exactly the
same logs, metrics and traces, so that a difference in disk or speed comes
from the stack and not from the data.

#### Acceptance criteria

1. THE experiment service SHALL send its traces, logs and metrics once,
   over OTLP/HTTP, to the fan-out collector, which SHALL send the same
   batches to each contender of the running experiment.
2. THE metrics SHALL be the experiment service's existing Prometheus
   metrics (`homelab_dashboard_*`), bridged to OTLP; the logs SHALL be its
   existing `log/slog` records, each with the trace and span ID of the
   request that wrote it.
3. THE existing paths SHALL stay as they are: Vector keeps shipping the
   service's stdout to SigNoz, and the main Prometheus keeps scraping its
   `/metrics`.
4. BEFORE a measurement uses a signal, THE data of that signal in each
   contender SHALL be complete over the measurement window: zero failed
   sends counted by the fan-out collector for that contender's exporter,
   and, for logs and traces, the store's item count within 1% of the
   items that exporter sent; restarts of pipeline components (the fan-out
   collector, a store, SigNoz's collector or ClickHouse) SHALL be listed
   with their reason and SHALL NOT by themselves make the data
   incomplete; a signal that fails this SHALL be reported as such and its
   disk figures given per item only.

### Requirement 3: Wide spans without personal data

**User story:** As the operator, I want spans that are wide enough to test
the wide-event claim, and no user-identifying data in any of them, so that
nothing about a visitor leaves the service, least of all to a vendor.

#### Acceptance criteria

1. EACH root span of a web request SHALL carry at least 12 attributes and
   EACH collector cycle span at least 10, from a fixed allow-list in the
   code ([design, Spans and attributes](design.md#spans-and-attributes)).
2. NO span, log record or metric SHALL carry a client address, a user
   agent, a referrer, a query string, a cookie value other than the theme
   (`light`, `dark` or `default`), a request header value other than the
   synthetic marker, or any other user-identifying field.
3. A Go unit test SHALL fail when a span carries an attribute key outside
   the allow-list.
4. THE fan-out pipeline to Honeycomb SHALL pass only allow-listed
   attribute keys (every other key dropped at the collector, whatever the
   service sends), and a CI test SHALL fail when that pipeline lacks the
   allow-list or allows a key of 3.2.

### Requirement 4: The same dashboards

**User story:** As the operator, I want the same dashboard in each stack,
so that I compare the stacks on the same questions.

#### Acceptance criteria

1. EXPERIMENT A SHALL have one dashboard per contender, named
   `O11y compare / homelab-dashboard`, with the same panels in the same
   order ([design, Dashboards](design.md#dashboards)).
2. EVERY panel query and every benchmark query SHALL come from one file
   per experiment, which holds each query's text per contender of that
   experiment: `platform/o11y-compare/bench/queries.json` for A and
   `platform/o11y-compare/bench/queries-b.json` for B, so that A's file
   and dashboards stay as they were measured; a CI test SHALL fail when a
   dashboard panel has no entry there or differs from it.
3. FOR the same measurement window, THE panels that count (requests, log
   records, spans) SHALL show values that agree within 1% across
   contenders; a disagreement SHALL be reported with both values.

### Requirement 5: Disk space per signal, per service

**User story:** As the operator, I want the bytes on disk that each stack
needs for the same data, per signal, so that I can judge the ClickHouse
claim.

#### Acceptance criteria

1. THE measurement SHALL report, per contender and per signal (logs,
   metrics, traces), the bytes on disk for the measurement window, the
   item count (log records, metric points, spans) and the bytes per item.
   For metrics, the item count SHALL be the points the fan-out collector
   sent to that contender, the same for every contender; each store's own
   sample count SHALL be reported in its own column.
2. SIGNOZ'S per-service figures SHALL count the experiment service's rows
   only, never database or volume totals: a separate change trims
   Tetragon's volume in SigNoz during the experiments, so totals would
   measure that change. For `signoz_traces` and `signoz_metrics` only, a
   second figure, the full footprint, MAY be a database total minus the
   baseline recorded before go-live, and only while the experiment's two
   services are the only sources in that database; the measurement SHALL
   check that and mark the figure `invalid` otherwise. Logs SHALL never
   use a total.
3. SPAN metrics that SigNoz derives from the spans have no counterpart in
   the Grafana stack: THE metrics comparison SHALL use the bridged
   metrics only, and SigNoz's derived series SHALL be reported on their
   own row.
4. WRITE-ahead logs and in-memory heads SHALL be reported apart from
   persisted data.
5. THE methods SHALL be those of
   [design, How disk is measured](design.md#how-disk-is-measured), the same
   at every measurement.

### Requirement 6: Query response times

**User story:** As the operator, I want the response times of the same
queries on each stack, so that I know which one answers faster on this
hardware.

#### Acceptance criteria

1. THE benchmark SHALL run every query of the experiment's query file
   (Requirement 4.2) against every contender that has it in the cluster, from a pod in the cluster, through each stack's
   own query API (Grafana's data source API, SigNoz's query API), so that
   the figures include what the UI waits for.
2. EACH query SHALL run once to warm up and 20 times measured, the
   contenders interleaved, 2 seconds apart; THE report SHALL give the
   first run, p50, p95, the maximum and the number of errors.
3. THE measured runs SHALL bypass every query-result cache (Loki's results
   cache off, SigNoz's no-cache flag on each request, ClickHouse's query
   condition cache off for SigNoz's query user), so that no
   contender answers repeated runs from a cache while another computes
   them.
4. THE benchmark SHALL record the node and the node's CPU use of each
   store during the run.

### Requirement 7: Does it work

**User story:** As the operator, I want to know what works and what does
not in each stack for this service, beyond the numbers.

#### Acceptance criteria

1. THE report SHALL answer, per contender, each check of
   [design, The works checklist](design.md#the-works-checklist) with yes or
   no and the evidence.
2. A check that fails SHALL say what failed and whether a configuration
   change in the experiment would fix it.

### Requirement 8: Safety

**User story:** As the operator, I want the experiments to cost the
household nothing and never page me, so that they can run unattended.

#### Acceptance criteria

1. ALERTMANAGER SHALL stay the only paging path: no alert rule, channel or
   trigger SHALL exist in Grafana, SigNoz, the `o11y-compare` Prometheus or
   Honeycomb for the experiments, and the `o11y-compare` Prometheus SHALL
   have no Alertmanager and no rules.
2. NO rule about the experiment's volumes or pod runtime SHALL page for
   namespace `o11y-compare`: `PersistentVolumeNearlyFull` and
   `PersistentVolumeCriticallyFull` (which leave out `signoz` today) and
   `PodStuckNotRunningLongTerm` (which leaves out nothing today) SHALL
   leave the namespace out, with promtool cases. The pages for a broken
   deploy (`ArgoCDAppStillDegraded`, `ArgoCDSyncStuck`,
   `PodSecurityEnforceDenied`, `KyvernoDenied`) SHALL stay as they are;
   the pull requests SHALL prove before merge that the experiment's pods
   pass Kyverno and Pod Security `restricted`, so these do not fire.
3. THE experiment service SHALL keep serving when any part of the
   experiment is down: telemetry export SHALL be asynchronous, bounded and
   dropped on failure, and `OTEL_SDK_DISABLED=true` SHALL turn it off.
4. NO injected fault SHALL reach a request that is not synthetic, so the
   public probes and visitors never see it.
5. THIS spec SHALL NOT change Tetragon, Vector's Tetragon pipeline, the
   SigNoz logs retention or the ClickHouse volume size.
6. EVERY change that alters what Argo CD deploys SHALL merge in the
   weekday window only. Changes that add a volume or a stateful workload
   or restart the experiment service, and the measurements' writes to the
   live ClickHouse (scratch copies), SHALL run in weekday daytime only.
   Spec-only and docs-only changes MAY merge at any time.
7. NO contender SHALL be a paid service, and no payment card SHALL be on
   file for any account the experiments use.

### Requirement 9: One session measures, the operator checks, then the report

**User story:** As the operator, I want each experiment measured by one
run from start to end, my own look at every dashboard before the report,
and a report I can read in a few minutes.

#### Acceptance criteria

1. EACH measurement SHALL be runnable end to end by one agent session,
   following [design, Measurement procedure](design.md#measurement-procedure-experiment-a),
   with `scripts/o11y-compare-measure.py` producing every number.
2. A measurement SHALL start only after 72 hours of complete data
   (Requirement 2.4) in every contender, and no later than 13 days after
   that experiment's go-live and, in experiment B, with `W1` no later than
   59 days after experiment A's go-live (the Grafana stores keep 60 days
   since #2488, so none has expired B's data); earlier, the session SHALL
   pause and give the time it can start. In B, Honeycomb's data SHALL be
   complete from its first sent hour, which does not end the Grafana
   stack's 72 hours.
3. ONCE dashboards and data are ready and the figures computed, THE
   session SHALL pause (a `warning` to the orchestrator) with the list of
   every dashboard, board and saved query to check: name, contender, URL,
   what it should show, and how to log in. In experiment B the pause
   SHALL come after the fault window, once the hunt, SLO and alert
   figures are computed; the disk, benchmark and works figures follow
   from `W1` + 1 h.
4. THE session SHALL write the results report and complete only after the
   operator's answer, with his feedback applied first, and, in B, after
   the disk, benchmark and works figures too; a change his feedback asks
   for SHALL be made, and the figures it affects measured again, before
   the report.
5. THE report SHALL be plain language with the numbers: bytes on disk per
   signal per contender, p50 and p95 per query per contender, what worked
   and what did not; it SHALL be written to the results directory, and
   its figures SHALL be added to [design, Results](design.md#results) by a
   pull request, without personal data.

### Requirement 10: Experiment B waits for the operator

#### Acceptance criteria

1. EXPERIMENT B SHALL start only after the operator's explicit go on
   experiment A's report.
2. IF the operator declines experiment B, THEN its tasks SHALL move to an
   issue labelled `deferred` with his reason, and this spec SHALL close.

### Requirement 11: Experiment B, the Grafana stack against Honeycomb's wide traces

**User story:** As the operator, I want to see whether Honeycomb's
BubbleUp on wide traces finds a fault faster than the Grafana stack with
logs, metrics and traces, whether both can show the same SLOs and
alerts, and what each costs in space, time and events.

#### Acceptance criteria

1. IN experiment B, THE Grafana stack SHALL receive logs, metrics and
   traces, and Honeycomb the traces only; SigNoz SHALL receive nothing
   from the fan-out collector (operator, 2026-12-21).
2. HONEYCOMB SHALL be used on its free plan only, in the EU region, with no
   payment card on file; its ingest key SHALL be a SOPS secret; it SHALL
   receive no user-identifying field (Requirement 3.4). IF the free plan
   requires a card or a paid feature, THEN Honeycomb SHALL leave the
   experiment and the report SHALL say why.
3. EACH contender SHALL have the same SLO dashboard, `O11y compare / SLO`
   (Grafana: a dashboard; Honeycomb: a board), for one availability and
   one latency objective of the web role at 99.5%
   ([design, SLO dashboards](design.md#slo-dashboards)), and the report
   SHALL say per contender whether it can be built, and whether its SLI
   values agree with the other contender's within 0.1 percentage point
   over the hunt range.
4. A fault SHALL be injected in the web role for synthetic requests only,
   in the fixed window
   `fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z`, which starts
   after the Honeycomb export is live and lies inside experiment B's
   measurement window, and SHALL be looked for in each contender over the
   hunt range with the hunt protocol of
   [design, The hunt](design.md#the-hunt), recording the steps, the query
   time and whether the cause was found.
5. NO span, log record or metric SHALL mark a request as faulty: the
   ground truth is the `DASHBOARD_FAULT` value and the matcher's tests,
   never the telemetry the hunt reads.
6. THE report SHALL give the disk space per signal and the query times as
   in Requirements 5 and 6 for the Grafana stack; for Honeycomb, the
   events sent, and the query times where the free plan allows measuring
   them, on separate rows that say they are not comparable with the
   in-cluster figures.
7. THE operator check of experiment B SHALL list every Grafana
   dashboard, every Honeycomb board and saved query, the trigger-shaped
   queries and the BubbleUp steps (Requirement 9.3); experiment A's
   dashboards and SigNoz are not part of it.
8. THE alerts SHALL be written as queries per contender: the homelab's
   `SLOErrorBudgetBurnFast` pairs (1 h and 5 m windows over 14.4 x 0.5%,
   6 h and 30 m over 6 x 0.5%) for both SLIs, in Grafana as PromQL on the
   `o11y-compare` Prometheus and as TraceQL metrics on Tempo, in
   Honeycomb as one trigger-shaped saved query per window
   ([design, Alerts as span queries](design.md#alerts-as-span-queries)).
   They SHALL be evaluated over the hunt range, and the report SHALL give
   per alert when it was first and last true and how many minutes it was
   true outside the fault window, set against the expected outcome per
   entry of [design, Alerts as span queries](design.md#alerts-as-span-queries)
   (with the fault's intensity, only the slow latency pair is expected to
   be true). No rule, trigger or channel SHALL be created
   (Requirement 8.1).
9. THE report SHALL estimate what the whole homelab would send to
   Honeycomb in a month: logs from Vector's counters and spans from
   `otel-fanout` against the free plan's 20,000,000 events, with
   Tetragon's events apart, and metric data points by the formula of
   [design, Events per month](design.md#events-per-month) against its
   separate 100,000,000.
10. THE operator SHALL sign up to Honeycomb and check B's dashboards on
    2026-12-24. IF the B pipelines (task 15) are not live by
    2026-12-23 21:00Z, or the Honeycomb export (task 15a) is not live by
    2026-12-24 09:45Z, THEN the fault window SHALL move as
    [design, The fault](design.md#the-fault) says, and the operator SHALL
    be told what his check on the 24th will not show. IF the free plan
    needs a card, THEN Requirement 11.2 applies and B runs on the Grafana
    stack alone.

### Requirement 12: Documentation and public pages

#### Acceptance criteria

1. `docs/observability.md` SHALL describe the comparison components, their
   state and how to read them, in the pull request that adds them.
2. `docs/runbooks/o11y-compare.md` SHALL hold the measurement procedure,
   the operator check and how to switch the experiment off.
3. THE tech radar SHALL show Loki and Tempo in the `trial` ring, linked to
   #801, while experiment A runs, and Honeycomb in `trial` while
   experiment B runs.

## Out of scope

- The choice of the stack and the migration to it (a new spec after the
  reports), including what happens to SigNoz (#2104, #2153) and to the
  experiment's components.
- A bigger or second service (Requirement 1.3).
- Paging, alert rules, triggers or SLO alerting in any contender
  (Requirement 11.8 writes alert queries and installs none).
- Tetragon, Kyverno or audit events in the comparison; the Tetragon trim
  is its own change.
- Mimir, Pyroscope, Grafana Alloy, eBPF auto-instrumentation (OBI).
- Sampling: every span is kept (the volume is small).
