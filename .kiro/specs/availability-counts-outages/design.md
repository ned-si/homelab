# Design: availability-counts-outages

## Overview

Two changes, one topic. First, the in-cluster availability rules stop
dropping unmeasured time: a stretch without probe scrapes, and a probe
scrape that returned nothing, count as failed probes from the moment the
rules are live. Second, a probe outside the house measures the platform as
a whole: an AWS Lambda function, invoked every 5 minutes by EventBridge
Scheduler in the homelab's AWS account, probes the public names and
reports each round to a second healthchecks.io check; an exporter in the
cluster reads that check's history, and recording rules turn it into
`slo:availability:ratio_rate30d{app="platform"}`. Grafana's overview and
the public dashboard show the platform figure first, next to the per-app
figures. Nothing is backfilled: both changes only see what happens after
they are deployed (operator, 2026-12-07).

```mermaid
flowchart LR
  SCH[EventBridge Scheduler<br/>every 5 min, eu-central-1] --> L[Lambda<br/>homelab-outside-probe]
  L -->|round up or /fail| HC[healthchecks.io<br/>check homelab-outside]
  HC -->|flips, read-only key| EX[outside-probe-exporter<br/>monitoring]
  EX --> P[Prometheus]
  BB[blackbox-exporter<br/>public probes, 30 s] --> P
  P -->|slo:* rules| G[Grafana overview]
  P -->|slo:* rules, outage series| C[dashboard collector] --> W[homelab.nedsi.io]
```

## Root cause

Reproduced on 2026-12-07 against the live Prometheus (read-only, through
the tailnet) and the public dashboard; the rules are `origin/main` at
`749fbd3a`.

1. **No samples exist for the outage.** Every series, of every job, stops
   at 21:28:59Z on 2026-12-06 and resumes at 22:31Z: 3,750 to 3,780 seconds
   without a sample for each of the 21 `blackbox-public` targets, the
   internal probes, `up{job="apiserver"}` and the `Watchdog`. The
   Prometheus TSDB is on iSCSI (`iscsi-retain`), which died with the LAN;
   the replacement pod started at about 22:29:35Z. The probes failed only
   in the 7 minutes after the restart (4, 2, 3, 3, 2, 1, 1 failing targets
   from 22:32 to 22:38Z, the recreated pods).
2. **The rules divide by the samples that exist.** Every
   `slo:probe_error:ratio_rate<w>` rule is
   `1 - avg by (app) (avg_over_time(probe_success{job="blackbox-public", ...}[w]))`
   (`slo.yaml` lines 27-96, and 128-152 for observability).
   `avg_over_time` is the sum of the samples over their count, so a window
   without samples leaves both. Proof:
   `sum_over_time(probe_success{app="media"}[30d]) / count_over_time(probe_success{app="media"}[30d])`
   is 0.9989456279504445, identical to 16 digits to
   `slo:availability:ratio_rate30d{app="media"}`. That 30-day figure read
   0.998947 at 21:00Z and 0.998946 at 23:00Z: the 62 minutes moved it by
   one millionth. Only `slo:sli_coverage:ratio_rate30d` dropped, by 0.00144
   (124 of 86,400 expected samples), and it is display-only.
3. **Nothing can alert while the evaluator is dead.** The burn alerts,
   `SLOProbesAbsent` (`absent()` for 15 minutes) and `GatewayDown` are
   evaluated by the same Prometheus, and after the restart the probes
   passed again.
4. **The dashboard inherits it.** The collector reads
   `slo:availability:ratio_rate30d` and `slo:error_budget_remaining:ratio_rate30d`
   (`dashboard/internal/collector/live.go:60, 65`) and builds each daily bar
   with the same `avg_over_time` over the Zurich day (`live.go:139-152`),
   re-read daily (`collector.go:177`). The bar of 2026-12-06 reads 100.00%
   for Immich, Plex, Keycloak, the landing page and the blog; the others
   owe their few tenths to the 22:31-22:38Z recovery.
5. **The measurement never leaves the house.** The `blackbox-public`
   probes run in the cluster and reach the public names through the
   router's NAT loopback (`docs/sre.md`, Service level). The only outside
   signal, the healthchecks.io heartbeat, did see the outage (down at
   21:46:56Z, up at 22:31:23Z, "44 minutes, 27 seconds"), but it measures
   the Watchdog chain (Prometheus, Alertmanager, the house's egress) and
   feeds no figure.

The same mechanism hides more than Sunday. Gaps over 90 seconds in
`probe_success{app="media"}` over the 30 days before 2026-12-07: 26 and 35
minutes on 2026-11-13, 9 h 43 min on 2026-11-15/16 (the NAS hang), 12 h
32 min on 2026-11-17 (the NAS migration, Prometheus scaled to 0), 62
minutes on 2026-12-06, and the short gaps of the table below. Counting
every missing sample as failed would give media 0.9650 instead of 0.9989.
A second, smaller hole: a probe scrape that fails (`up` 0, no
`probe_success`) is also dropped; on 2026-12-07 every target had 0 to 8
such scrapes in its 30 days
(`count_over_time(up) - count_over_time(probe_success)`).

## Decisions

### Absent in-cluster data counts as down

A gap means Prometheus did not measure, not that the apps were down. The
rules still count it as down, because here the measurer shares every
failure domain with what it measures: the LAN and the Turing Pi switch,
the NAS that holds the TSDB, the cluster. The long gaps of the last 30
days (2026-11-15/16, 2026-11-17, 2026-12-06) took the apps down with them.
The short ones did not necessarily: they are Prometheus restarts during
rolling node reboots, measured on the live Prometheus against
`process_start_time_seconds{job="kube-prometheus-stack-prometheus"}` and
`node_boot_time_seconds`:

| Gap (UTC) | Length | At the same time |
| --- | --- | --- |
| 11-10 11:50:51-11:52:51 | 2.0 min | Prometheus restarted 11:51:24, no node boot (on the 120 s boundary: not counted) |
| 11-12 00:30:21-00:32:51 | 2.5 min | cp-1 booted 00:32:28 (rolling node reboots 00:32-00:48) |
| 11-12 00:36:21-00:38:21 | 2.0 min | Prometheus restarted 00:37:05 (not counted) |
| 11-24 12:55:51-12:58:21 | 2.5 min | Prometheus 12:56:47, cp-1 booted 12:57:36 |
| 11-24 16:14:21-16:19:21 | 5.0 min | cp-3 16:10, w-1 16:16:49, Prometheus 16:18:28 |

Nothing shows that every app was down in those minutes. Counting them is
the price of counting the long ones without a second witness, and it is
what `docs/sre.md` already promises: "Everything counts: planned work,
power cuts, upstream bugs". The cost, stated in `docs/sre.md`: each
Prometheus reschedule over 2 minutes charges every app 2 to 5 minutes, 1%
to 2% of its 216-minute monthly budget, and planned work that stops
Prometheus spends every app's budget even if the apps ran. Rejected:
excluding gaps (today's behaviour, the bug); counting a gap only when the
outside probe confirms it (needs the outside results inside Prometheus
with their original timestamps, so a remote-write receiver and an
out-of-order window of days, for a gain only when Prometheus alone
fails); interpolating short gaps from both sides (a guess that a long gap
cannot use).

### How a gap is measured

Gaps are measured from the probe scrapes' own timestamps, not from rule
evaluations, so a promtool test can reproduce one with missing input
samples. `slo:sli_seen:timestamp_seconds` records, every 30 seconds, the
time of the latest `blackbox-public` scrape (`max(timestamp(up))`; `up`
exists for every scrape attempt, successful or not).
`slo:sli_gap_seconds` compares that with the previous recorded value
(`max_over_time(...[31d] offset 1s)`) and records the difference less one
probe interval, only when it exceeds 90 seconds, that is when two
consecutive scrapes are more than 2 minutes apart. It writes one sample
per gap, at the first scrape after it, whether Prometheus was dead (no
evaluation at all) or alive without scrapes (the lookback then returns
nothing after 5 minutes, so nothing is recorded until scrapes resume).

The threshold is deliberate: two scrapes 120 seconds apart are not a gap
(90 seconds counted would be noise from one missed scrape and its retry),
150 seconds count 120 seconds. Restarts of 2 to 5 minutes count, as the
table above shows. The gap is global: one series, one 31-day read every
30 seconds. A single target that stops being scraped while the others go
on is a scrape failure (`up` 0) or a removed target
(`SLOTargetProbeAbsent`), not a gap.

### Scrape failures count

`slo:probe_scrape_failed` records `up == 0` of each probe target with an
`app` label every 30 seconds. `==` without `bool` keeps the value of `up`,
so each sample is 0. The per-target ratio reads `probe_success` and
`slo:probe_scrape_failed` together with one selector,
`{__name__=~"probe_success|slo:probe_scrape_failed", ...}`, and sums by
target: the numerator adds the zeros, the denominator counts both. A
window holding only scrape failures (the blackbox-exporter down) therefore
gives 0 for that target instead of dropping it. One recorded sample per
evaluation matches one probe per 30 seconds, as `slo:probe_fast` already
assumes.

The reviewer's form (`sum or 0 * count(failed)` over `(A + B) or A or B`)
gives the same values; the single-selector form is chosen because it reads
`probe_success` twice per window instead of three times.

### From now on, without a cutoff

Both new inputs are recorded series, so they start empty when the rules
are deployed: the 2026-12-06 gap and every earlier gap and scrape failure
are never counted, the 30-day figures and past daily bars do not move on
deploy, and the change needs no cutoff timestamp to maintain or remove.
The numerators and the existing sample counts still read the raw
`probe_success` history, so the 30-day windows keep their 30 days. Sunday
leaves the window on 2027-01-05 by itself. Counting `up` instead of the
recorded failures was rejected for this reason: `up` has history, so its
0 to 8 failed scrapes per target would count retroactively.

### A target that starts after a gap

The gap series is global, so a target first scraped after a gap still has
that gap in its denominator while the gap is inside the window: a new app
added the day after an outage starts below 100%. Requirement 1.5 states
the exception and `docs/sre.md` says it. Rejected: a per-target gap
(`slo:sli_seen` per target), which reads 31 days for each of 21 targets
every 30 seconds, about 1.9 M samples per evaluation, for a bounded and
rare error (three apps were added in the last month, none after a gap).

### The outside vantage point

The homelab's cloud stays on one provider, AWS, and nothing paid
(operator, 2026-12-07); Cloudflare is DNS only.

| Option | Measures | Resolution and reliability | New parts | Verdict |
| --- | --- | --- | --- | --- |
| Heartbeat flips (existing check) | Prometheus, Alertmanager and the house's egress; not the inbound path (DNS, router forwards, Gateway, TLS) | down 20 min late, outages under 20 min invisible | a read-only API key | rejected: not "reachable from outside" |
| healthchecks.io alone | nothing: it only receives pings, it never probes | | | rejected |
| GitHub Actions schedule | the public names from the internet | GitHub drops most of this repository's scheduled runs: `site-publish` (`20,50 * * * *`) ran 13 times in about 355 slots from 2026-11-30 to 2026-12-07, `renovate-next` (`*/30`) 100 times in 1,547 slots (#2095) | a workflow | rejected: a round every 5 minutes cannot be relied on |
| EventBridge Scheduler and Lambda in the existing AWS account, results to a second healthchecks.io check | the public names from the internet: DNS, WAN, router forwards, Gateway, TLS, the apps | 5 min, invoked at the scheduled minute | a function, a schedule, two roles, a log group, an OpenTofu module, IAM grants for the `tofu` workflow | **chosen** |
| Cloudflare Worker cron | the same | 1-5 min | a second cloud | rejected: Cloudflare is DNS only (operator) |
| UptimeRobot, Better Stack, Grafana Cloud Synthetic Monitoring | the same | 1-5 min | a new third-party account | rejected: a new account and one more party able to notify |

The account already exists, and OpenTofu under `bootstrap/` with GitHub
OIDC is how this repository manages AWS. The function has no access to
the backups: its roles are bound by a permissions boundary that allows
only writing its own logs and invoking itself
([6](#6-aws-permissions)). Cost is nothing: 8,640 invocations a month of
at most 60 seconds at 128 MB on arm64 are under 5% of Lambda's always-free
1 M requests and 400,000 GB-seconds, 8,640 schedule invocations are far
under EventBridge Scheduler's 14 M, and one log line per round is a few
megabytes against CloudWatch Logs' 5 GB. healthchecks.io keeps the results
outside both the house and AWS, so no store is needed in the account.

The contract between the halves is "one ping per round to the check": the
check, the exporter, the rules and the dashboards do not depend on where
the rounds run.

### Cadence and the freshness bound

EventBridge Scheduler with its flexible window off invokes the target at
the scheduled minute, at least once, without a documented bound in
seconds. The time after which the latest round is stale, the freshness
bound, is derived from the cadence, not fixed: the round period (300 s),
plus `L`, the 95th percentile of the rounds' lag behind their 5-minute
slot rounded up to a whole minute and at least 60 s, plus the exporter's
read interval (300 s), plus its scrape interval (60 s). With `L` = 60 s
it is 720 s.

`L` is measured once, in task 3.3, before the rules depend on it: 24 hours
of rounds must record at least 274 of 288 (95%), and a 2-hour sample of
the check's `last_ping`, read every 30 seconds with the read-only key,
gives the lag of each round against its slot. If fewer rounds arrive, the
work stops there and the operator hears why. The bound lives in one
recording rule, `slo:platform_freshness_bound:seconds`, which
`OutsideProbeBlind` and the collector read; Grafana panel 45 copies it
into its thresholds.

### Silence of the outside probe holds the last state

Inside, silence is evidence of an outage; outside, it is AWS's or
healthchecks.io's problem and says nothing about the homelab. So a silent
outside probe holds the state of its last round: the check's period and
grace are set to 30 days each, so silence would flip it only after 60
days, and in practice only a round's own `/fail` or success ping does.
Silence beyond the freshness bound for an hour raises `OutsideProbeBlind`
(`action: review`): nothing a user sees breaks, the figure just stops
learning. Rejected: a short grace so that silence counts as down; an AWS
or healthchecks.io incident of three hours would spend most of a month's
platform budget on someone else's outage.

### What "the platform is up" means

A round probes the public names of the SLO apps that are not hidden apps:
`auth`, `cinema`, `watch`, `media`, `archive`, `cook`, `syncthing`,
`nedsi`, `blog`, `homelab`, `techradar`, `charts` (12), with the URLs of
`platform/blackbox-exporter/probes/probes.yaml` and the checks of
`http_2xx`. The round is down when 6 or more fail: half or more, the
threshold of `GatewayDown`, so one app's outage is that app's problem and
the platform's state needs most of the house. A static site answering
while the NAS is dead does not make the platform up. `theater` and
`wishlist` stay out: the dashboard never shows their state, and the
platform figure is about what the household and the public use.

### The platform carries the same target

The platform figure gets 99.5% over 30 days and an error budget, the "one
number" of `docs/sre.md`. Its row in the Service level table is tier 0.
Its budget follows the same states; exhausted, the agent pass works on
tier 0 reliability (the WAN path, the Gateway, the nodes, the NAS). No
burn alert and no page: `GatewayDown` pages while the cluster can see the
outage, the heartbeat while it cannot.

### Who reads the outside results

A small exporter in the platform layer, `outside-probe-exporter` (Python,
standard library, the pattern of `aws-cost-exporter`), reads the check
every 5 minutes and exposes the outages as pairs of series. Prometheus
computes the 30-day figure from them like every other SLO, so Grafana and
the dashboard read the same number. The dashboard collector reads the same
series for its daily bars, whose Zurich-day bounds it already computes.
Rejected: the collector reading healthchecks.io itself (Grafana's figure
would depend on the public dashboard's app); a per-day gauge from the
exporter (a second implementation of the Zurich days, which the collector
already has, tested for the 23- and 25-hour days).

### When the outside measurement started

`slo:platform_measured_since:timestamp_seconds` is the first round
Prometheus saw: on its first evaluation the minimum of
`outside_probe_last_round_timestamp_seconds`, afterwards the minimum of its
own past values (`min_over_time(...[32d] offset 1s)`), so it keeps the
first value forever. The 30-day figure counts from there until 30 days
have passed, and the dashboard's bars before it are null. Rejected: the
oldest flip of the check (it would depend on whether healthchecks.io
records a new check's first ping as a flip, which nothing here needs to
rely on); a timestamp written into the rules (the merge time is unknown
when the pull request is written).

## Technology stack

Locked with this design:

- Prometheus recording and alerting rules in the existing PrometheusRule
  `homelab-slo`, Prometheus 3.x from kube-prometheus-stack; tests with
  `promtool test rules` (`scripts/ci/promtool-check.sh`).
- AWS, region `eu-central-1`, the homelab's account: Lambda (runtime
  `python3.14`, arm64, standard library only, outside any VPC),
  EventBridge Scheduler, CloudWatch Logs, IAM. OpenTofu 1.12 (the pin of
  `tofu.yaml`) with the providers `hashicorp/aws` 6.75.0 (the pin of
  `bootstrap/aws-backup`) and `hashicorp/archive` (latest 2.x at
  implementation, pinned exactly, with its lock file); state in the
  existing bucket with the existing client-side encryption; applied by the
  `tofu` workflow through GitHub OIDC. Lambda code tested with pytest.
- healthchecks.io (hosted, free plan), API v3, a read-only API key.
- The exporter: Python 3.15 standard library on the pinned
  `python:3.15.2-alpine3.24` image of the other exporters, code in a
  ConfigMap; tests with pytest.
- Go in `dashboard/` with its existing dependencies (no YAML library);
  goldens; Google Go style.
- Grafana dashboard JSON; Kustomize, rendered into `deploy/`, synced by
  Argo CD; SOPS for the key.

## Changes by component

### 1. Recording rules

`platform/kube-prometheus-stack/routes/slo.yaml`. `APPS` stands for the
existing regex
`auth|cinema|theater|watch|media|archive|cook|syncthing|nedsi|blog|homelab|techradar|charts|wishlist|grafana|signoz`.

New, at the top of `homelab.slo.sli` (interval 30s):

```yaml
# Unmeasured time counts as down (docs/sre.md). The seconds without any
# public probe scrape, once per gap over 2 minutes, at the first scrape
# after it. offset 1s reads the previous value; 30 is the probe interval.
- record: slo:sli_gap_seconds
  expr: |
    max(timestamp(up{job="blackbox-public"}))
      - max_over_time(slo:sli_seen:timestamp_seconds[31d] offset 1s)
      - 30
    > 90
- record: slo:sli_seen:timestamp_seconds
  expr: max(timestamp(up{job="blackbox-public"}))
# A probe scrape that returned nothing: a 0 next to probe_success.
- record: slo:probe_scrape_failed
  expr: up{job=~"blackbox-public|blackbox-internal", app!=""} == 0
```

Every `slo:probe_error:ratio_rate<W>` rule of `homelab.slo.sli` and
`homelab.slo.sli-long` (W = 5m, 30m, 1h, 2h, 6h, 1d, 3d, 30d) becomes, with
`SEL` = `job="blackbox-public", app=~"APPS"`:

```yaml
expr: |
  1 - avg by (app) (
    sum by (job, instance, app) (
      sum_over_time({__name__=~"probe_success|slo:probe_scrape_failed", SEL}[W])
    )
    / (
      sum by (job, instance, app) (
        count_over_time({__name__=~"probe_success|slo:probe_scrape_failed", SEL}[W])
      )
      + scalar(sum_over_time(slo:sli_gap_seconds[W]) or vector(0)) / 30
    )
  )
```

The observability rules of `homelab.slo.observability` and `-long` take
the same form with
`SEL` = `job=~"blackbox-public|blackbox-internal", app=~"grafana|signoz|prometheus|alertmanager"`,
`1 - avg(...)` and `labels: {app: observability}`. The header comment of
the file says what an SLO counts and links `docs/sre.md`.
`slo:availability:ratio_rate30d`, `slo:error_budget_remaining:ratio_rate30d`,
`slo:sli_coverage:ratio_rate30d`, the latency rules and every alert stay
as they are.

Cost: each window reads `probe_success` twice (the sum and the count)
instead of once, plus the sparse failure series. For the 30-day app rule
that is about 2.04 M samples against 1.02 M today (the reviewer measured
the three-read form at 3.07 M samples and 0.38 s against 0.15 s). Task 4.7's
live check records `prometheus_rule_group_last_duration_seconds` of
`homelab.slo.sli-long` and `homelab.slo.observability-long` against the
"at most double" limit; if either group more than doubles, its 30d rule
moves to a group of its own with `interval: 5m` in the same pull request
series, before task 5.

New group after `homelab.slo.observability-long`:

```yaml
# The platform from the internet: the outside probe's outages
# (platform/outside-probe), counted since the first round Prometheus saw.
# No figure from facts older than an hour.
- name: homelab.slo.platform
  interval: 2m
  rules:
    # Round period + p95 lag + exporter interval + scrape interval
    # (design: Cadence and the freshness bound), measured in task 3.3.
    - record: slo:platform_freshness_bound:seconds
      expr: vector(720)
    - record: slo:platform_measured_since:timestamp_seconds
      expr: |
        min_over_time(slo:platform_measured_since:timestamp_seconds[32d] offset 1s)
          or min(outside_probe_last_round_timestamp_seconds)
    - record: slo:probe_error:ratio_rate30d
      labels: {app: platform}
      expr: |
        (
          sum(
            clamp_min(
              clamp_max(max by (outage) (outside_probe_outage_end_timestamp_seconds), time())
              - on (outage)
              clamp_min(
                min by (outage) (outside_probe_outage_start_timestamp_seconds),
                scalar(clamp_min(slo:platform_measured_since:timestamp_seconds, time() - 30 * 86400))
              ),
              0
            )
          )
          or vector(0)
        )
        / clamp_min(clamp_max(time() - slo:platform_measured_since:timestamp_seconds, 30 * 86400), 300)
        and on () (time() - max(outside_probe_last_read_timestamp_seconds) < 3600)
```

The `max by` and `min by (outage)` keep the join one-to-one while two
exporter pods overlap in a rollout. The generic rules of
`homelab.slo.sli-long` then give `slo:availability:ratio_rate30d` and
`slo:error_budget_remaining:ratio_rate30d` with `app="platform"`. The
platform has no `slo:app:info`, so no burn alert can fire for it. If task
3.3 measures `L` over 60 s, `720` becomes `660 + L` in that rule and in
panel 45.

### 2. `OutsideProbeBlind`

In `slo.yaml`, group `homelab.slo.platform-alerts`:

```yaml
- alert: OutsideProbeBlind
  expr: |
    absent(outside_probe_source_up)
    or max(outside_probe_source_up) == 0
    or absent(outside_probe_last_round_timestamp_seconds)
    or time() - max(outside_probe_last_round_timestamp_seconds)
      > on () slo:platform_freshness_bound:seconds
  for: 1h
  labels:
    severity: warning
    action: review
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/OutsideProbeBlind.md
    summary: "The outside probe is blind: the platform figure has stopped learning"
    description: >-
      For an hour, either no outside round newer than the freshness bound
      reached healthchecks.io, no round was ever recorded, or
      outside-probe-exporter could not read the check. The platform figure
      holds its last state, and disappears after an hour without a read.
```

With the 720-second bound it fires after 72 minutes of silence. A review
alert means a row in the ALERT table of `docs/sre.md`, a line in
`tests/alertmanager/routes.txt` (`null alertname=OutsideProbeBlind
severity=warning`), `docs/runbooks/alerts/OutsideProbeBlind.md` and its
row in the runbook index. The runbook's causes: the schedule or the
function stopped (no ping), a ping URL that is wrong or missing in the
function (no round ever recorded), the key revoked or healthchecks.io
unreachable from the cluster (`outside_probe_source_up` 0), the exporter
down (absent).

### 3. The outside probe

`bootstrap/outside-probe/lambda/`:

- `targets.json`: a JSON list of the 12 URLs of the platform's names,
  copied from `probes.yaml`; repo-policy keeps them in step
  ([10](#10-repo-policy)).
- `outside_probe.py`, standard library only:
  - `NoRedirect(urllib.request.HTTPRedirectHandler)` whose
    `redirect_request` returns `None`, so a 3xx raises `HTTPError`.
  - `fetch(url) -> int`: an opener with `NoRedirect` and an
    `HTTPSHandler` on `ssl.create_default_context()` (certificate and
    hostname verified), `GET` with `User-Agent: homelab-outside-probe`,
    timeout 10 s; returns the status, raises on any error.
  - `run_round(targets, fetch, ping, log) -> dict`, the testable core:
    probes every target in a `ThreadPoolExecutor(max_workers=len(targets))`;
    a target fails on any exception or a status outside 200-299. Down when
    `failed * 2 >= len(targets)`. Calls `ping(down, body)` with the body
    `up 0/12 lag 3s` (state, failed over total, lag); returns
    `{"round": "up"|"down", "failed": n, "targets": 12}`.
  - `ping(down, body)`: `POST` the body to `PING_URL` or `PING_URL/fail`,
    timeout 10 s, 3 attempts 2 s apart; raises after the third failure.
  - `handler(event, context)`: reads `PING_URL` from the environment and
    the lag from the event's `scheduled` field (an ISO time, see the
    schedule's input). `PING_URL` empty: one `warning` line, return
    without probing. A ping that fails after its retries: one `warning`
    line (`ping failed, round not recorded`, the exception class only).
    Never raises: a round that cannot reach the homelab is a measurement,
    and the schedule does not retry.
- Logs are JSON lines on stdout into CloudWatch Logs: one `info` line per
  round with the state, the counts, the failed hostnames (public names,
  never a hidden app) and the lag. Never the ping URL, an exception
  message (it can hold the URL) or a response body.

`bootstrap/outside-probe/` (an OpenTofu module like `bootstrap/aws-backup`:
`main.tf`, `providers.tf`, `variables.tf`, `outputs.tf`,
`.terraform.lock.hcl`):

- Backend: the state bucket, key `bootstrap/outside-probe/terraform.tfstate`,
  `use_lockfile`, the `encryption` block of `bootstrap/aws-backup`
  (`var.state_passphrase`).
- `var.ping_url`: string, `sensitive = true`, `nullable = false`,
  validation `startswith(var.ping_url, "https://hc-ping.com/")`.
- `data "archive_file" "probe"`: `lambda/outside_probe.py` and
  `lambda/targets.json`, `output_file_mode = "0644"`.
- `aws_cloudwatch_log_group` `/aws/lambda/homelab-outside-probe`,
  retention 14 days.
- `aws_iam_role` `homelab-outside-probe-lambda`: trust
  `lambda.amazonaws.com` with `aws:SourceAccount` the account;
  `permissions_boundary` the boundary of [6](#6-aws-permissions); inline
  policy `logs:CreateLogStream` and `logs:PutLogEvents` on the log group's
  `:*`.
- `aws_lambda_function` `homelab-outside-probe`: `python3.14`, `arm64`,
  handler `outside_probe.handler`, memory 128 MB, timeout 60 s,
  `source_code_hash` from the archive, environment `PING_URL =
  var.ping_url`, the log group above. No reserved concurrency: a round
  ends within 60 s, the schedule fires every 300 s, and reserving one
  would fail on an account whose concurrency limit is 10.
- `aws_iam_role` `homelab-outside-probe-scheduler`: trust
  `scheduler.amazonaws.com` with `aws:SourceAccount` and `aws:SourceArn`
  the ARN of the schedule group `default` (Scheduler refuses a schedule ARN); the boundary; inline policy `lambda:InvokeFunction`
  on the function.
- `aws_scheduler_schedule` `homelab-outside-probe`, group `default`:
  `cron(0/5 * * * ? *)` in UTC, `flexible_time_window { mode = "OFF" }`,
  target the function with input
  `{"scheduled": "<aws.scheduler.scheduled-time>"}`,
  `retry_policy { maximum_retry_attempts = 0, maximum_event_age_in_seconds = 60 }`:
  a late round is a wrong round.

The names have A records only (checked 2026-12-07), and a Lambda outside a
VPC connects over IPv4, which matches the `ip4` preference of `http_2xx`.

### 4. The healthchecks.io check (operator, task 1)

In the project of the heartbeat: a check named `homelab-outside`, slug
`homelab-outside`, simple schedule, period 30 days, grace 30 days (if the
UI offers less, its largest values), no integration (the ntfy one
unticked: Alertmanager stays the only paging path). No ping before the
function's first round, so the check stays `new` until then. Project
Settings, API Access: a read-only API key. The operator puts
`OUTSIDE_PROBE_PING_URL=<ping URL>` and `HEALTHCHECKS_READONLY_KEY=<key>`
in `secrets.local.env`. The agent then sets the Actions secret from that
file without printing it (`gh secret set OUTSIDE_PROBE_PING_URL --repo
ned-si/homelab`, value on stdin), seals the key, and records as test
fixtures, with the key and every `unique_key` replaced by fakes:
`GET /api/v3/checks/?slug=homelab-outside` (one check, status `new`) and
`GET /api/v3/checks/<unique_key>/flips/` of the existing heartbeat check,
which has real flips (a never-pinged check has none).

### 5. The `tofu` workflow

- `.github/workflows/tofu.yaml`: `bootstrap/outside-probe/**` in both
  `paths` lists; the plan loop covers `bootstrap/outside-probe` and writes
  its status as the output `outside_probe`; the plan step gets
  `TF_VAR_ping_url: ${{ secrets.OUTSIDE_PROBE_PING_URL }}`. The `apply`
  job runs when either `aws_backup` or `outside_probe` has changes, with
  one step per module, each skipped when its plan has none; the
  outside-probe step gets the same variable. The workflow comment lists
  the module.
- `scripts/ci/tofu-run.sh`: no change; the variable comes from the
  environment, and `tofu show` prints it as `(sensitive value)`.
- Plans that delete or replace stay refused and are applied by hand
  (`scripts/tofu.sh`), as for `aws-backup`.

### 6. AWS permissions

`bootstrap/github-oidc/main.tf`, applied by hand by the operator
(`scripts/tofu.sh bootstrap/github-oidc apply`), so the apply role still
cannot widen itself:

- `aws_iam_policy` `homelab-outside-probe-boundary`: allows
  `logs:CreateLogStream` and `logs:PutLogEvents` on
  `arn:aws:logs:eu-central-1:<account>:log-group:/aws/lambda/homelab-outside-probe:*`
  and `lambda:InvokeFunction` on
  `arn:aws:lambda:eu-central-1:<account>:function:homelab-outside-probe`;
  nothing else.
- `planned_modules` gains `bootstrap/outside-probe` (state read for the
  plan role); `IamRead` gains `role/homelab-outside-probe-*` and the
  boundary policy; a `ProbeRead` statement allows `lambda:Get*` and
  `lambda:List*` on the function, `scheduler:GetSchedule` and
  `scheduler:ListTagsForResource` on the schedule, `logs:DescribeLogGroups`
  (resource `*`, the action has no resource level) and
  `logs:ListTagsForResource` on the log group.
- The apply role gains, on those ARNs only and without any delete action:
  `lambda:CreateFunction`, `UpdateFunctionCode`,
  `UpdateFunctionConfiguration`, `GetFunction*`, `ListVersionsByFunction`,
  `GetPolicy`, `TagResource`, `ListTags`; `scheduler:CreateSchedule`,
  `UpdateSchedule`, `GetSchedule`, `TagResource`, `ListTagsForResource`;
  `logs:CreateLogGroup`, `PutRetentionPolicy`, `TagResource`,
  `ListTagsForResource`, `DescribeLogGroups`; `iam:CreateRole`,
  `iam:PutRolePolicy` and `iam:PutRolePermissionsBoundary` on
  `role/homelab-outside-probe-*` only with the condition
  `StringEquals iam:PermissionsBoundary = <the boundary ARN>`;
  `iam:GetRole`, `GetRolePolicy`, `ListRolePolicies`,
  `ListAttachedRolePolicies`, `TagRole`, `UpdateAssumeRolePolicy` on those
  roles; `iam:PassRole` on those roles with `iam:PassedToService` in
  `lambda.amazonaws.com` and `scheduler.amazonaws.com`; state read and
  write and the lock object of `bootstrap/outside-probe`.

The boundary is the guard: whatever the apply role writes into the two
roles' policies, their effective rights stay "write this log group,
invoke this function". The backup bucket and its users are untouched.

### 7. The exporter

`platform/outside-probe/`: `exporter.py`, `deployment.yaml`
(ServiceAccount without token, Deployment, Service, ServiceMonitor at
`interval: 1m`), `kustomization.yaml` (namespace `monitoring`,
`configMapGenerator` for `exporter.py`). Name, labels and hardening as
`aws-cost-exporter`: `app.kubernetes.io/name: outside-probe-exporter`,
user 65534, read-only root, no capabilities, requests 5m/32Mi, limit
128Mi, `/healthz` probes on port 9175.

Environment: `API_URL=https://healthchecks.io/api/v3`,
`CHECK_SLUG=homelab-outside`, `INTERVAL=300`, `PORT=9175`,
`LOOKBACK_DAYS=92`, `WINDOW_DAYS=32`, `HC_API_KEY` from Secret
`outside-probe` key `api-key`.

Each read, every `INTERVAL` seconds:

1. `HC_API_KEY` empty or `PENDING`: publish only
   `outside_probe_source_configured 0` and `outside_probe_source_up 0`.
2. `GET {API_URL}/checks/?slug={CHECK_SLUG}` with `X-Api-Key`, timeout
   20 s; validate ([Validation](#validation-of-external-input)).
3. `GET {API_URL}/checks/{unique_key}/flips/?start={now - LOOKBACK_DAYS}`;
   validate.
4. Sort the flips by time. A flip with `up` 0 opens an outage unless one
   is open; a flip with `up` 1 closes the open one; anything else changes
   nothing (a leading `up` 1 is the first round, or the end of an outage
   older than the lookback). No flip at all and status `down`: one outage
   from `now - WINDOW_DAYS`. An outage still open ends at the read time.
5. Clamp every start to `now - WINDOW_DAYS`, keep the outages that end
   after it, and replace the published result in one step. The collector
   accepts starts from `now - 40 days`, so no valid outage is dropped.

Series, on `/metrics`:

| Series | Value |
| --- | --- |
| `outside_probe_source_configured` | 1 with a key, else 0 |
| `outside_probe_source_up` | 1 when the latest read succeeded |
| `outside_probe_last_read_timestamp_seconds` | the time of the latest successful read |
| `outside_probe_up` | 1 for status `up` or `grace`, 0 for `down`; absent for `new` and `paused` |
| `outside_probe_last_round_timestamp_seconds` | the check's `last_ping`; absent while it is null |
| `outside_probe_outage_start_timestamp_seconds{outage}` | an outage's start after the clamp; `outage` is the unclamped start in whole Unix seconds |
| `outside_probe_outage_end_timestamp_seconds{outage}` | its end, the read time while it lasts |

A failed read keeps the last good result and sets
`outside_probe_source_up` to 0. Logs are JSON lines on stdout: `info` at
start and on the first good read, `error` per failed read with the step,
the exception class and the HTTP status, never the key, the
`unique_key`, a URL or a response body.

### 8. Manifests and secrets

- `clusters/homelab/platform/outside-probe.yaml`: an Application
  `outside-probe`, project `platform`, path `deploy/platform/outside-probe`,
  namespace `monitoring`, sync wave 20, the sync policy of
  `aws-exporter.yaml`; listed in `clusters/homelab/platform/kustomization.yaml`.
  `task render` writes `deploy/platform/outside-probe/`.
- `infrastructure/network-policies/88-monitoring.yaml`: `outside-probe-exporter`
  joins the `https-out` selector, its comment naming healthchecks.io.
- `platform/secrets/outside-probe.sops.yaml` and `.example` (Secret
  `monitoring/outside-probe`, key `api-key`, placeholder
  `PUT_THE_READONLY_KEY_HERE`), listed in `platform/secrets/secret-generator.yaml`;
  `scripts/seal-secrets-from-env.sh` maps it to `HEALTHCHECKS_READONLY_KEY`.
- `ci/secret-rotation.tsv`: `platform/secrets/outside-probe.sops.yaml
  api-token <date>` and `actions-secret:OUTSIDE_PROBE_PING_URL static
  <date>`, the class of the heartbeat's URL.

### 9. (removed)

The github-exporter skip of the previous revision is gone: the rounds no
longer run as GitHub workflows.

### 10. repo-policy

A rule `outside-probe` in `scripts/ci/repo_policy.py`, with cases in
`tests/test_repo_policy.py`:

- every entry of `bootstrap/outside-probe/lambda/targets.json` is a target
  of a `probe: public` Probe with module `http_2xx`, and its `app` (the
  Probe's relabel regex) is not a hidden app (`theater`, `wishlist`,
  `seerr` or a name ending in `arr`);
- the list has 12 entries or more and no duplicate;
- every `blackbox-public` Probe has `interval: 30s`, the 30 the rules
  divide by.

### 11. Grafana

`platform/kube-prometheus-stack/dashboards/homelab-overview.json`, row
"Service levels": three stat panels at `y: 12`, `h: 4`, `w: 8`, and every
panel with `y` of 12 or more moves down by 4.

| id | Title | Query | Display |
| --- | --- | --- | --- |
| 43 | Platform, from the internet, 30 days | `slo:availability:ratio_rate30d{app="platform"}` | the unit, decimals and thresholds of panel 12 |
| 44 | Platform error budget left | `clamp_min(slo:error_budget_remaining:ratio_rate30d{app="platform"}, -1)` | as panel 13 |
| 45 | Outside probe, last round | `time() - max(outside_probe_last_round_timestamp_seconds)` | seconds; green under the freshness bound (720), amber under the bound plus an hour (4320), red from there, when `OutsideProbeBlind` fires |

Panels 12 and 13 list `platform` with the apps without a change. Panel
12's description says that the apps are measured in the cluster with
unmeasured time counted as down, and the platform from the internet.

### 12. Collector, snapshot version 14 and the page

The availability expression has one builder in `live.go`,
`probeRatio(sel, window string) string`, which returns the per-target
ratio of [1](#1-recording-rules) (the `sum by (job, instance, app)`
quotient) for a selector and a window (`30d`, `86400s`); `todayValues`
wraps it in `avg(...)` (observability) or `avg by (app) (...)`. Finished
days are still read once per Zurich day.

The pinning test reads `../../../platform/kube-prometheus-stack/routes/slo.yaml`
as text (the module has no YAML library and gains none): it finds the
first line `- record: slo:probe_error:ratio_rate30d` (the apps rule of
`homelab.slo.sli-long`, which comes before the observability groups),
takes the `expr: |` block that follows (the lines indented deeper than
`expr:`), and compares it with
`"1 - avg by (app) (" + probeRatio(`job="blackbox-public", app=~"APPS"`, "30d") + ")"`,
`APPS` read from the same rule, after collapsing every run of whitespace
to one space and trimming spaces next to brackets.

The platform, in a new `dashboard/internal/collector/platform.go`, read
every cycle as part of the availability block:

- `slo:availability:ratio_rate30d{app="platform"}` and
  `slo:error_budget_remaining:ratio_rate30d{app="platform"}`, optional;
- `slo:platform_measured_since:timestamp_seconds`, optional;
- `time() - max(outside_probe_last_read_timestamp_seconds)`, optional:
  absent or 3600 or more makes every platform figure null and the state
  `none`;
- the state: `max(outside_probe_up) and on () (time() -
  max(outside_probe_last_round_timestamp_seconds) < on ()
  slo:platform_freshness_bound:seconds)`; empty gives `none`;
- `min by (outage) (outside_probe_outage_start_timestamp_seconds)` and
  `max by (outage) (outside_probe_outage_end_timestamp_seconds)`, joined
  by `outage` in Go. A pair with an end before its start, a value outside
  `[now - 40 days, now + 10 minutes]` or a missing half is dropped, with a
  warning log and `collect_errors_total{source="prometheus"}`.

`platformDaily(outages []span, since, now time.Time, days []time.Time)
[]*float64`, a pure function: for each Zurich day `[d0, d1)` (`d1` is the
next midnight, `now` for today), null when `d1` is not after `since`;
otherwise `lo = max(d0, since)` and the value is
`1 - overlap(outages, lo, d1) / (d1 - lo)`, clamped to `[0, 1]`.

`dashboard/internal/snapshot`: `Version = 14`; `Availability` gains
`Platform LiveApp` (`json:"platform"`) with `ID` `platform` and `Name`
`Platform`, constants in `shown.go`; the schema requires it with the
bounds of an app (numbers, `state` `up`, `down` or `none`, the fixed id
and name); `Validate` refuses another id or name and a daily list that is
not 30 long. The fixtures, `pushfixture` and
`internal/web/testdata/snapshot.json` gain it. The rollout rule of version
3 applies.

`dashboard/internal/web`: `card()` builds the platform card like an app's
(status, since, budget, bars); the template renders it first in the
Availability cards, with one meta line under the title. Strings; the
operator reviews the French live after the merge:

| Key | English | French |
| --- | --- | --- |
| `app.platform` | Platform | Plateforme |
| `card.platform` | Up when more than half of the sites answer from the internet. | En ligne quand plus de la moitié des sites répondent depuis Internet. |
| `availability.intro` (changed) | The rolling 30 days to now. Each app is probed every 30 seconds through its public name, and time without a measurement counts as down. The platform is probed from the internet every 5 minutes. The last bar is today so far. | Les 30 derniers jours jusqu’à maintenant. Chaque application est sondée toutes les 30 secondes par son nom public, et le temps sans mesure compte comme une panne. La plateforme est sondée depuis Internet toutes les 5 minutes. La dernière barre est la journée en cours. |

Goldens: `full`, `fr-full`, `empty`.

### 13. Deploy and smoke (task 6)

The image is built by `dashboard-publish` after task 5 merges, so the
digest of both Deployments in `apps/homelab-dashboard/` and the smoke
change go in their own pull request (repo-policy `smoke-after-image`).
The PostSync smoke gains, after the `restore_pending` check:
`grep -q '"platform": *{' /tmp/body || { echo "FAIL $base/snapshot.json:
no platform"; fail=1; }`, with the comment updated to version 14. If
Renovate's digest pull request merges first, task 6 is the smoke change
alone.

### 14. Documentation

Each file changes in the pull request of the task that makes the change.

| File | Task | Change |
| --- | --- | --- |
| `docs/bootstrap.md` | 2, 3 | OpenTofu state and Drift detection: the module `bootstrap/outside-probe`, the apply role's bounded rights, the hand apply of `github-oidc`, the Actions secret it reads. |
| `docs/decisions.md` | 3, 4 | A short entry: the homelab's cloud is AWS only, Cloudflare is DNS only, so the outside probe runs in the account behind a permissions boundary. "One paging path": the outside check has no integration; healthchecks.io notifies only for the heartbeat. |
| `docs/secrets.md` | 3, 4 | The Actions secret `OUTSIDE_PROBE_PING_URL` (also in the encrypted tofu state and the function's configuration), the Secret `monitoring/outside-probe`, their rotation. |
| `docs/sre.md` | 4 | Service level: the `platform` row (tier 0); the availability definition (scrape failures and gaps of two scrapes more than 2 minutes apart count as failed probes from the deploy date; earlier gaps do not, by decision; a gap also counts against a target added after it); the cost of a Prometheus reschedule (2 to 5 minutes, 1% to 2% of every app's budget); the platform definition; the "Not seen" bullet replaced by the platform figure; planned work that stops Prometheus spends budget; a Prometheus restart loop pages `SLOErrorBudgetBurnFastPersistent` once per app ([Edge cases](#edge-cases)). Error-budget policy: the read command's expected lines include `observability` and `platform`; the platform's exhausted state. ALERT table: `OutsideProbeBlind`. Why it is like this: unmeasured time counts as down; the outside probe in AWS with silence holding the state; half of the names. |
| `docs/observability.md` | 4 | SLOs: the new rules and why, the full SLO app list (the current paragraph lacks techradar, charts and wishlist), what `slo:sli_coverage` still means, the platform rules and the freshness bound. A new section "Outside probe" after "Heartbeat": the schedule and the function, the check's settings, the exporter and its series, how to read the figure, how to turn it on, what silence does, where the function's logs are. |
| `docs/runbooks/alerts/OutsideProbeBlind.md`, `README.md` | 4 | The runbook (what it means, the four causes of [2](#2-outsideprobeblind) and how to tell them apart from the exporter's series and the check's UI, the fix of each, how it resolves) and its index row. |
| `.kiro/specs/observability-alerting/` | 4 | Requirement 1: the counting of unmeasured time and the platform figure as acceptance criteria with their checks; design: the outside probe in the components table; tasks: a history line linking this spec. |
| `docs/homelab-dashboard.md` | 5 | Cards: the Platform card and the intro; snapshot version 14. |
| `.kiro/specs/homelab-dashboard/design.md` | 5 | One line: version 14 is version 13 plus `availability.platform`, linking this spec. |

## Validation of external input

| Input | Rule | On failure |
| --- | --- | --- |
| healthchecks.io check list | HTTP 200, a JSON object whose `checks` is a list with exactly one element; `unique_key` a lower-case hex string of 1 to 64 characters (it goes into a URL path); `status` one of `new`, `up`, `grace`, `down`, `paused`; `last_ping` null or an ISO 8601 time with offset, not after now + 5 minutes; `n_pings` an integer of 0 or more (`bool` refused) | the read fails: `outside_probe_source_up` 0, the last good result kept, an `error` log line; retried at the next interval |
| healthchecks.io flips | HTTP 200, an object whose `flips` is a JSON list of at most 30,000 objects (more than one flip per round over 92 days cannot happen); `timestamp` an ISO 8601 time with offset, not after now + 5 minutes; `up` the integer 0 or 1 | the same |
| `HC_API_KEY` | required; empty or `PENDING` means not configured | the source is skipped, `outside_probe_source_configured` 0 |
| The function's `PING_URL` | required; `var.ping_url` must start with `https://hc-ping.com/` | the plan fails (validation); at run time an empty value records no round, one `warning` log line |
| The schedule's `scheduled` field | optional; an ISO 8601 time | missing or invalid: the lag is logged and sent as `?`, the round runs |
| `targets.json` | repo-policy `outside-probe` ([10](#10-repo-policy)); at run time a JSON list of 1 to 50 `https://` strings | CI fails; at run time an invalid file records no round, one `error` log line |
| Outage series read by the collector | a start and an end, end not before start, both within `[now - 40 days, now + 10 minutes]` | the pair is dropped, a warning log, `collect_errors_total{source="prometheus"}` |

## Error handling

| Operation | Failure | Recoverable | Result | Logged and seen as |
| --- | --- | --- | --- | --- |
| A round's probe of one name | DNS, connect, TLS, timeout, a redirect, a code outside 2xx | it is the measurement | that name counts as failed | its hostname in the round's `info` line |
| A round's ping | network, a 4xx or 5xx after 3 attempts | yes, next round | no round recorded; the check holds its state | `warning` in the function's log; panel 45, `OutsideProbeBlind` after an hour beyond the bound |
| The schedule | AWS delays or skips an invocation | yes | fewer rounds; the check holds its state | panel 45, `OutsideProbeBlind` |
| The function | a crash or a 60 s timeout | yes, next round | no round recorded | the Lambda `Errors` metric in AWS (not monitored); panel 45, `OutsideProbeBlind` |
| `tofu` apply of the module | a destructive plan, an AWS error, a missing grant | yes | the function keeps its last deployed version | the run fails, `GitHubWorkflowFailed` as for `aws-backup` |
| Exporter read | connection, timeout (20 s), 401 or 403 (key revoked), 429, 5xx, invalid JSON, a validation rule | yes, next interval | the last good result kept, `outside_probe_source_up` 0 | an `error` log line; `OutsideProbeBlind` after an hour; after an hour without a good read the platform figure is absent |
| Exporter start without a good read | any of the above | yes | no outage or round series; the platform rules give nothing | the dashboard and Grafana show no data for the platform |
| Platform rules | the exporter absent or stale for an hour | yes | no `app="platform"` series | Grafana "No data", the card "No data" |
| Gap rules | no scrape history (just deployed, TSDB lost) | not needed | no gap counted | `slo:sli_coverage` shows the shorter window |
| Collector, platform queries | Prometheus error | yes | the availability block keeps its last value (as every block) | `collect_errors_total{source="prometheus"}`, the block's log line |
| Collector, platform queries | empty results, stale facts | not an error | null figures, state `none` | the card reads "No data" |
| Web role during the rollout | a version 13 push to a version 14 pod, or the reverse | yes, within a minute or two | refused, the last good snapshot stays | `push_rejected_total{reason="schema"}` |

No failure of the outside probe pages: it changes no user-facing
behaviour, and the heartbeat and `GatewayDown` still page for the
outages it measures.

## Invariants

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| Gaps and scrape failures count only after the rules are live | the recorded series start empty; the promtool case of a target that starts late | it follows from the data, so nothing has to remember a cutoff |
| The public probes run every 30 s | repo-policy `outside-probe` | the rules divide by 30 and the coverage rule by 2,880; a changed interval would skew every figure silently |
| The outside probe names only public Probe targets and no hidden app | repo-policy `outside-probe` | a drifted list would measure the wrong names |
| The probe's AWS roles can only write their logs and invoke the function | the permissions boundary, applied by hand in `github-oidc`; the `iam:PermissionsBoundary` condition on the apply role | the account holds the backups; the apply role runs from CI and must not be able to mint a wider role |
| Only Alertmanager pages | the check has no integration (operator, task 1); `docs/decisions.md` | the read-only key cannot see integrations, so CI cannot check it; the runbook says how to look |
| The platform figure comes from facts at most an hour old | the `and on ()` guard of the rule; the collector's freshness query | so a stopped exporter shows "No data" instead of an old number |
| One freshness bound | the recording rule `slo:platform_freshness_bound:seconds`, read by the alert and the collector | the bound depends on the measured cadence and changes in one place |
| The dashboard's daily bars match the rules | one expression builder, pinned by the text test of [12](#12-collector-snapshot-version-14-and-the-page) | the two are read side by side |
| The snapshot carries numbers, `state` and the fixed Platform id and name only | the schema and `Validate` | the page is public |

## Edge cases

- **A gap across Zurich midnight** counts on the day it ends, in the
  daily bars. The 30-day figure is unaffected. 2026-12-06 would have been
  one such day (22:28 to 23:31 Zurich).
- **A gap that started before a window** counts whole while its end is
  inside the window: at most one gap at the 30-day boundary, for at most
  the length of that gap.
- **A target added after a gap** carries the gap while it is in the
  window ([A target that starts after a gap](#a-target-that-starts-after-a-gap)).
- **Prometheus alive but not scraping, after a failed scrape**: `up` 0
  stays in the 5-minute lookback, so `slo:probe_scrape_failed` keeps
  recording for up to 5 minutes of the gap, which the gap also counts.
  Both count the time as down; the double count is bounded by 5 minutes
  per gap and needs a scrape failure just before it.
- **A clock jump** (the boards have no RTC battery): backwards makes a
  negative difference, which the `> 90` filter drops; forwards by more than
  2 minutes counts as a gap.
- **Two scrapes 2 minutes apart or less** (one missed scrape): nothing
  counts; the missing sample stays unmeasured.
- **The fast burn after a gap**: a gap over about 5 minutes fills the 5m
  and 1h windows, so `SLOErrorBudgetBurnFast` (INFO) fires for every app
  for a few minutes after Prometheus is back, and inhibits their pod and
  workload alerts meanwhile. The 5m window empties 5 minutes after the
  gap, so one gap cannot make `SLOErrorBudgetBurnFastPersistent` page.
- **Repeated gaps**: a 3-minute gap every 4 minutes (a Prometheus restart
  loop) keeps the error at 0.75 in the 5m and 1h windows, 150 times the
  budget rate, so after 30 minutes `SLOErrorBudgetBurnFastPersistent`
  pages, once per app (`group_by: [alertname, namespace, app]`). This is
  kept: Prometheus losing three minutes in four for half an hour needs a
  person, and the fast burn inhibits the pod alerts that would otherwise
  say so. Suppressing the per-app pages with an `unless` on recent gaps
  would leave that incident without any page. The promtool case pins the
  result and `docs/sre.md` says it.
- **A WAN-only outage** (fibre, ISP, a lost router forward): in the
  platform figure. The per-app figures see it only if the NAT loopback
  path fails too.
- **The first round after the deploy**: the platform card reads "since
  <date>" for 30 days, its bars before that day are null.
- **Flapping at the threshold** makes an outage per down round; at most
  one series pair per round over 32 days.
- **A WAN outage longer than an hour**: the exporter cannot read the check
  from inside, the platform figure goes absent, and comes back complete
  with the outage once the WAN is back.
- **An AWS region incident**: no rounds, the check holds its state,
  `OutsideProbeBlind` after an hour beyond the bound. The platform figure
  learns nothing meanwhile, by decision.
- **Two exporter pods during a rollout**: the rules and the collector
  aggregate by `outage`.

## Testing

Unit tests, all in CI:

- **promtool**, `tests/prometheus/slo_test.yaml`, input interval 30s:
  - the regression case: `up` and `probe_success` of `media` as
    `1x119 _x240 1x119`; at 240m `slo:availability:ratio_rate30d{app="media"}`
    is 0.5 (240 results over 240 results and 240 missing probes) and
    `slo:error_budget_remaining:ratio_rate30d` is -99, where the old
    expression gives 1;
  - two apps with that gap, both 0.5; the observability figure with that
    gap;
  - the boundary: `1x119 _x3 1x119` (120 s between scrapes) at 1, and
    `1x119 _x4 1x119` (150 s) at 240/244;
  - scrape failures: `up` `1x119 0x120` with `probe_success` `1x119` at
    about 0.5; only failures: `up` `0x20` without `probe_success` gives
    `slo:probe_error:ratio_rate5m` 1 at 10m;
  - late targets: `_x120 1x119` without a gap at 1; after a gap, `media`
    `1x2 _x5 1x119` (the scrapes at 60 s and 240 s are 180 s apart, 150 s counted)
    and `charts` `_x10 1x119`: `charts` at 0.96 (120 over 125) at 64m30s;
  - `SLOErrorBudgetBurnFast` firing for `media` a few minutes after the
    120-minute gap ends, `SLOErrorBudgetBurnFastPersistent` silent;
  - repeated gaps: `media` `1x1 _x6` repeated 10 times (40 minutes),
    `SLOErrorBudgetBurnFastPersistent` firing for `media` at 40m;
  - platform: round series from 600, an outage 1200-1800, reads current:
    at 3000 s availability 0.75 and budget -49; an open outage counted to
    now; an outage that started 31 days ago counted from the window start
    (exporter series at a 1h interval); the read series frozen, no platform
    series an hour later; `slo:platform_measured_since:timestamp_seconds`
    still 600 when the round series has moved on;
  - `OutsideProbeBlind`: fires after 1h with the exporter absent, with
    `outside_probe_source_up` 0, with rounds 13 minutes old, and with
    `outside_probe_source_up` 1 and no round series; silent with rounds 10
    minutes old.
- **pytest**: `tests/test_outside_probe_lambda.py` (`run_round` with a
  fake fetch: 6 of 12 failed is down, 5 is up; `NoRedirect` turns a 302
  into a failure; a TLS error, a timeout and a 500 each fail one name; the
  ping goes to `PING_URL` or `PING_URL/fail` with the body; a failing ping
  retried 3 times then logged; an empty `PING_URL` probes nothing; a fake
  ping URL never appears in the captured logs);
  `tests/test_outside_probe_exporter.py` (flips to outages from the
  recorded heartbeat fixture, the clamp to `now - WINDOW_DAYS`, each
  validation rule, a failed read keeping the last good result, `PENDING`,
  the metrics text, no secret in logs); `test_repo_policy.py` (the
  `outside-probe` rule).
- **Go**: the expression builder pinned against the rule's text;
  `platformDaily` as a table (before the first round, the first day, an
  outage across midnight, 23- and 25-hour days, stale facts); the
  availability block with a fake querier; `Validate`; the goldens;
  `TestCatalogue`.

Integration, before merge: `task render` and the `render` job
(kubeconform, Kyverno, repo-policy), `tests/test_dashboards.py` for the
Grafana JSON, the `dashboard` job, the `alertmanager` job with the new
route line, the `tofu` plan of both AWS modules in the pull request
comment. The exporter is not booted on kind (it needs a Secret and the
internet).

Live, read-only: after task 3, the check flips `new` to `up`, the cadence
gate of task 3.3 passes, and the operator reads `up 0/12` in the check's
ping log (proof that the function reaches the public names and their TLS
from AWS); after task 4, the rules return their series, every per-app
30-day figure equals its value before the merge within 0.0001, the two
30-day groups at most doubled, the exporter reports
`outside_probe_source_up 1` and a round timestamp, panels 43 to 45 show
values. No outage is staged to test it: the promtool cases are the proof,
and the next real outage is the live one.

## Rollout and rollback

1. Task 1, the operator: the check and the key. Nothing changes.
2. Task 2 merges and the operator applies `bootstrap/github-oidc` by hand.
   Until then the `tofu` runs on main fail with "plan-only module(s) with
   pending changes", as designed. Rollback: revert and apply by hand.
3. Task 3 merges: the `tofu` apply creates the function, roles, log group
   and schedule; rounds start. Rollback: revert the pull request, then
   `scripts/tofu.sh bootstrap/outside-probe destroy` by hand (the apply
   role cannot delete); the check keeps its flips harmlessly.
4. Task 4 merges: Argo CD syncs the rules and the exporter. The figures do
   not move. Rollback: revert; the rules go back to `avg_over_time`.
5. Task 5 merges: `dashboard-publish` builds the version 14 image; nothing
   is deployed. Task 6 moves both dashboard Deployments to it; during the
   rollout the web role refuses the other version's pushes for a minute or
   two. Rollback: revert task 6; version 13 ignores the platform series.

## Seen on the way

- `docs/sre.md`, Paging, still says that GitHub Actions post to ntfy
  directly for a person's action, which `docs/decisions.md` ("One paging
  path", 2026-12-03) and observability-alerting 3.2 contradict: #2259.
- The latency and backup-freshness SLOs drop unmeasured time the same
  way: #2260.
- During the 2026-12-06 recovery, `CanaryTokenTouched [pod-token]` paged
  at 22:32:22Z while pods were recreated, and
  `PrometheusOutOfOrderTimestamps` was pending from 22:44 to 22:48Z after
  the restart. Follow-ups of the incident, not of this spec.

## Responses to the review (2026-12-07)

| # | Finding | Response |
| --- | --- | --- |
| 1 | GitHub drops most scheduled runs | Addressed. GitHub Actions is out (measured again: `site-publish` 13 of about 355 slots since 2026-11-30). The reviewer's Cloudflare Worker is out too: the operator keeps the cloud on AWS and Cloudflare DNS only. The rounds run in an AWS Lambda function on EventBridge Scheduler in the existing account, free tier, behind a permissions boundary ([vantage point](#the-outside-vantage-point), [3](#3-the-outside-probe), [5](#5-the-tofu-workflow), [6](#6-aws-permissions)). The state threshold, `OutsideProbeBlind` and panel 45 use a freshness bound derived from the cadence measured in task 3.3 ([Cadence](#cadence-and-the-freshness-bound)); requirement 2.1 and acceptance criterion 7 name it. |
| 2 | A window of only scrape failures drops the target | Addressed with a single-selector form that sums `probe_success` and the zero-valued failure series by target, equal in value to the proposed form and one read cheaper; promtool case `up 0x20` added; `probeRatio` mirrors it. |
| 3 | A gap is charged to later targets | Addressed as proposed: requirement 1.5 amended, a promtool case at 0.96, `docs/sre.md` states it, the per-target gap rejected for its cost. |
| 4 | `OutsideProbeBlind` silent without any round | Addressed: `or absent(outside_probe_last_round_timestamp_seconds)`, a promtool case, a runbook cause. |
| 5 | Wrong evidence for the gap decision and threshold | Addressed: the measured table replaces both claims, `docs/sre.md` states the 1-2% cost per reschedule, the 2-minute threshold is kept as a deliberate choice with the 120 s and 150 s boundary cases. |
| 6 | Cost estimate | Addressed: the form now reads `probe_success` twice (about 2.04 M samples for the 30d rule); task 4.7 records both group durations against the limit, with the 5m-group fallback. |
| 7 | Empty flips fixture | Addressed: the flips fixture comes from the heartbeat check. |
| 8 | Fallback outage outside the collector's bound | Addressed: the exporter clamps every start to `now - WINDOW_DAYS`; a pytest case pins it. |
| 9 | Repeated gaps page per app | Addressed by a promtool case and documentation: the per-app pages are kept, with the reason in [Edge cases](#edge-cases) and `docs/sre.md`. |
| 10 | `bash -e` in the GitHub step | Moot: no GitHub workflow; the function's handler never raises and is tested for it. |
| 11 | Requirement 4.1 wording | Addressed: "no URL of a hidden app and no secret". |
| 12 | Requirement 4.3 omits `state` | Addressed (now 4.4). |
| 13 | Separate issue not opened | Addressed: #2259, on the board in Backlog. |
| 14 | Other SLOs with the same mechanism | Addressed: Out of scope bullet, #2260, on the board in Backlog. |
| 15 | Overlap with open o11y-compare pull requests | Addressed: a note in tasks 4 and 5. |
| 16 | French review holds the rules fix | Addressed: the collector, snapshot and page are task 5, its own pull request after task 4. |
| 17 | Ambiguous pinning test | Addressed: the text-scan test of [12](#12-collector-snapshot-version-14-and-the-page). |
| 18 | "An hour" against 75 minutes | Addressed: requirement 2.5 says an hour beyond the freshness bound, 72 minutes with 720 s. |
