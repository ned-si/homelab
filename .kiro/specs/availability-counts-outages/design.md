# Design: availability-counts-outages

## Overview

Two changes, one topic. First, the in-cluster availability rules stop
dropping unmeasured time: a stretch without probe scrapes, and a probe
scrape that returned nothing, count as failed probes from the moment the
rules are live. Second, a probe outside the house measures the platform as
a whole: a scheduled GitHub Actions workflow probes the public names every
5 minutes and reports each round to a second healthchecks.io check, an
exporter in the cluster reads that check's history, and recording rules
turn it into `slo:availability:ratio_rate30d{app="platform"}`. Grafana's
overview and the public dashboard show the platform figure first, next to
the per-app figures. Nothing is backfilled: both changes only see what
happens after they are deployed (operator, 2026-12-07).

```mermaid
flowchart LR
  GH[GitHub Actions<br/>outside-probe, every 5 min] -->|round up or /fail| HC[healthchecks.io<br/>check homelab-outside]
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
minutes on 2026-12-06, and six of 2 to 5 minutes. Counting every missing
sample as failed would give media 0.9650 instead of 0.9989. A second,
smaller hole: a probe scrape that fails (`up` 0, no `probe_success`) is
also dropped; on 2026-12-07 every target had 0 to 8 such scrapes in its
30 days (`count_over_time(up) - count_over_time(probe_success)`).

## Decisions

### Absent in-cluster data counts as down

A gap means Prometheus did not measure, not that the apps were down. The
rules still count it as down, because here the measurer shares every
failure domain with what it measures: the LAN and the Turing Pi switch,
the NAS that holds the TSDB, the cluster. Every multi-minute gap of the
last 30 days was a platform failure or planned work that took the apps
down with it (list above). Counting it is also what `docs/sre.md` already
promises: "Everything counts: planned work, power cuts, upstream bugs".
Rejected: excluding gaps (today's behaviour, the bug); counting a gap only
when the outside probe confirms it (needs the outside results inside
Prometheus with their original timestamps, so a remote-write receiver and
an out-of-order window of days, for a gain only when Prometheus alone
fails); interpolating short gaps from both sides (a guess that a long gap
cannot use).

The consequence, stated in `docs/sre.md`: planned work that stops
Prometheus for longer than 2 minutes spends every app's budget, even if
the apps ran. The NAS migration of 2026-11-17 would have exhausted every
budget, and the apps were down then too.

### How a gap is measured

Gaps are measured from the probe scrapes' own timestamps, not from rule
evaluations, so a promtool test can reproduce one with missing input
samples. `slo:sli_seen:timestamp_seconds` records, every 30 seconds, the
time of the latest `blackbox-public` scrape (`max(timestamp(up))`; `up`
exists for every scrape attempt, successful or not).
`slo:sli_gap_seconds` compares that with the previous recorded value
(`max_over_time(...[31d] offset 1s)`) and records the difference less one
probe interval, only when it exceeds 90 seconds, that is when more than 2
minutes passed without a scrape. It writes one sample per gap, at the
first scrape after it, whether Prometheus was dead (no evaluation at all)
or alive without scrapes (the lookback then returns nothing, so nothing is
recorded until scrapes resume).

The 2-minute threshold ignores a Prometheus restart (about a minute) and
a missed evaluation (`prometheus_rule_group_iterations_missed_total` was 0
on 2026-12-07); those minutes stay unmeasured and uncounted, as today.
The gap is global: one series, one 31-day read every 30 seconds. A single
target that stops being scraped while the others go on is a scrape
failure (`up` 0) or a removed target (`SLOTargetProbeAbsent`), not a gap.

### Scrape failures count

`slo:probe_scrape_failed` records `up == 0` of each probe target with an
`app` label every 30 seconds, and the denominators add its count. One
recorded sample per evaluation matches one probe per 30 seconds, as
`slo:probe_fast` already assumes.

### From now on, without a cutoff

Both new inputs are recorded series, so they start empty when the rules
are deployed: the 2026-12-06 gap and every earlier gap and scrape failure
are never counted, the 30-day figures and past daily bars do not move on
deploy, and the change needs no cutoff timestamp to maintain or remove.
The numerators and the existing sample counts still read the raw
`probe_success` history, so the 30-day windows keep their 30 days. Sunday
leaves the window on 2027-01-05 by itself.

### The outside vantage point

| Option | Measures | Resolution | New parts | Verdict |
| --- | --- | --- | --- | --- |
| Heartbeat flips (existing check) | Prometheus, Alertmanager and the house's egress; not the inbound path | down 20 min late, outages under 20 min invisible | a read-only API key | rejected: not "reachable from outside" |
| GitHub Actions schedule, results to a second healthchecks.io check | the public names from the internet: DNS, WAN, router forwards, Gateway, TLS, the apps | 5 min, more when GitHub delays the schedule | a workflow, a check, a read-only key, an exporter | **chosen** |
| Cloudflare Worker cron with D1 | the same | 1 min | a JavaScript Worker, D1, a deploy path and a new provider in OpenTofu, two Cloudflare tokens | rejected for now: four new parts for a finer resolution the 216-minute budget does not need |
| UptimeRobot, Better Stack, Grafana Cloud Synthetic Monitoring | the same | 1-5 min | a new third-party account; Grafana Cloud's free tier keeps 14 days | rejected: a new account and its terms, and one more party able to notify |
| AWS Lambda on a schedule | the same | 1 min | compute, IAM and a store in the account that holds the backups | rejected: widens the backup account's blast radius |

GitHub and healthchecks.io are both already trusted here, cost nothing for
a public repository and a second free check, and need no new account. The
contract between the two halves is "a ping per round to the check": a
Cloudflare Worker can replace the workflow later without touching the
exporter, the rules or the dashboards. GitHub documents that scheduled
runs can be delayed at busy times, mostly at the top of the hour, so the
cron runs at minutes 2, 7, ..., 57; the resulting error is a few minutes
per outage, against a budget of about 216 minutes a month.

### Silence of the outside probe holds the last state

Inside, silence is evidence of an outage; outside, it is GitHub's or
healthchecks.io's problem and says nothing about the homelab. So a silent
outside probe holds the state of its last round: the check's period and
grace are set to 30 days each, so silence would flip it only after 60
days, and in practice only a round's own `/fail` or success ping does. Silence for an hour raises
`OutsideProbeBlind` (`action: review`): nothing a user sees breaks, the
figure just stops learning. Rejected: a short grace so that silence counts
as down; a GitHub Actions incident of three hours would spend most of a
month's platform budget on someone else's outage.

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
workflow's logs are public.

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
- GitHub Actions on `ubuntu-26.04`, a bash step with `curl`, no third-party
  action.
- healthchecks.io (hosted, free plan), API v3, a read-only API key.
- The exporter: Python 3.15 standard library on the pinned
  `python:3.15.2-alpine3.24` image of the other exporters, code in a
  ConfigMap; tests with pytest.
- Go in `dashboard/` with its existing dependencies; goldens; Google Go
  style.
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
# A probe scrape that returned nothing counts as a failed probe.
- record: slo:probe_scrape_failed
  expr: up{job=~"blackbox-public|blackbox-internal", app!=""} == 0
```

Every `slo:probe_error:ratio_rate<W>` rule of `homelab.slo.sli` and
`homelab.slo.sli-long` (W = 5m, 30m, 1h, 2h, 6h, 1d, 3d, 30d) becomes:

```yaml
expr: |
  1 - avg by (app) (
    sum_over_time(probe_success{job="blackbox-public", app=~"APPS"}[W])
    / (
      (
        (
          count_over_time(probe_success{job="blackbox-public", app=~"APPS"}[W])
          + count_over_time(slo:probe_scrape_failed{job="blackbox-public", app=~"APPS"}[W])
        )
        or count_over_time(probe_success{job="blackbox-public", app=~"APPS"}[W])
      )
      + scalar(sum_over_time(slo:sli_gap_seconds[W]) or vector(0)) / 30
    )
  )
```

The `or` keeps a target without scrape failures in the window (the `+`
alone would drop it). The observability rules of
`homelab.slo.observability` and `-long` take the same form with
`job=~"blackbox-public|blackbox-internal", app=~"grafana|signoz|prometheus|alertmanager"`,
`1 - avg(...)` and `labels: {app: observability}`. The header comment of
the file says what an SLO counts and links `docs/sre.md`.
`slo:availability:ratio_rate30d`, `slo:error_budget_remaining:ratio_rate30d`,
`slo:sli_coverage:ratio_rate30d`, the latency rules and every alert stay
as they are. A 2-minute group reading 30 days now runs two range functions
instead of one: about 0.6 s every 2 minutes instead of 0.29 s.

New group after `homelab.slo.observability-long`:

```yaml
# The platform from the internet: the outside probe's outages
# (platform/outside-probe), counted since the first round Prometheus saw.
# No figure from facts older than an hour.
- name: homelab.slo.platform
  interval: 2m
  rules:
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
              clamp_min(min by (outage) (outside_probe_outage_start_timestamp_seconds), time() - 30 * 86400),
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
platform has no `slo:app:info`, so no burn alert can fire for it.

### 2. `OutsideProbeBlind`

In `slo.yaml`, group `homelab.slo.platform-alerts`:

```yaml
- alert: OutsideProbeBlind
  expr: |
    absent(outside_probe_source_up)
    or max(outside_probe_source_up) == 0
    or time() - max(outside_probe_last_round_timestamp_seconds) > 900
  for: 1h
  labels:
    severity: warning
    action: review
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/OutsideProbeBlind.md
    summary: "The outside probe is blind: the platform figure has stopped learning"
    description: >-
      For an hour, either no outside round reached healthchecks.io in 15
      minutes, or outside-probe-exporter could not read it. The platform
      figure holds its last state, and disappears after an hour without a read.
```

A review alert means a row in the ALERT table of `docs/sre.md`, a line
in `tests/alertmanager/routes.txt` (`null alertname=OutsideProbeBlind
severity=warning`), `docs/runbooks/alerts/OutsideProbeBlind.md` and its
row in the runbook index.

### 3. The outside probe

`.github/workflows/outside-probe.yaml`:

- `on: schedule: cron "2-57/5 * * * *"` and `workflow_dispatch`;
  `permissions: {}`; `concurrency: {group: outside-probe,
  cancel-in-progress: false}`; one job `round`, `runs-on: ubuntu-26.04`,
  `timeout-minutes: 3`, no checkout, no action.
- `env.TARGETS`, a block scalar with one URL per line: the 12 URLs of the
  platform's names, copied from `probes.yaml` (repo-policy keeps them in
  step, [8](#8-repo-policy)). `PING_URL` from the secret
  `OUTSIDE_PROBE_PING_URL`.
- The step (bash, `set -u`, no `set -x`): if `PING_URL` is empty, print
  `::warning::OUTSIDE_PROBE_PING_URL is not set, round not recorded` and
  exit 0. Otherwise probe every target in parallel with
  `curl -4 --proto '=https' -s -o /dev/null -w '%{http_code}' --connect-timeout 5 --max-time 10`
  (no `-L`, certificate verified), a target failing on any code outside
  200-299 or a curl error. Down when failures × 2 ≥ the number of targets.
  Ping `"$PING_URL"` (up) or `"$PING_URL/fail"` (down) with
  `curl -fsS -m 10 --retry 3 --retry-all-errors -o /dev/null`; on a failed
  ping print `::warning::ping failed, round not recorded`. Print one line,
  `round: up, 0 of 12 failed`. Always exit 0: a round that cannot reach the
  homelab is a measurement, not a failure, and a red scheduled run would
  e-mail its author.
- It is not in `GitHubWorkflowFailed`'s list.

### 4. The healthchecks.io check (operator, task 1)

In the project of the heartbeat: a check named `homelab-outside`, slug
`homelab-outside`, simple schedule, period 30 days, grace 30 days (if
the UI offers less, its largest values), no integration (the ntfy one unticked: Alertmanager stays the only paging
path). No ping before the workflow's first round, so the check stays
`new` until then. Project Settings, API Access: a read-only API key. The
operator puts `OUTSIDE_PROBE_PING_URL=<ping URL>` and
`HEALTHCHECKS_READONLY_KEY=<key>` in `secrets.local.env`. The agent then
sets the Actions secret from that file without printing it
(`gh secret set OUTSIDE_PROBE_PING_URL --repo ned-si/homelab`, value on
stdin), seals the key, and records the shapes of
`GET /api/v3/checks/?slug=homelab-outside` and
`GET /api/v3/checks/<unique_key>/flips/` as the test fixtures, with the
key and the `unique_key` replaced by fakes.

### 5. The exporter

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
   from the lookback's start. An outage still open ends at the read time.
5. Keep the outages that end after `now - WINDOW_DAYS`, and replace the
   published result in one step.

Series, on `/metrics`:

| Series | Value |
| --- | --- |
| `outside_probe_source_configured` | 1 with a key, else 0 |
| `outside_probe_source_up` | 1 when the latest read succeeded |
| `outside_probe_last_read_timestamp_seconds` | the time of the latest successful read |
| `outside_probe_up` | 1 for status `up` or `grace`, 0 for `down`; absent for `new` and `paused` |
| `outside_probe_last_round_timestamp_seconds` | the check's `last_ping`; absent while it is null |
| `outside_probe_outage_start_timestamp_seconds{outage}` | an outage's start; `outage` is the start in whole Unix seconds |
| `outside_probe_outage_end_timestamp_seconds{outage}` | its end, the read time while it lasts |

A failed read keeps the last good result and sets
`outside_probe_source_up` to 0. Logs are JSON lines on stdout: `info` at
start and on the first good read, `error` per failed read with the step,
the exception class and the HTTP status, never the key, the
`unique_key`, a URL or a response body.

### 6. Manifests and secrets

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

### 7. github-exporter

`platform/github-exporter/exporter.py` skips the workflow `outside-probe`
(a constant `SKIPPED_WORKFLOWS`, with a test). Its runs are measurements,
not CI, and a run every 5 minutes would make its runs request uncacheable
on every cycle, against the shared quota of 60 unauthenticated requests
an hour (#1551).

### 8. repo-policy

A rule `outside-probe` in `scripts/ci/repo_policy.py`, with cases in
`tests/test_repo_policy.py`:

- every line of `jobs.round.env.TARGETS` in `outside-probe.yaml` is a
  target of a `probe: public` Probe with module `http_2xx`, and its `app`
  (the Probe's relabel regex) is not a hidden app (`theater`, `wishlist`,
  `seerr` or a name ending in `arr`);
- the list has 12 lines or more;
- every `blackbox-public` Probe has `interval: 30s`, the 30 the rules
  divide by.

### 9. Grafana

`platform/kube-prometheus-stack/dashboards/homelab-overview.json`, row
"Service levels": three stat panels at `y: 12`, `h: 4`, `w: 8`, and every
panel with `y` of 12 or more moves down by 4.

| id | Title | Query | Display |
| --- | --- | --- | --- |
| 43 | Platform, from the internet, 30 days | `slo:availability:ratio_rate30d{app="platform"}` | the unit, decimals and thresholds of panel 12 |
| 44 | Platform error budget left | `clamp_min(slo:error_budget_remaining:ratio_rate30d{app="platform"}, -1)` | as panel 13 |
| 45 | Outside probe, last round | `time() - max(outside_probe_last_round_timestamp_seconds)` | seconds; green under 900, amber under 3600, red from 3600 |

Panels 12 and 13 list `platform` with the apps without a change. Panel
12's description says that the apps are measured in the cluster with
unmeasured time counted as down, and the platform from the internet.

### 10. Collector, snapshot version 14 and the page

The availability expression has one builder in `live.go`,
`probeRatio(sel, window string) string`, which returns the per-target
ratio of [1](#1-recording-rules) for a selector and a window;
`todayValues` wraps it in `avg(...)` (observability) or `avg by (app)
(...)`. Finished days are still read once per Zurich day.

The platform, in a new `dashboard/internal/collector/platform.go`, read
every cycle as part of the availability block:

- `slo:availability:ratio_rate30d{app="platform"}` and
  `slo:error_budget_remaining:ratio_rate30d{app="platform"}`, optional;
- `slo:platform_measured_since:timestamp_seconds`, optional;
- `time() - max(outside_probe_last_read_timestamp_seconds)`, optional:
  absent or 3600 or more makes every platform figure null and the state
  `none`;
- the state: `max(outside_probe_up)` when
  `time() - max(outside_probe_last_round_timestamp_seconds)` is under 900,
  else `none`;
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
bounds of an app; `Validate` refuses another id or name and a daily list
that is not 30 long. The fixtures, `pushfixture` and
`internal/web/testdata/snapshot.json` gain it. The rollout rule of version
3 applies.

`dashboard/internal/web`: `card()` builds the platform card like an app's
(status, since, budget, bars); the template renders it first in the
Availability cards, with one meta line under the title. Strings, the
French for the operator to correct:

| Key | English | French (proposed) |
| --- | --- | --- |
| `app.platform` | Platform | Plateforme |
| `card.platform` | Up when more than half of the sites answer from the internet. | En ligne quand plus de la moitié des sites répondent depuis Internet. |
| `availability.intro` (changed) | The rolling 30 days to now. Each app is probed every 30 seconds through its public name, and time without a measurement counts as down. The platform is probed from the internet every 5 minutes. The last bar is today so far. | Les 30 derniers jours jusqu’à maintenant. Chaque application est sondée toutes les 30 secondes par son nom public, et le temps sans mesure compte comme une panne. La plateforme est sondée depuis Internet toutes les 5 minutes. La dernière barre est la journée en cours. |

Goldens: `full`, `fr-full`, `empty`.

### 11. Deploy and smoke (task 3)

The image is built by `dashboard-publish` after task 2 merges, so the
digest of both Deployments in `apps/homelab-dashboard/` and the smoke
change go in their own pull request (repo-policy `smoke-after-image`).
The PostSync smoke gains, after the `restore_pending` check:
`grep -q '"platform": *{' /tmp/body || { echo "FAIL $base/snapshot.json:
no platform"; fail=1; }`, with the comment updated to version 14. If
Renovate's digest pull request merges first, task 3 is the smoke change
alone.

### 12. Documentation

| File | Change |
| --- | --- |
| `docs/sre.md` | Service level: the `platform` row (tier 0), the availability definition (scrape failures and gaps over 2 minutes count as failed probes from the deploy date; earlier gaps do not, by decision), the platform definition, the "Not seen" bullet replaced by the platform figure; planned work that stops Prometheus spends budget. Error-budget policy: the read command's expected lines include `observability` and `platform`; the platform's exhausted state. ALERT table: `OutsideProbeBlind`. Why it is like this: unmeasured time counts as down; the outside probe from GitHub with silence holding the state; half of the names. |
| `docs/observability.md` | SLOs: the new rules and why, the full SLO app list (the current paragraph lacks techradar, charts and wishlist), what `slo:sli_coverage` still means, the platform rules. A new section "Outside probe" after "Heartbeat": the workflow, the check's settings, the exporter and its series, how to read the figure, how to turn it on, what silence does. |
| `docs/homelab-dashboard.md` | Cards: the Platform card and the intro; snapshot version 14. |
| `docs/secrets.md` | The Secret `monitoring/outside-probe` and the Actions secret `OUTSIDE_PROBE_PING_URL`, their rotation. |
| `docs/decisions.md` | "One paging path": the outside check has no integration; healthchecks.io notifies only for the heartbeat. |
| `docs/runbooks/alerts/OutsideProbeBlind.md`, `README.md` | The runbook (what it means, the three causes and how to tell them apart from the exporter's series and the workflow's runs, the fix of each, how it resolves) and its index row. |
| `.kiro/specs/observability-alerting/` | Requirement 1: the counting of unmeasured time and the platform figure as acceptance criteria with their checks; design: the outside probe in the components table; tasks: a history line linking this spec. |
| `.kiro/specs/homelab-dashboard/design.md` | One line: version 14 is version 13 plus `availability.platform`, linking this spec. |

## Validation of external input

| Input | Rule | On failure |
| --- | --- | --- |
| healthchecks.io check list | HTTP 200, a JSON object whose `checks` is a list with exactly one element; `unique_key` a lower-case hex string of 1 to 64 characters (it goes into a URL path); `status` one of `new`, `up`, `grace`, `down`, `paused`; `last_ping` null or an ISO 8601 time with offset, not after now + 5 minutes; `n_pings` an integer of 0 or more (`bool` refused) | the read fails: `outside_probe_source_up` 0, the last good result kept, an `error` log line; retried at the next interval |
| healthchecks.io flips | HTTP 200, a JSON list of at most 30,000 objects (more than one flip per round over 92 days cannot happen); `timestamp` an ISO 8601 time with offset, not after now + 5 minutes; `up` the integer 0 or 1 | the same |
| `HC_API_KEY` | required; empty or `PENDING` means not configured | the source is skipped, `outside_probe_source_configured` 0 |
| The workflow's `PING_URL` | required | the round is not recorded, a warning in the run |
| Outage series read by the collector | a start and an end, end not before start, both within `[now - 40 days, now + 10 minutes]` | the pair is dropped, a warning log, `collect_errors_total{source="prometheus"}` |
| `TARGETS` of the workflow | repo-policy `outside-probe` ([8](#8-repo-policy)) | CI fails |

## Error handling

| Operation | Failure | Recoverable | Result | Logged and seen as |
| --- | --- | --- | --- | --- |
| A round's probe of one name | DNS, connect, TLS, timeout, a code outside 2xx | it is the measurement | that name counts as failed | nothing per name; the run prints the count |
| A round's ping | network, a 4xx or 5xx after 3 retries | yes, next round | no round recorded; the check holds its state | `::warning::` in the run; the round's age in Grafana panel 45, `OutsideProbeBlind` after an hour |
| The workflow | GitHub delays or drops the schedule | yes | fewer rounds; the check holds its state | panel 45, `OutsideProbeBlind` |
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
| The outside probe names only public Probe targets and no hidden app | repo-policy `outside-probe` | the workflow's logs are public, and a drifted list would measure the wrong names |
| Only Alertmanager pages | the check has no integration (operator, task 1); `docs/decisions.md` | the read-only key cannot see integrations, so CI cannot check it; the runbook says how to look |
| The platform figure comes from facts at most an hour old | the `and on ()` guard of the rule; the collector's freshness query | so a stopped exporter shows "No data" instead of an old number |
| The dashboard's daily bars match the rules | one expression builder, pinned by a collector test against the rule's text | the two are read side by side |
| The snapshot carries numbers and the fixed Platform id and name only | the schema and `Validate` | the page is public |

## Edge cases

- **A gap across Zurich midnight** counts on the day it ends, in the
  daily bars. The 30-day figure is unaffected. 2026-12-06 would have been
  one such day (22:28 to 23:31 Zurich).
- **A gap that started before a window** counts whole while its end is
  inside the window: at most one gap at the 30-day boundary, for at most
  the length of that gap.
- **A clock jump** (the boards have no RTC battery): backwards makes a
  negative difference, which the `> 90` filter drops; forwards by more than
  2 minutes counts as a gap.
- **Prometheus restarts in under 2 minutes**: nothing counts; its missing
  samples stay unmeasured.
- **The fast burn after a gap**: a gap over about 5 minutes fills the 5m
  and 1h windows, so `SLOErrorBudgetBurnFast` (INFO) fires for every app
  for a few minutes after Prometheus is back, and inhibits their pod and
  workload alerts meanwhile. The 5m window empties 5 minutes after the
  gap, so `SLOErrorBudgetBurnFastPersistent` cannot page for it.
- **A WAN-only outage** (fibre, ISP, a lost router forward): in the
  platform figure. The per-app figures see it only if the NAT loopback
  path fails too.
- **The first round after the merge**: the platform card reads "since
  <date>" for 30 days, its bars before that day are null.
- **Flapping at the threshold** makes an outage per down round; at most
  one series pair per round over 32 days.
- **A WAN outage longer than an hour**: the exporter cannot read the check
  from inside, the platform figure goes absent, and comes back complete
  with the outage once the WAN is back.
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
    gap; `1x119 _x2 1x119` (90 s) at 1; `up` `1x119 0x120` with
    `probe_success` `1x119` (scrape failures) at about 0.5; `_x120 1x119`
    (a late target) at 1;
  - `SLOErrorBudgetBurnFast` firing for `media` a few minutes after the
    gap ends, `SLOErrorBudgetBurnFastPersistent` silent;
  - platform: round series from 600, an outage 1200-1800, reads current:
    at 3000 s availability 0.75 and budget -49; an open outage counted to
    now; an outage that started 31 days ago counted from the window start
    (exporter series at a 1h interval); the read series frozen, no platform
    series an hour later; `slo:platform_measured_since:timestamp_seconds`
    still 600 when the round series has moved on;
  - `OutsideProbeBlind`: fires after 1h with the exporter absent, with
    `outside_probe_source_up` 0, with rounds 20 minutes old; silent with
    rounds 10 minutes old.
- **pytest**: `tests/test_outside_probe_exporter.py` (flips to outages,
  each validation rule, a failed read keeping the last good result,
  `PENDING`, the metrics text, no secret in logs); `test_repo_policy.py`
  (the `outside-probe` rule); `test_github_exporter.py` (the skipped
  workflow).
- **Go**: the expression builder pinned against the rule's text;
  `platformDaily` as a table (before the first round, the first day, an
  outage across midnight, 23- and 25-hour days, stale facts); the
  availability block with a fake querier; `Validate`; the goldens;
  `TestCatalogue`.

Integration, before merge: `task render` and the `render` job
(kubeconform, Kyverno, repo-policy), `tests/test_dashboards.py` for the
Grafana JSON, the `dashboard` job, the `alertmanager` job with the new
route line. The exporter is not booted on kind (it needs a Secret and the
internet).

Live, after task 2 (read-only): the rules return their series and every
per-app 30-day figure equals its value before the merge within 0.0001;
the workflow's first runs are green and print the expected line; the
exporter reports `outside_probe_source_up 1` and a round timestamp; the
check flips `new` to `up` in its UI; panels 43 to 45 show values. No
outage is staged to test it: the promtool cases are the proof, and the
next real outage is the live one.

## Rollout and rollback

1. Task 1, the operator: the check and the key (above). Nothing changes.
2. Task 2 merges: Argo CD syncs the rules and the exporter; the
   workflow's schedule starts; `dashboard-publish` builds the image. The
   figures do not move. Rollback: revert the pull request; the rules go
   back to `avg_over_time`, the exporter and the workflow go, and the
   check keeps its flips harmlessly.
3. Task 3 merges: both dashboard Deployments move to the version 14 image;
   during the rollout the web role refuses the other version's pushes for a
   minute or two. Rollback: revert it; version 13 ignores the platform
   series.

## Seen on the way

- `docs/sre.md`, Paging, still says that GitHub Actions post to ntfy
  directly for a person's action, which `docs/decisions.md` ("One paging
  path", 2026-12-03) and observability-alerting 3.2 contradict. Not this
  change: an issue of its own.
- During the 2026-12-06 recovery, `CanaryTokenTouched [pod-token]` paged
  at 22:32:22Z while pods were recreated, and
  `PrometheusOutOfOrderTimestamps` was pending from 22:44 to 22:48Z after
  the restart. Follow-ups of the incident, not of this spec.
