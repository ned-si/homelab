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
  `clickhouse-client` in `chi-signoz-clickhouse-cluster-0-0-0` and creates
  the benchmark Job.
- The go-live time of the experiment, RFC 3339: for A the later of the Argo
  CD syncs of spec tasks 5 and 6; for B the sync of task 15.
- At least 72 hours of complete data since the go-live, and at most 13 days
  after it (SigNoz keeps traces 15 days).
- A results directory git cannot commit: outside every git work tree, or
  git-ignored. Called `<results>` below. Results never go into git.
- For `--disk`: the SigNoz baseline as JSON in `<results>/baseline.json`,
  taken before the go-live (bytes and rows of all active parts of each
  database, `system.parts`):

  ```json
  {"signoz_traces": {"bytes": 1843, "rows": 0}, "signoz_metrics": {"bytes": 177152, "rows": 1204}}
  ```

  Optional keys of the same shape (`signoz_meter`, `signoz_metadata`,
  `signoz_metrics.metadata`) give the growth of the shared databases.

Every command below ends `--out <results>` and, in experiment B, also takes
`--go-live-b <t>`. `--min-hours <n>` accepts a `--window` shorter than 72 h, only
when the operator asks for an earlier measurement; the report then names the
window. Exit 2 is a bad input or a guard (the message says which
and, for a guard, when to come back); exit 1 is a failed cluster step, named
on stderr. A rerun is safe.

## Procedure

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
switch it back on. Removing `o11y-compare` altogether, including the
benchmark Secret and the deletion of both `o11y-bench` service accounts:
[observability.md](../observability.md#stack-comparison).
