# Measure the observability stack comparison

Measure one experiment of the comparison (#801, spec
[observability-stack-choice](../../.kiro/specs/observability-stack-choice/design.md)):
disk per item, query time and the works checklist, for SigNoz and the
Grafana stack (`o11y-compare`, [observability.md](../observability.md#stack-comparison)).
Every number comes from `scripts/o11y-compare-measure.py`; the query times
come from the benchmark Job `o11y-compare/o11y-bench`.

## Preconditions

- macOS, `KUBECONFIG` set to the admin kubeconfig: the script reads
  Prometheus, Loki and Tempo through the API server's service proxy, runs
  `clickhouse-client` in `chi-signoz-clickhouse-cluster-0-0-0` (experiment
  A only) and creates the benchmark Job.
- The go-live time of the experiment, RFC 3339: for A the later of the Argo
  CD syncs of spec tasks 5 and 6; for B the sync of task 15.
- At least 72 hours of complete data since the go-live, and at most 13 days
  after it (SigNoz keeps traces 15 days).
- A results directory git cannot commit: outside every git work tree, or
  git-ignored. Called `<results>` below. Results never go into git.
- For `--disk` in experiment A: the SigNoz baseline as JSON in `<results>/baseline.json`,
  taken before the go-live (bytes and rows of all active parts of each
  database, `system.parts`):

  ```json
  {"signoz_traces": {"bytes": 1843, "rows": 0}, "signoz_metrics": {"bytes": 177152, "rows": 1204}}
  ```

  Optional keys of the same shape (`signoz_meter`, `signoz_metadata`,
  `signoz_metrics.metadata`) give the growth of the shared databases.

Every command below ends `--out <results>`; experiment B has its own
[procedure](#experiment-b). `--min-hours <n>` accepts a `--window` shorter than 72 h, only
when the operator asks for an earlier measurement; the report then names the
window. Exit 2 is a bad input or a guard (the message says which
and, for a guard, when to come back); exit 1 is a failed cluster step, named
on stderr. A rerun is safe.

## Procedure (experiment A)

1. Check the soak:

   ```sh
   scripts/o11y-compare-measure.py --check --go-live-a <t> --out <results>
   ```

   Expected: `wrote <results>/check.json`. In it, `periods` lists the
   periods with no failed send; `complete: true` when every log and trace
   count in the store is within 1% of what `otel-fanout` sent. `restarts`
   lists restarts and recreations of the pipeline pods with their reason;
   they do not end a period. In A, `suggested_window` is the first 72 hours
   of the first complete period. If it is `null`, `complete_at` is the hour
   the soak completes: stop and come back then.

2. Check the settings that must not have changed. In SigNoz's retention
   settings: logs 15 days, traces 15 days, metrics 30 days. In
   SigNoz and in Grafana (Alerting > Alert rules, Contact points): no alert
   rule or contact point for the experiment. A difference stops the
   measurement.

3. Disk, Monday to Friday 08:00-19:00Z, with the ClickHouse volume under
   80% used:

   ```sh
   scripts/o11y-compare-measure.py --disk --window <W0>/<W1> --go-live-a <t> \
     --baseline <results>/baseline.json --out <results>
   ```

   Expected: `wrote <results>/disk.json`. It copies the
   experiment's rows of the window into plain MergeTree tables of database
   `o11y_bench`, merges them and reads their size, then drops `o11y_bench`
   (also on an error). Lines: `signoz_traces`, `signoz_logs`,
   `signoz_metrics`, `signoz_span_metrics` (derived, no counterpart),
   `signoz_traces_full` and `signoz_metrics_full` (`invalid` with the extra
   names when another service writes there), `shared`, `loki`, `tempo`,
   `prometheus`. Outside the hours: `error: --disk runs Monday to Friday
   08:00-19:00Z only; it may start at <time>`.

4. Query time:

   ```sh
   scripts/o11y-compare-measure.py --bench --window <W0>/<W1> --go-live-a <t> --out <results>
   ```

   Expected: `wrote <results>/bench.json` after about 20 minutes (at most
   60). It creates Job `o11y-bench-<utc>` from the suspended CronJob with
   `BENCH_WINDOW` set: for each query of
   `platform/o11y-compare/bench/queries.json`, one warm-up run per stack,
   then 20 rounds in alternating order, 2 s apart, on the same absolute
   range. `bench.json` has a summary per query and stack (`first_ms`,
   `p50_ms`, `p95_ms`, `max_ms`, `errors`, `rows`, `failed` above 2 failed
   runs of 21), the nodes of the stores and their CPU use over the run, and
   `cache: off` with `use_query_condition_cache` read live (must be `0` or
   `false`).

5. Works checklist:

   ```sh
   scripts/o11y-compare-measure.py --works --window <W0>/<W1> --go-live-a <t> --out <results>
   ```

   Expected: `wrote <results>/works.json`, items 1, 4, 5 and 6 answered,
   items 2, 3 and 7 marked `"by": "operator"`.

6. The operator checks every dashboard of the table below and answers
   "Anything wrong or missing on these dashboards?". A dashboard fix is a
   pull request; then run steps 4 and 5 again.

7. Write the report in `<results>` from the four JSON files and the
   operator's answer; the figures go into the spec's Results section by a
   pull request.

## Operator check (experiment A)

| Name | Stack | URL | Shows | Login |
| --- | --- | --- | --- | --- |
| O11y compare / homelab-dashboard | Grafana | `https://grafana.lilalala.com/d/o11y-compare-a` | the 11 panels, last 24 h: about 0.25 requests/s, all 200 but the generator's 404s; spans from both services | Keycloak (group `admins`, TOTP) |
| Traces Drilldown, `homelab-dashboard-collector` | Grafana | `https://grafana.lilalala.com/a/grafana-exploretraces-app` | a `collect.cycle` trace with its `push.receive` child, and its logs | Keycloak |
| Logs Drilldown, `service_name=homelab-dashboard-web` | Grafana | `https://grafana.lilalala.com/a/grafana-lokiexplore-app` | the request records, with `trace_id` links | Keycloak |
| O11y compare / homelab-dashboard | SigNoz | `https://signoz.lilalala.com/dashboard/<id>` | the same 11 panels, the same values | Keycloak (`admins`, TOTP), then SigNoz's admin login |
| Traces explorer, `homelab-dashboard-collector` | SigNoz | `https://signoz.lilalala.com/traces-explorer` | the same trace and its Logs tab | the same |
| Logs explorer, scope `homelab-dashboard` | SigNoz | `https://signoz.lilalala.com/logs/logs-explorer` | the request records, with trace links | the same |

## Experiment B

The Grafana stack (logs, metrics, traces) against Honeycomb (traces only,
free plan, EU), with the fault
`DASHBOARD_FAULT=fr-light@2026-12-24T10:00:00Z/2026-12-24T16:00:00Z` on
Deployment `homelab-dashboard/homelab-dashboard-web`. No B command reads
ClickHouse or a SigNoz pod. Design:
[Measurement, experiment B](../../.kiro/specs/observability-stack-choice/design.md#measurement-experiment-b).

Preconditions, in addition to the ones above (the SigNoz baseline is not
needed):

- `--go-live-b`: the Argo CD sync of spec task 15. `W0` is that time
  rounded up to the hour, `W1` = `W0` + 72 h. `[W0, W1)` must contain the
  fault window, which the script reads from the live `DASHBOARD_FAULT`.
  `W1` more than 59 days after `--go-live-a` marks the Loki, Tempo and
  Prometheus disk lines `invalid`: the stores keep 60 days.
- The hunt range `<H0>/<H1>`: `H0` is the first whole hour with Honeycomb
  spans, `H1` the fault end + 1 h. With Honeycomb's export live by 09:45Z
  it is `2026-12-24T10:00:00Z/2026-12-24T17:00:00Z`. If Honeycomb left B,
  `H0` is the fault day's 00:00Z.
- For the board: `platform/secrets/o11y-honeycomb-config.sops.yaml`
  sealed, and dataset `homelab-dashboard-web` in Honeycomb (it appears
  with the first spans).

### Procedure (experiment B)

1. Check the soak, once Honeycomb has spans and again after `H1`:

   ```sh
   scripts/o11y-compare-measure.py --check --go-live-a <t> --go-live-b <t> --out <results>
   ```

   Expected: `wrote <results>/check.json`. `periods` are the Grafana
   stack's, from `W0`. `honeycomb_periods` are Honeycomb's, from its first
   sent hour: its spans sent against Tempo's count over the same hours.
   Honeycomb never ends a Grafana period; `[]` means it has sent nothing.

2. Check the settings. In Grafana (Alerting > Alert rules, Contact points,
   Notification policies): nothing for the experiment. In Honeycomb,
   environment `homelab-o11y`: no trigger, and the columns of datasets
   `homelab-dashboard-web` and `homelab-dashboard-collector` are only the
   keys of `dashboard/internal/telemetry/allowed-keys.json`, the calculated
   fields `sli_available` and `sli_fast`, and the columns Honeycomb adds to
   every span (design, open facts of experiment B, fact 7). Any other
   column: stop, switch the Honeycomb export off (see
   [Switching the experiment off](#switching-the-experiment-off)) and tell
   the operator.

3. Create the Honeycomb board, once:

   ```sh
   scripts/o11y-honeycomb-board.py --dry-run
   scripts/o11y-honeycomb-board.py
   ```

   Expected: JSON with `"dry_run": true` and `would ...` actions, then
   `created ...` or `replaced ...` actions, the board's `url` and one `url`
   per saved query. Keep the URLs for the operator check. Exit 1 names the
   failed step (`key`, `auth`, `calculated field`, `query`, `annotation`,
   `board`).

4. After `H1`, the hunt:

   ```sh
   scripts/o11y-compare-measure.py --hunt --range <H0>/<H1> --go-live-b <t> --out <results>
   ```

   Expected: `wrote <results>/hunt.json`. Under `contenders.grafana`:
   `H1` (Tempo search of the bad spans), `H2` (`compare()`, its top 5
   attributes in `named`), `H3` (Loki's bad request records), then the
   group-by walk if `compare()` does not name both `app.lang=fr` and
   `app.theme=light`; `found`, `found_by`, `queries_until_found`,
   `ms_until_found`, `ms_total`. The times include kubectl and the API
   server's proxy. Exit 2 when the range starts before `--go-live-b` or
   does not contain the live fault window. A failed query is a row with
   `error`, the others still run, and the script exits 1 after writing
   the file (in steps 5 and 6 too); a rerun is safe.

5. The SLIs:

   ```sh
   scripts/o11y-compare-measure.py --slo --range <H0>/<H1> --go-live-b <t> --out <results>
   ```

   Expected: `wrote <results>/slo.json`: availability and latency from
   the `o11y-compare` Prometheus (`grafana_metrics`) and from Tempo's spans
   (`grafana_spans`), and `agreement` per pair, `true` within 0.1 point.

6. The alert queries:

   ```sh
   scripts/o11y-compare-measure.py --alerts --range <H0>/<H1> --go-live-b <t> --out <results>
   ```

   Expected: `wrote <results>/alerts.json`: for `A1`-`A8`, `first_true`,
   `last_true`, `minutes_true_inside` and `minutes_true_outside` the fault
   window. Exit 2 with `no DASHBOARD_FAULT` when the web role has no fault
   set. With the fault's intensity, only `A4` and `A8` (latency, slow
   pair) are expected to be true, from about 12:30-13:00Z to about
   16:15Z; the other six are expected to stay `first_true: null` (design,
   Alerts as span queries, expected outcomes).

7. Pause: the operator checks every row of
   [Operator check (experiment B)](#operator-check-experiment-b) and
   answers "Anything wrong or missing on these dashboards?". A dashboard
   fix is a pull request.

8. Honeycomb's rows. With the Honeycomb MCP key
   (`platform/secrets/o11y-honeycomb-mcp.sops.yaml`), the session reads
   them through Honeycomb MCP; otherwise they come from the operator's
   answer to step 7. Write them as JSON files in `<results>`, then run
   steps 4 to 6 again with the flag added (they only read):

   | Flag | Content |
   | --- | --- |
   | `--honeycomb-hunt <file>` | `{"source": "mcp" or "operator", "queries": [{"step", "query", "ms", "named"}], "found": true or false}` |
   | `--honeycomb-sli <file>` | `{"source": "mcp" or "operator", "availability": <0-1>, "latency": <0-1>}` |
   | `--honeycomb-alerts <file>` | `{"source": "mcp" or "operator", "rows": [{"id", "window", "value", "below"}]}` |

   Exit 2 names the flag when the file lacks `source` or its list.

9. From `W1` + 1 h, Monday to Friday 08:00-19:00Z, disk, query time and
   the works checklist:

   ```sh
   scripts/o11y-compare-measure.py --disk --window <W0>/<W1> --go-live-a <t> --go-live-b <t> --out <results>
   scripts/o11y-compare-measure.py --bench --window <W0>/<W1> --go-live-a <t> --go-live-b <t> --out <results>
   scripts/o11y-compare-measure.py --works --window <W0>/<W1> --go-live-a <t> --go-live-b <t> --out <results>
   ```

   Expected: `disk.json` with lines `loki`, `tempo`, `prometheus` and
   `honeycomb` (spans sent; its storage is not visible). `bench.json` after
   at most 60 minutes: the Job runs `queries-b.json`
   (`BENCH_QUERIES=/app/queries-b.json`), Grafana only, and `cache` comes
   from the Job's last line. `works.json`: `1_every_signal_arrives` for the
   three Grafana signals and Honeycomb's traces, `slo_dashboards` and
   `7_operator_check` by the operator, `hunt_found` from `hunt.json`,
   `alert_queries_answered` from `alerts.json`. Honeycomb's query times are
   not in `bench.json`: with the MCP key they go on separate rows, measured
   from the Mac through Honeycomb MCP and not comparable to the in-cluster
   figures; without it they are "not measurable on the free plan".

10. Events per month, read-only, any time:

    ```sh
    scripts/o11y-compare-measure.py --events --until <t> --out <results>
    ```

    Expected: `wrote <results>/events.json`: logs from Vector's
    `signoz_pods` and `signoz_talos` sinks over the 7 days ending at
    `--until` and its last day, each x 30, Tetragon apart; spans of
    `otlp_http/tempo` over the last complete day x 30; metric data points
    as an upper and a lower bound against 100,000,000; `totals` with and
    without Tetragon against 20,000,000. `--until` defaults to the start of
    the UTC day. While SigNoz does not answer, Vector's pod sink stalls and
    later days undercount: pass the start of the last day SigNoz answered.
    A counter with no samples over its days is listed in `missing` with
    its range, a warning goes to stderr, and every total says
    `"partial": true`: rerun with another `--until` before the figure goes
    into the report.

11. Write `report-b.md` in `<results>` from the JSON files and the
    operator's answer; the figures go into the spec's Results section by
    a pull request.

## Operator check (experiment B)

The session fills in the Honeycomb URLs from step 3. Every SLO row shows,
in the fault window, about one bad request a minute (the matching
synthetic requests: all slow, three in ten 500) and none outside it, apart
from real slow visitor requests.

| Name | Contender | URL | Shows | Login |
| --- | --- | --- | --- | --- |
| O11y compare / SLO | Grafana | `https://grafana.lilalala.com/d/o11y-compare-slo` | the two SLIs, budget left, burn 1 h and 6 h, bad requests per minute; the dip and the burn in the fault window | Keycloak (group `admins`, TOTP) |
| Traces Drilldown, Comparison tab, bad `http.request` spans in the hunt range | Grafana | `https://grafana.lilalala.com/a/grafana-exploretraces-app` | `app.lang=fr` and `app.theme=light` ranked at the top | Keycloak |
| Logs Drilldown, `service_name=homelab-dashboard-web`, `status >= 500` or `duration_ms > 100` | Grafana | `https://grafana.lilalala.com/a/grafana-lokiexplore-app` | the bad request records of the fault window, with `trace_id` links | Keycloak |
| O11y compare / SLO | Honeycomb | `https://ui.eu1.honeycomb.io/<team>/environments/homelab-o11y/board/<id>` | the board of the saved queries below | his Honeycomb account |
| Availability SLI | Honeycomb | the saved query's URL | `sli_available` over the range, the dip in the fault window | the same |
| Latency SLI (within 100 ms) | Honeycomb | the saved query's URL | `sli_fast` over the range, the dip in the fault window | the same |
| Error budget left at 99.5% | Honeycomb | the saved query's URL | the budget, lower after the fault window | the same |
| Burn rate 1 h | Honeycomb | the saved query's URL | a peak in the fault window; fixed 1 h buckets, where Grafana's burn rate is a rolling window | the same |
| Burn rate 6 h | Honeycomb | the saved query's URL | a lower, longer peak; fixed 6 h buckets, so the 10:00-16:00Z fault can split across two buckets and peak lower than Grafana's rolling 6 h: not a disagreement | the same |
| Bad requests per minute | Honeycomb | the saved query's URL | about one a minute in the window, near zero outside | the same |
| BubbleUp on the latency heatmap | Honeycomb | from the latency SLI query, the steps below | `app.lang=fr` and `app.theme=light` at the top | the same |
| A5 availability fast, 1 h window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 1 h ending at the fault end, and whether it is below 0.928; set against Grafana's A5 in `alerts.json` | the same |
| A5 availability fast, 5 m window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 5 m ending at the fault end, below 0.928 or not; against Grafana's A5 | the same |
| A6 availability slow, 6 h window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 6 h ending at the fault end, below 0.97 or not; against Grafana's A6 | the same |
| A6 availability slow, 30 m window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 30 m ending at the fault end, below 0.97 or not; against Grafana's A6 | the same |
| A7 latency fast, 1 h window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 1 h ending at the fault end, below 0.928 or not; against Grafana's A7 | the same |
| A7 latency fast, 5 m window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 5 m ending at the fault end, below 0.928 or not; against Grafana's A7 | the same |
| A8 latency slow, 6 h window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 6 h ending at the fault end, below 0.97 or not; against Grafana's A8 | the same |
| A8 latency slow, 30 m window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 30 m ending at the fault end, below 0.97 or not; against Grafana's A8 | the same |

BubbleUp, in three steps:

1. Open the saved query "Latency SLI (within 100 ms)", set the time range
   to the hunt range (2026-12-24 10:00 to 17:00 UTC), add
   `HEATMAP(duration_ms)` under Visualize and run the query.
2. On the heatmap, drag a box around the slow band above 100 ms inside the
   fault window (10:00 to 16:00 UTC).
3. Open the BubbleUp tab under the chart and read the attributes whose
   selection differs most from the baseline: note the top five with their
   values.

## The benchmark logins

The Job reads Grafana and SigNoz with read-only logins from Secret
`o11y-compare/o11y-bench` (`platform/secrets/o11y-bench.sops.yaml`):

| Key | What |
| --- | --- |
| `grafana-token` | a token of the Grafana service account `o11y-bench`, role Viewer |
| `signoz-api-key` | the key `o11y-bench` of the SigNoz service account `o11y-bench`, role `signoz-viewer`, no expiry |

A 401 or 403 stops the Job with exit 2 and the key name in its last log
line. To rotate: create a new token (Grafana: Administration > Users and
access > Service accounts > `o11y-bench`; SigNoz: Settings > Service
accounts > `o11y-bench`), put it in `secrets.local.env`
(`O11Y_BENCH_GRAFANA_TOKEN`, `O11Y_BENCH_SIGNOZ_API_KEY`), then:

```sh
rm platform/secrets/o11y-bench.sops.yaml && scripts/seal-secrets-from-env.sh
```

Expected: `platform/secrets/o11y-bench.sops.yaml sealed`. Update its date in
`ci/secret-rotation.tsv`, open a pull request, and revoke the old token.
Give a new Grafana token an expiry past experiment B's last possible day
(A's go-live + 29 days): it also works at `https://grafana.lilalala.com/api`
from outside.

## Switching the experiment off

To stop sending telemetry without removing anything: one pull request sets
`OTEL_SDK_DISABLED: "true"` in the `env` of both Deployments,
`apps/homelab-dashboard/web.yaml` and `apps/homelab-dashboard/collector.yaml`.
After the sync both roles run with no-op providers and no exporter: the
stdout log lines stay as they are, and `otelcol_exporter_sent_spans`
of `otel-fanout` stops growing. Revert the pull request to
switch it back on.

In experiment B this also stops the Honeycomb export. To stop only
Honeycomb (a column check of step 2 failed): one pull request removes the
`traces/honeycomb` pipeline and the `otlp_http/honeycomb` exporter from
`platform/o11y-compare/values-otel-fanout.yaml` and
`values-otel-fanout-honeycomb.yaml` from the Application's value files in
`clusters/homelab/platform/o11y-compare.yaml`; Tempo keeps its spans.
Removing Honeycomb altogether also removes
`platform/secrets/o11y-honeycomb.sops.yaml` with its `.example`, its
`./o11y-honeycomb.sops.yaml` line in `platform/secrets/secret-generator.yaml`
and its line in `scripts/seal-secrets-from-env.sh`;
`o11y-honeycomb-config.sops.yaml` and `o11y-honeycomb-mcp.sops.yaml`
(neither has a template or a seal-script line); and their rows in
`ci/secret-rotation.tsv`. Then the operator revokes the keys in Honeycomb
(the environment `homelab-o11y`'s API keys and the team's Management API
key).

Removing `o11y-compare` altogether, including the
benchmark Secret and the deletion of both `o11y-bench` service accounts:
[observability.md](../observability.md#stack-comparison).
