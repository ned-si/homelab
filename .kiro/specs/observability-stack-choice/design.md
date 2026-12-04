# Design: observability-stack-choice

## Overview

`homelab-dashboard` gets the OpenTelemetry Go SDK: wide spans for every
collector cycle and every web request, its `log/slog` records as OTLP logs
with trace IDs, and its existing Prometheus metrics bridged to OTLP. It
sends all three once, over OTLP/HTTP, to `otel-fanout`, a new
OpenTelemetry Collector in a new namespace `o11y-compare`. The collector
batches once and exports the same batches to SigNoz's existing collector
and to a Grafana stack built for the experiment: Loki, Tempo and a
separate Prometheus `o11y-compare`, all three single-replica in
`o11y-compare`, read by the Grafana that runs today. A load generator adds
a small, steady mix of synthetic requests. The same dashboard exists in
both UIs, generated from one query file, and an in-cluster benchmark Job
times the same queries through both query APIs. A script on the
operator's Mac reads the disk figures, the counts and the benchmark, and
writes the raw results to the results directory.

Experiment B reuses all of it: the fan-out collector stops sending logs
and metrics to SigNoz, starts sending traces to Honeycomb (EU, free plan)
through an attribute allow-list, and the web role gets a fault switch
that only synthetic requests can trip, in a fixed window.

```mermaid
flowchart LR
  LG[o11y-loadgen] -- synthetic requests --> WEB
  GW[shared Gateway: visitors, probes] --> WEB[homelab-dashboard-web]
  COL[homelab-dashboard-collector] -- push + traceparent --> WEB
  COL -- OTLP/HTTP --> FO[otel-fanout]
  WEB -- OTLP/HTTP --> FO
  FO -- traces, logs, metrics --> SZC[signoz-otel-collector] --> CH[(ClickHouse)]
  FO -- logs --> LOKI[(Loki)]
  FO -- traces --> TEMPO[(Tempo)]
  FO -- metrics --> PO[(Prometheus o11y-compare)]
  TEMPO -- span metrics --> PO
  FO -. B only: traces, allow-list .-> HC[Honeycomb EU]
  GRAF[Grafana] --> LOKI & TEMPO & PO
  SZ[SigNoz query service] --> CH
  BENCH[o11y-bench Job] --> GRAF & SZ
  VEC[Vector, unchanged] -- stdout logs --> SZC
  PROM[main Prometheus, unchanged] -- scrape /metrics --> WEB & COL
```

Technology, locked: OpenTelemetry Go SDK (`go.opentelemetry.io/otel`,
`sdk`, `sdk/log`, `sdk/metric`, the `otlptracehttp`, `otlploghttp` and
`otlpmetrichttp` exporters, `contrib/bridges/otelslog`,
`contrib/bridges/prometheus`), no `otelhttp`; OpenTelemetry Collector
contrib (`otel/opentelemetry-collector-contrib`) from the
`open-telemetry/opentelemetry-collector` chart; Loki and Tempo from the
`grafana-community` charts (`loki` in SingleBinary mode, `tempo` single
binary), filesystem storage; a Prometheus custom resource managed by the
kube-prometheus-stack operator, at the main Prometheus's image; the
Grafana and SigNoz that run today; Python 3 standard library for the
load generator, the benchmark and the scripts, on the
`python:<version>-alpine` image the repo's exporters already use; JSON for
every data file the Python reads (no YAML parser in the standard library).
Every image is pinned by digest and has an arm64 variant. OTLP/HTTP with
protobuf everywhere: Loki and Prometheus accept no OTLP over gRPC, and one
transport for all contenders keeps the comparison fair.

## The experiment service

`homelab-dashboard` (both roles), for these reasons:

- It is first-party Go (`dashboard/`), so the spans can be as wide as the
  experiment needs, the attribute allow-list is ours, and the fault switch
  for experiment B is a few lines in our code, not a fork.
- Its volume is small: about 8,600 collector block runs and 2,900 web
  requests a day (Prometheus, 2026-12-03), 150 `homelab_dashboard_*`
  series. With the load generator, about 70,000 spans, 20,000 log records
  and 300 series a day ([Sizing](#sizing)).
- It has two roles and a signed push between them, so one collector cycle
  is a real two-service trace.
- It is tier 2 (`homelab.nedsi.io`, [docs/sre.md](../../../docs/sre.md)),
  public, with no household data and no state.
- Its traffic is steady (a cycle every 60 s, probes every 30 s), so three
  days of data look like any other three days.

Rejected: Immich (tier 1, the photo library, a large OTel metric volume:
the "12 trillion data points" the operator ruled out for a first test),
Keycloak (tier 1, the login of every app), Mealie (third-party Python,
traces would need an auto-instrumentation operator or a changed image),
Argo CD (an operator tool with a large log volume and no SLO).

## Spans and attributes

A new package `dashboard/internal/telemetry` owns the SDK set-up, the
attribute allow-list and (in B) the fault switch. The collector and web
roles call it; nothing else imports the SDK.

| Span | Role | Kind | Attributes (allow-list) |
| --- | --- | --- | --- |
| `collect.cycle` (root) | collector | internal | `app.cycle`, `app.blocks_run`, `app.blocks_failed`, `app.blocks_skipped`, `app.snapshot_bytes`, `app.snapshot_valid`, `app.push_targets`, `app.push_ok`, `app.github_calls`, `app.github_ratelimit_remaining`, `app.duration_ms` |
| `collect.block` | collector | internal | `app.block`, `app.figures`, `app.figures_failed`, `app.source`, `app.cached`, `app.error` |
| `prometheus.query` | collector | client | `app.figure`, `db.system.name` (`prometheus`), `db.query.text` (the PromQL), `app.query_kind` (`instant`, `range`), `app.result_series`, `app.error` |
| `github.request` | collector | client | `http.request.method`, `url.template`, `http.response.status_code`, `app.etag_hit`, `app.ratelimit_remaining` |
| `push.send` | collector | client | `server.address` (the web pod IP), `app.snapshot_bytes`, `http.response.status_code`, `app.result` |
| `push.receive` | web | server | `app.verify_result`, `app.snapshot_age_s`, `app.blocks_stale`, `app.key_index` |
| `http.request` (root) | web | server | `http.request.method`, `http.route` (`/`, `/fr/`, `/snapshot.json`, `/theme.css`, `/set-theme`, `/assets`, `other`), `http.response.status_code`, `app.lang` (`en`, `fr`), `app.theme` (`light`, `dark`, `default`), `app.synthetic`, `app.response_bytes`, `app.template` (`page`, `notfound`, `none`), `app.render_ms`, `app.snapshot_age_s`, `app.blocks_stale`, `app.duration_ms`, `app.fault` (B) |

Resource attributes, from the SDK and the Downward API
(`OTEL_RESOURCE_ATTRIBUTES`): `service.name` (`homelab-dashboard-collector`,
`homelab-dashboard-web`), `service.namespace` (`homelab-dashboard`),
`service.version` (the build's git SHA), `deployment.environment.name`
(`production`), `k8s.namespace.name`, `k8s.pod.name`, `k8s.node.name`.

The web role builds its span by hand in the middleware of
`dashboard/internal/web/public.go`, next to the existing request log:
`otelhttp` would add `client.address`, `user_agent.original` and the full
URL, which Requirement 3.2 forbids. `app.synthetic` is true only when the
header `X-Homelab-Synthetic` equals `o11y-loadgen`; the header's value is
never recorded. `app.theme` is the `theme` cookie mapped to the three
values; any other cookie value is `default`. The request URL's query
string, the client address, the user agent and the referrer are never
read into telemetry.

The push carries W3C `traceparent` (the SDK's propagator), so a cycle's
`push.send` and the web pod's `push.receive` are one trace. Web requests
start their own traces (no incoming `traceparent` is trusted: it comes from
the internet).

`telemetry.AllowedKeys` is the allow-list above, read from
`dashboard/internal/telemetry/allowed-keys.json` (embedded; span and
resource keys), the one list the collector's Honeycomb filter is also
built from ([Honeycomb set-up](#honeycomb-set-up)). A test
records every span the existing collector and web tests produce (an
in-memory exporter) and fails on a key outside it (Requirement 3.3).

Logs: a fan-out `slog.Handler` writes every record both to the existing
JSON handler on stdout (unchanged lines) and to `otelslog` (scope name
`homelab-dashboard`), which attaches the trace and span ID of the context.
The web role's existing `request` record is logged with the request's
context, so each request log line links to its span.

Metrics: the client_golang registry each role already builds is read by
`contrib/bridges/prometheus` into an SDK `MeterProvider` with a periodic
reader every 30 s, so OTLP carries the same `homelab_dashboard_*` (and the
Go runtime and process collectors) that the main Prometheus scrapes. No
new instruments.

SDK settings: batch span processor (queue 2048, batch 512, export every
5 s, timeout 10 s), batch log processor (same), endpoint and switch from
the standard variables `OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` and `OTEL_SDK_DISABLED`. No
sampling. On `SIGTERM` the providers flush for at most 5 s.

## Components in o11y-compare

One Argo CD Application `o11y-compare` (`clusters/homelab/platform/o11y-compare.yaml`,
project `platform`, sync wave 25, after SigNoz), multi-source like
`signoz`: the three charts with their values from
`platform/o11y-compare/values-*.yaml`, and the rendered local manifests
`deploy/platform/o11y-compare/resources`. Namespace `o11y-compare` in
`infrastructure/namespaces/namespaces.yaml`, Pod Security `restricted`
enforced, `Delete=false,Prune=false` like the others.

| Component | Source | Storage | Resources (request / limit) |
| --- | --- | --- | --- |
| `otel-fanout` | chart `opentelemetry-collector`, `mode: deployment`, image contrib | none (memory queues) | 20m, 64Mi / 256Mi |
| `loki` | chart `loki` (grafana-community), `deploymentMode: SingleBinary` | PVC 5 GiB `iscsi` (chunks, TSDB index, compactor); WAL on a memory `emptyDir`, 256Mi | 50m, 256Mi / 1Gi |
| `tempo` | chart `tempo` (grafana-community), single binary | PVC 5 GiB `iscsi` (blocks); WAL on a memory `emptyDir`, 256Mi | 50m, 256Mi / 1Gi |
| `prometheus-o11y-compare` | `Prometheus` resource `o11y-compare` (local manifest) | PVC 5 GiB `iscsi` (TSDB and WAL) | 50m, 256Mi / 1Gi |
| `o11y-loadgen` | Deployment, `loadgen.py` from a ConfigMap | none | 5m, 16Mi / 64Mi |
| `o11y-bench` | CronJob, suspended, `bench.py` and `queries.json` from a ConfigMap | none | 50m, 64Mi / 256Mi |

`iscsi`, not `iscsi-retain`: the data is disposable telemetry, as
SigNoz's is. The WALs go to memory so that each volume holds persisted
data only (the disk figures stay clean) and the eMMC sees no WAL writes.

Placement: Loki, Tempo, the `o11y-compare` Prometheus and the benchmark
pod carry a preferred pod affinity to the ClickHouse pod
(`app.kubernetes.io/name: clickhouse` in `signoz`, topology
`kubernetes.io/hostname`). Every store then shares one node's CPU, memory
and iSCSI path, so a query time difference is not a node difference. Today
that node is `homelab-w-1`; its CPU use is recorded with every benchmark.

Retention: 14 days on each store (Loki `retention_period: 336h` with the
compactor's retention on, Tempo `block_retention: 336h`, Prometheus
`retention: 14d`, `retentionSize: 4GB`). SigNoz keeps its settings: logs
15 days (unchanged, Requirement 8.5), traces 7 days, metrics 30 days.
Each measurement runs within 7 days of its window's start.

Settings that shape the comparison, all else at the product's defaults:

- Loki: `auth_enabled: false`, schema v13 with the TSDB index, OTLP
  ingestion with the default resource-attribute labels (`service_name`,
  `k8s_namespace_name`, ...) and every other attribute as structured
  metadata; the chart's memcached caches, gateway, canary and test off,
  and the embedded in-process results cache on instead, so Loki caches as
  a single binary would without two extra pods.
- Tempo: receivers OTLP/HTTP only; `backend: local`; the metrics generator
  on with the `span-metrics`, `service-graphs` and `local-blocks`
  processors (the last one serves TraceQL metrics, `count_over_time()`
  and `compare()`), remote write to the `o11y-compare` Prometheus.
  SigNoz's collector computes span metrics into ClickHouse by default, so
  both stacks derive request metrics from spans.
- Prometheus `o11y-compare`: `enableOTLPReceiver: true`,
  `enableRemoteWriteReceiver: true`, OTLP `promoteResourceAttributes:
  [service.name, k8s.pod.name]`, no `serviceMonitorSelector`,
  `podMonitorSelector`, `probeSelector`, `ruleSelector` or `alerting`: it
  scrapes nothing, evaluates nothing, sends nothing. Label
  `homelab.lilalala.com/prometheus: o11y-compare`; its own ServiceAccount
  with no RBAC; a Service `prometheus-o11y-compare` on 9090; the main
  Prometheus scrapes its `/metrics` through ServiceMonitor
  `o11y-compare/prometheus-o11y-compare`, so the `prometheus_tsdb_*`
  values at W0 and W1 are on record.
- `otel-fanout`: [The fan-out collector](#the-fan-out-collector).
- SigNoz: no change but the collector's network policy; the ClickHouse
  UDF stays off, because the metric panels use PromQL, which SigNoz's
  query service evaluates without it.

Grafana: three data sources in a ConfigMap in `monitoring` labelled
`grafana_datasource: "1"` (the chart's sidecar loads it without a
restart), from `platform/o11y-compare/resources/grafana-datasources.yaml`:
`o11y-loki`, `o11y-tempo` (trace-to-logs on `o11y-loki` by trace ID,
service map from `o11y-prom`) and `o11y-prom`, fixed uids. Logs, Traces
and Metrics Drilldown are the apps Grafana 13 bundles; nothing to install.
No alert rule, contact point or notification policy is added.

## The fan-out collector

```yaml
receivers:
  otlp:
    protocols:
      http: { endpoint: 0.0.0.0:4318 }
processors:
  memory_limiter: { check_interval: 1s, limit_mib: 180, spike_limit_mib: 40 }
  batch: { send_batch_size: 512, timeout: 5s }
exporters:
  otlphttp/signoz: { endpoint: http://signoz-otel-collector.signoz.svc.cluster.local:4318 }
  otlphttp/loki: { logs_endpoint: http://loki.o11y-compare.svc:3100/otlp/v1/logs }
  otlphttp/tempo: { traces_endpoint: http://tempo.o11y-compare.svc:4318/v1/traces }
  otlphttp/prom: { metrics_endpoint: http://prometheus-o11y-compare.o11y-compare.svc:9090/api/v1/otlp/v1/metrics }
service:
  pipelines:
    traces: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlphttp/signoz, otlphttp/tempo] }
    logs: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlphttp/signoz, otlphttp/loki] }
    metrics: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlphttp/signoz, otlphttp/prom] }
  telemetry:
    metrics: # pull on 0.0.0.0:8888, ServiceMonitor for the main Prometheus
```

Each exporter has its own `sending_queue` (in memory, 1,000 batches) and
`retry_on_failure` (up to 10 minutes): one slow contender never holds the
other, and the counters `otelcol_exporter_sent_*` and
`otelcol_exporter_send_failed_*` per exporter prove what each received
(Requirement 2.4). The batch processor runs once, before the fan-out, so
both exporters send identical batches. The main Prometheus scrapes
`:8888` through ServiceMonitor `o11y-compare/otel-fanout` (label
`release: kube-prometheus-stack`), so those counters survive a collector
restart.

Experiment B changes the exporters to `traces: [otlphttp/signoz,
otlphttp/tempo]`, `logs: [otlphttp/loki]`, `metrics: [otlphttp/prom]`, and
adds a second traces pipeline on the same receiver, `traces/honeycomb`:
processors `[memory_limiter, batch, transform/honeycomb]`, exporter
`otlphttp/honeycomb` ([Honeycomb set-up](#honeycomb-set-up)). The filter
sits in its own pipeline so that SigNoz and Tempo keep receiving the
unfiltered spans, identical to each other.

## Network policies

Namespace `o11y-compare` is enforced from the start: an
`enforce-default-deny` in `infrastructure/network-policies/90-enforcement.yaml`
(kubelet probes in, cluster DNS out), and allow-lists in
`platform/o11y-compare/resources/network-policy.yaml`, one per component:

| Component | In | Out |
| --- | --- | --- |
| `otel-fanout` | `homelab-dashboard` collector and web pods on 4318; main Prometheus on 8888 | `signoz-otel-collector` 4318, `loki` 3100, `tempo` 4318, `prometheus-o11y-compare` 9090; B: `world` 443 |
| `loki` | `otel-fanout` and Grafana on 3100 | none |
| `tempo` | `otel-fanout` on 4318, Grafana on 3200 | `prometheus-o11y-compare` 9090 |
| `prometheus-o11y-compare` | `otel-fanout`, `tempo`, Grafana and the main Prometheus on 9090 | none |
| `o11y-loadgen` | none | `homelab-dashboard-web` 8080 |
| `o11y-bench` | none | Grafana 3000, `signoz` (UI service) 8080 |

Matching rules in the existing files: egress to `otel-fanout:4318` for both
roles and ingress from `o11y-loadgen` on 8080 for the web role
(`infrastructure/network-policies/56-homelab-dashboard.yaml`); ingress
from `otel-fanout` on 4318 to `signoz-otel-collector` and from
`o11y-bench` on 8080 to the SigNoz UI
(`platform/signoz/resources/network-policy.yaml`); Grafana's egress to the
three stores and ingress from `o11y-bench` on 3000
(`infrastructure/network-policies/88-monitoring.yaml`, if `monitoring`
restricts that direction). Honeycomb egress is `world` on 443, not
`toFQDNs`, as for the dashboard's GitHub calls (FQDN policy routes every
DNS query through Cilium's proxy).

## Load generator

`platform/o11y-compare/loadgen/loadgen.py` (standard library), one
request every 5 s (17,280 a day) to
`http://homelab-dashboard-web.homelab-dashboard.svc:8080`, with the header
`X-Homelab-Synthetic: o11y-loadgen` and a mix drawn from a fixed seed:

| Dimension | Values (share) |
| --- | --- |
| path | `/` (50%), `/fr/` (25%), `/snapshot.json` (15%), `/theme.css` (5%), `/does-not-exist` (5%) |
| theme cookie | none (40%), `light` (30%), `dark` (30%) |
| method | `GET` (90%), `HEAD` (10%) |

It logs one JSON line per minute (requests, errors by status), never
retries, and exits non-zero only on a bad configuration. It calls the
Service directly, so the public Gateway figures and the blackbox SLO do
not include it; the dashboard's own `homelab_dashboard_http_requests_total`
does, which no alert or public figure reads.

## Dashboards

`platform/o11y-compare/bench/queries.json` is the single source: each
entry has an `id`, a `panel` title, a `signal`, a `range` (`1h`, `24h`,
`72h`), and per contender (`grafana`, `signoz`, B: `honeycomb`) the query
body: for Grafana the data source uid and the PromQL, LogQL or TraceQL;
for SigNoz the `/api/v5/query_range` composite query (PromQL for metrics,
the builder for logs and traces). Metric names differ after each OTLP
translation (`_total` and unit suffixes); each body uses its contender's
name, and the agreeing counts (Requirement 4.3) prove the panels mean the
same thing.

| Id | Panel (experiment A) | Signal | Range |
| --- | --- | --- | --- |
| M1 | Web requests per second by status code | metrics | 24h |
| M2 | Web p95 duration | metrics | 24h |
| M3 | Collector block duration p95 by block | metrics | 72h |
| L1 | Log records per minute by severity | logs | 24h |
| L2 | Last 100 error records | logs | 24h |
| L3 | Records whose body contains `push` | logs | 72h |
| L4 | Request records with `path=/snapshot.json`, count by `status` | logs | 72h |
| T1 | Spans per minute by service | traces | 24h |
| T2 | p95 span duration by span name | traces | 24h |
| T3 | `collect.block` spans with `app.block=security` over 500 ms, newest 20 | traces | 72h |
| T4 | `prometheus.query` count and mean duration by `app.figure` | traces | 72h |
| T5 | One trace by ID (benchmark only, no panel) | traces | 72h |

L4 filters on a structured field (Loki structured metadata, a ClickHouse
map column); T3 and T4 filter and group on span attributes, T4 on the
widest one (`app.figure`, one value per dashboard figure, tens of
values): the wide-event cases.

Grafana: `platform/o11y-compare/grafana/o11y-compare-a.json`, uid
`o11y-compare-a`, folder `O11y compare`, in a ConfigMap in `monitoring`
labelled `grafana_dashboard: "1"`. SigNoz:
`platform/o11y-compare/signoz/o11y-compare-a.json`, imported by
`scripts/o11y-signoz-dashboards.py`, which logs in as the SigNoz admin
(`platform/secrets/signoz-sso.sops.yaml`, key `admin-password`) through a
port-forward to `svc/signoz` 8080, and creates or replaces each dashboard
by title. `scripts/o11y-dashboards-render.py` writes both JSON files from
`queries.json`; `tests/test_o11y_compare.py` fails when a committed file
differs from its render (Requirement 4.2).

## How disk is measured

Each figure covers the measurement window `[W0, W1)`, at least 72 hours,
whole hours, ending at least one hour before the measurement.

| Contender, signal | Bytes | Items |
| --- | --- | --- |
| SigNoz, traces | the experiment's rows of `signoz_traces.signoz_index_v3` and `traces_v3_resource`, copied into scratch tables ([below](#clickhouse-scratch-copies)); plus, as the full footprint, `sum(bytes_on_disk)` of all active parts of `signoz_traces` minus the baseline recorded before go-live | spans in `signoz_index_v3` with the experiment's `serviceName`, in the window |
| SigNoz, logs | the experiment's rows of `signoz_logs.logs_v2` (`scope_name = 'homelab-dashboard'`, the OTLP path; Vector's copy has scope `vector`) and their `logs_v2_resource` rows, in scratch tables | those rows |
| SigNoz, metrics | the experiment's rows of `signoz_metrics.samples_v4` and `time_series_v4` (resource `service.name` of the experiment, span metrics included), in scratch tables; plus, as the full footprint, all of `signoz_metrics` minus the baseline | samples |
| Loki | `kubelet_volume_stats_used_bytes` of its PVC at W1, minus the value at W0 (WAL in memory, so this is chunks, index and compactor files) | `sum(count_over_time({service_name=~"homelab-dashboard-.+"}[<window>]))` |
| Tempo | the same volume difference on its PVC | spans: TraceQL metrics `{resource.service.name=~"homelab-dashboard-.+"} \| count_over_time()` summed over the window |
| Prometheus `o11y-compare` | `prometheus_tsdb_storage_blocks_bytes` at W1 minus at W0; WAL and head chunks (`prometheus_tsdb_wal_storage_size_bytes`, `prometheus_tsdb_head_chunks_storage_size_bytes`) apart | `prometheus_tsdb_head_samples_appended_total` increase over the window |
| Honeycomb (B) | not visible (vendor storage) | `otelcol_exporter_sent_spans_total{exporter="otlphttp/honeycomb"}` |

The volume difference works because each store's volume holds only that
store's persisted data and nothing expires inside 14 days. Loki and Tempo
compact as they go; a difference over 72 hours or more holds the
compacted size of the early data and the fresher blocks of the last
hours, as a running install would.

### ClickHouse scratch copies

Only the scratch copies give per-service bytes: SigNoz's tables mix every
service (and, for logs, every namespace, Tetragon included), and their
size is a total. For each table:

```sql
CREATE DATABASE IF NOT EXISTS o11y_bench;
-- A plain MergeTree with the source's columns and codecs, its sorting and
-- partition keys copied from system.tables. Never `AS <table>` alone: that
-- copies the Replicated engine and its ZooKeeper path.
CREATE TABLE o11y_bench.logs_v2 AS signoz_logs.logs_v2
  ENGINE = MergeTree PARTITION BY <partition_key> ORDER BY <sorting_key>;
INSERT INTO o11y_bench.logs_v2 SELECT * FROM signoz_logs.logs_v2
  WHERE scope_name = 'homelab-dashboard' AND <window on timestamp>
  SETTINGS max_memory_usage = 1000000000;
OPTIMIZE TABLE o11y_bench.logs_v2 FINAL;
SELECT sum(bytes_on_disk), sum(rows) FROM system.parts
  WHERE database = 'o11y_bench' AND table = 'logs_v2' AND active;
```

`OPTIMIZE ... FINAL` merges the copy fully, so these figures are
ClickHouse's best case; the full-footprint lines (traces, metrics) show the
live, partly merged state and the auxiliary tables (attribute keys,
summaries, the 5m and 30m rollups). The full footprint covers all the
experiment data held, not the window: it is divided by all the
experiment's items in those tables at measurement time, and that
per-item figure times the window's items is the window's full footprint.
The report gives both. The
measurement drops `o11y_bench` at its start (if a previous run left it)
and at its end. The baseline of `signoz_traces` and `signoz_metrics`
(their bytes and rows before any experiment data: 1.8 KiB and 166 KiB on
2026-12-04) is recorded in the pull request of task 4 and passed to the
script.

Per-item bytes (bytes divided by items) are the headline when counts
differ by more than 1% (Requirement 2.4): they do not depend on a gap.

## How query time is measured

`platform/o11y-compare/bench/bench.py`, run as a Job from the suspended
CronJob `o11y-compare/o11y-bench`
(`kubectl -n o11y-compare create job --from=cronjob/o11y-bench o11y-bench-<utc>`):

- Grafana: `POST http://kube-prometheus-stack-grafana.monitoring.svc/api/ds/query`
  with the data source uid, the query and the window, bearer token of the
  Grafana service account `o11y-bench` (Viewer).
- SigNoz: `POST http://signoz.signoz.svc:8080/api/v5/query_range`, header
  `SIGNOZ-API-KEY` (a Viewer key named `o11y-bench`).
- Both tokens: Secret `o11y-compare/o11y-bench` (keys `grafana-token`,
  `signoz-api-key`) from `platform/secrets/o11y-bench.sops.yaml`.
- Order: for each query, one warm-up run per contender, then 20 rounds,
  each round running the contenders in alternating order, 2 s apart.
  Wall time from request sent to body read, in milliseconds.
- Each run records the HTTP status, the bytes returned and the number of
  rows or series; a 200 with an error body counts as an error.
- Every query uses the same absolute `[start, end)` for all its runs, so
  the data does not move under the benchmark.
- Output: one JSON line per run, then a summary line per query and
  contender (`first_ms`, `p50_ms`, `p95_ms`, `max_ms`, `errors`, `rows`),
  on stdout; the measurement script reads it with `kubectl logs`.

Query time through the UI's backend is what the operator waits for; it
includes Grafana's data source proxy and SigNoz's query translation. Both
sides pay one internal hop (Grafana to Loki, SigNoz to ClickHouse).

## The works checklist

Per contender, answered with evidence in the report:

1. Every signal arrives: zero `send_failed` for its exporter over the
   window, counts within 1% (Requirement 2.4).
2. Every dashboard panel renders without an error and with data.
3. From a trace, its log records open (Grafana: Tempo's trace-to-logs;
   SigNoz: the trace's Logs tab), and from a log record, its trace.
4. A free-text log search (L3) and a structured-field filter (L4) return
   the same rows on both.
5. A filter and a group-by on span attributes (T3, T4) work, and so does
   a lookup by trace ID (T5).
6. No restart of an experiment component in the window
   (`kube_pod_container_status_restarts_total`), and ingestion never
   refused (`otelcol_exporter_send_failed_*` 0).
7. The operator's own check (his answer, verbatim in substance).

## Measurement procedure, experiment A

One agent session, in this order. Every number comes from
`scripts/o11y-compare-measure.py` (standard library, runs on the
operator's Mac with `KUBECONFIG`, calls `kubectl` with
`--request-timeout`; refuses an `--out` inside a git work tree, so no
result can be committed by mistake). `docs/runbooks/o11y-compare.md`
holds the same steps with their commands.

1. `--check`: lists every contender and signal with its first and last
   data point, the sent and failed counters, and the longest complete
   period (every signal in every contender, no failed sends). Expected:
   a complete period of at least 72 h. Otherwise: pause (`warning`) with
   the hour it will be reached, and stop.
2. Read and record the settings that must be unchanged: SigNoz retention
   (logs 15 d, traces 7 d) through its API, and the absence of alert
   rules and channels in SigNoz and Grafana. A difference stops the run
   and is reported.
3. `--disk --window <W0>/<W1>`: the table of [How disk is measured](#how-disk-is-measured),
   with the SigNoz baseline from task 4. Writes `disk.json`.
4. `--bench --window <W0>/<W1>`: creates the benchmark Job, waits for it
   (bounded: 30 min), reads its log, records node and node CPU use, writes
   `bench.json`. About 12 queries x 2 contenders x 21 runs x 2 s: 20 minutes.
5. `--works`: the counts, restarts and failures of the checklist, and the
   panel query results; writes `works.json`. Items 2, 3 and 7 of the
   checklist are the operator's.
6. Pause: `send_message` with severity `warning` to the orchestrator: the
   operator-check list below, the headline numbers so far, and the
   question "Anything wrong or missing on these dashboards?".
7. After the answer: apply his feedback (a dashboard fix is a pull
   request through `scripts/pr-merge.sh`, then steps 4 and 5 again for the
   queries it changes), then write `report-a.md` in the results directory
   and open the pull request that adds the figures to [Results](#results).
8. End with the report path and the go/no-go question for experiment B.

The operator-check list (filled with real URLs by the session):

| Name | Contender | URL | Shows | Login |
| --- | --- | --- | --- | --- |
| O11y compare / homelab-dashboard | Grafana | `https://grafana.lilalala.com/d/o11y-compare-a` | the 11 panels of [Dashboards](#dashboards), last 24 h: about 0.25 requests/s, all 200 but the generator's 404s; spans from both services | Keycloak (group `admins`, TOTP) |
| Traces Drilldown, service `homelab-dashboard-collector` | Grafana | `https://grafana.lilalala.com/a/grafana-exploretraces-app` | a `collect.cycle` trace with its `push.receive` child from the web role, and its logs | Keycloak |
| Logs Drilldown, `service_name=homelab-dashboard-web` | Grafana | `https://grafana.lilalala.com/a/grafana-lokiexplore-app` | the request records, with `trace_id` links | Keycloak |
| O11y compare / homelab-dashboard | SigNoz | `https://signoz.lilalala.com/dashboard/<id>` | the same 11 panels, the same values | Keycloak (`admins`, TOTP), then SigNoz's admin login |
| Traces explorer, `homelab-dashboard-collector` | SigNoz | `https://signoz.lilalala.com/traces-explorer` | the same trace and its Logs tab | the same |
| Logs explorer, scope `homelab-dashboard` | SigNoz | `https://signoz.lilalala.com/logs/logs-explorer` | the request records, with trace links | the same |

## Experiment B

Starts only after the operator's go on report A (Requirement 10).

### Honeycomb set-up

The operator creates a free Honeycomb account in the EU region
(`ui.eu1.honeycomb.io`), with no payment card, an environment
`homelab-o11y`, an ingest key and a configuration key (boards, queries,
columns). Both are owner actions, asked in chat with these exact steps.
The ingest key goes to `platform/secrets/o11y-honeycomb.sops.yaml` (key
`ingest-key`, Secret `o11y-compare/honeycomb`, read by `otel-fanout` as
the header `x-honeycomb-team`). The configuration key goes to
`platform/secrets/o11y-honeycomb-config.sops.yaml`, which no Secret
generator lists: only `scripts/o11y-honeycomb-board.py` reads it, on the
Mac, through `scripts/lib/sops-age.sh`; it never reaches the cluster.

Exporter `otlphttp/honeycomb`: endpoint `https://api.eu1.honeycomb.io`,
dataset from the service name, its own queue and retries. Processor
`transform/honeycomb`, the last one before that exporter, keeps only
allow-listed keys with OTTL, in every place a key can hide:

```yaml
transform/honeycomb:
  error_mode: propagate # a failing statement drops the batch, never sends it unfiltered
  trace_statements:
    - context: resource
      statements: ['keep_keys(attributes, [<resource allow-list>])']
    - context: span
      statements: ['keep_keys(attributes, [<span allow-list>])']
    - context: spanevent
      statements: ['keep_keys(attributes, [])']
```

The two lists come from `dashboard/internal/telemetry/allowed-keys.json`:
`scripts/o11y-dashboards-render.py` writes them into a generated values
file, `platform/o11y-compare/values-otel-fanout-honeycomb.yaml`, the
chart's second value file, which holds only this processor. Span links
carry no attributes here. `keep_keys`, not the `redaction` processor: it
works on resource and event attributes too, and fails closed. `tests/test_o11y_compare.py` fails if the Honeycomb
pipeline lacks the processor or has another processor after it, if
`error_mode` is not `propagate`, if a list differs from
`allowed-keys.json`, or if `allowed-keys.json` holds any key in
`FORBIDDEN` (`client.address`, `client.port`, `source.address`,
`network.peer.address`, `user_agent.original`, `url.full`, `url.query`,
`http.request.header.*`, `enduser.*`, `user.*`, `session.id`).

Volume: about 70,000 spans a day is 2.1 M a month, about 10% of the free
plan's 20 M events. The plan has no SLO feature (SLOs start on the paid
plan), two triggers (none used) and BubbleUp. Over the monthly limit
Honeycomb notifies, then throttles after a second month; with no card
there is nothing to bill.

### SLO dashboards

Two objectives of the web role, both 99.5% over the dashboard's time
range (no recording rules, which SigNoz and Honeycomb lack):

- Availability: requests not answered 5xx, out of all requests.
- Latency: requests answered within 100 ms (`le="0.1"`, the largest
  bucket of `homelab_dashboard_http_request_duration_seconds`), out of all
  requests.

Panels, the same on each contender: the two SLIs over the range, the error
budget left at 99.5%, the burn rate over 1 h and 6 h, bad requests per
minute. Grafana computes them from the metrics in the `o11y-compare`
Prometheus (the standard way there), SigNoz and Honeycomb from the
`http.request` spans. Grafana `O11y compare / SLO` (uid
`o11y-compare-slo`), SigNoz `O11y compare / SLO`, Honeycomb board
`O11y compare / SLO` with one saved query per panel (calculated fields
`sli_available` and `sli_fast`), created by
`scripts/o11y-honeycomb-board.py` from the `honeycomb` bodies of
`queries.json`.

### The fault

`DASHBOARD_FAULT` on the web Deployment, format
`fr-light@<start RFC 3339>/<end RFC 3339>`. Inside the window, a request
that is synthetic and has `app.lang=fr` and `app.theme=light` waits
1.5 s, and three in ten of them (a counter, deterministic) answer 500;
its span gets `app.fault=true`. About 7.5% of the generator's requests
(`/fr/` 25% x `light` 30%, one every 67 s) match. Visitors and the
blackbox probes never send the synthetic header, so the public SLO and the household never see the
fault (Requirement 8.4). The value is set in the pull request that
deploys experiment B, with a window on the second weekday of the soak,
09:00-15:00Z, so no merge is needed to start or stop it.

### The hunt

Started from the symptom only: "the SLO dashboard shows bad requests in
the last day; find what they have in common". Per contender, one agent
run through the APIs, in a fixed order that does not depend on knowing
the fault:

- Grafana stack: the SLO dashboard; then Tempo's TraceQL `compare()`
  (what Traces Drilldown's Comparison tab runs) with the bad requests as
  the selection; then Loki for the same trace IDs. Logs and metrics may
  be used: the stack has all three.
- SigNoz: the SLO dashboard; then a group-by of bad `http.request` spans
  over one attribute at a time, in the allow-list's alphabetical order,
  until one value covers at least 90% of them, then the same within it.
  If task 12 finds a selection-against-baseline comparison in SigNoz at
  the pinned version, the hunt uses it first, as for the other two.
- Honeycomb: BubbleUp on the bad requests in the SLO board's heatmap. The
  free plan has no query API; if the Honeycomb MCP server's query tool
  works with the configuration key, the run uses it; otherwise the
  operator runs BubbleUp during his check, with three written steps, and
  reports what it showed.

Recorded per contender: the number of queries until the attributes
`app.lang=fr` and `app.theme=light` (and `app.synthetic`) are named, the
sum of their response times, and whether the answer was right.

### Measurement, experiment B

The procedure of experiment A, with: SigNoz traces only and Honeycomb
traces only in the counts (Requirement 11.1); the SLO dashboards and the
hunt added; the bench run on the B query set (the SLO panels and the hunt
queries); Honeycomb query times through the MCP query tool, timed against
an empty tool call, ten runs, where task 12 found it usable, else "not
measurable on the free plan". Soak: 72 hours from B's go-live,
the fault window inside it. The operator-check list adds every Honeycomb
board and saved query (URL under `https://ui.eu1.honeycomb.io/<team>/environments/homelab-o11y/`,
login with his Honeycomb account), and the SLO dashboards in Grafana and
SigNoz.

## Error handling

| Operation | Fails when | Recoverable | What the caller gets | Logged |
| --- | --- | --- | --- | --- |
| SDK set-up in a role | bad `OTEL_*` value | yes | no-op providers, the role runs as today | ERROR once at start, `telemetry disabled` with the variable |
| Span, log or metric export | `otel-fanout` down or slow | yes | nothing: batches dropped when the 2,048 queue is full | WARN at most once a minute, `telemetry export failed` with the signal and error (the SDK's global error handler) |
| Push `traceparent` | missing or bad on the web side | yes | `push.receive` starts a new trace | no |
| `otel-fanout` export to one contender | contender down, 5xx, 429 | yes, retried 10 min | the other contenders unaffected (own queues); after 10 min the batch is dropped and counted in `otelcol_exporter_send_failed_*` | WARN by the collector |
| `otel-fanout` memory over 180 MiB | burst | yes | 503 to the SDK, which retries with backoff, then drops | WARN by the collector |
| Store volume full | growth over 5 GiB | yes (resize the PVC) | refused writes, counted as failed sends; no page (Requirement 8.2) | the store's own ERROR; `--check` reports it |
| Load generator request | 5xx, timeout 5 s | yes | counted in its per-minute line, next request on schedule | INFO per minute |
| `DASHBOARD_FAULT` parse (B) | not `fr-light@<start>/<end>`, end before start, window over 8 h | yes | fault off | ERROR once at start |
| Benchmark query | HTTP error, error body, 60 s timeout | yes | the run counts as an error; the query is `failed` in the report if more than 2 of 21 runs fail | one JSON line per run |
| Benchmark authentication | 401 or 403 | no | exit 2 naming the Secret key | ERROR line |
| `queries.json` | duplicate id, missing body, unknown range | no | the Job exits 2 before any query; CI fails earlier | ERROR line |
| Measurement script, a `kubectl` call | timeout, non-zero exit | no for that step | exit 1 naming the step; files already written stay; a rerun is safe | to stderr |
| ClickHouse scratch copy | memory limit, timeout | no for that figure | that figure `error` in `disk.json`, the others still computed; `o11y_bench` dropped in a `finally` | to stderr |
| SigNoz dashboard import | login or API error | no | exit 1; dashboards already replaced stay, a rerun replaces the rest | to stderr |
| Honeycomb ingest (B) | 401 bad key, 429 | 401 no, 429 yes | its exporter fails or retries; SigNoz and Tempo unaffected | WARN by the collector |

## Inputs and validation

| Input | Required | Rule | On failure |
| --- | --- | --- | --- |
| `X-Homelab-Synthetic` header | no | exactly `o11y-loadgen` sets `app.synthetic=true` | anything else: `false`; the value is never recorded |
| `theme` cookie | no | `light` or `dark` | anything else: `default` |
| Incoming `traceparent` on public requests | no | ignored | not applicable |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | absolute `http` or `https` URL | unset: telemetry off; invalid: off and ERROR |
| `DASHBOARD_FAULT` (B) | no | `fr-light@<RFC 3339>/<RFC 3339>`, start before end, at most 8 h | off and ERROR |
| `queries.json` | yes | JSON; unique `id`; `range` in `1h`, `24h`, `72h`; a body for every contender the experiment names; Grafana bodies name one of the three uids | bench exits 2; CI test fails |
| Bench tokens | yes | non-empty Secret keys | exit 2 |
| Measurement `--out` | yes | a directory outside any git work tree | exit 2 |
| Measurement `--window` | for `--disk`, `--bench`, `--works` | `<W0>/<W1>` in RFC 3339, whole hours, at least 72 h, W1 at least 1 h ago | exit 2 |

## Invariants and who enforces them

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| Alertmanager is the only paging path | CI (`tests/test_o11y_compare.py`: the `o11y-compare` Prometheus has no `alerting` and no rule selector, the experiment adds no Grafana alerting provisioning, the collector config has no alerting exporter); the measurement's step 2 reads SigNoz and Grafana live | CI sees git; SigNoz alerts and Honeycomb triggers live only in their UIs |
| The experiment never pages | promtool cases in `tests/prometheus/` for the three exclusions | the rules are the only path to a page |
| No user-identifying field | the web middleware (built by hand, no `otelhttp`), the Go allow-list test, the Honeycomb `transform/honeycomb` allow-list and its CI test; B's measurement lists Honeycomb's dataset columns and checks them against the allow-list | three layers: the code that creates the data, the test that proves it, the egress that does not trust either |
| Every contender gets the same data | `otel-fanout`: one receiver, one batch, then the exporters; the measurement's counts check | the collector is the only place that sees all of it |
| The experiment service never waits on telemetry | the SDK's async batch processors with bounded queues; the kill switch | the service is the one thing with an SLO |
| Tetragon, Vector's Tetragon pipeline, SigNoz logs retention unchanged | the task list touches none of them; the measurement's step 2 records the retention | no CI check can see a UI setting |
| Results never in git | `--out` refused inside a work tree | the results directory is local by rule |

## Sizing

| Signal | Per day (estimate) | 14 days |
| --- | --- | --- |
| Spans | collector 1,440 cycles x about 35 spans = 50,000; web 2,900 + 17,280 requests = 20,000 | about 1 M spans; a few hundred MB raw, tens of MB stored |
| Log records | about 20,000 (one per request, plus the collector's) | 280,000 |
| Metric series | about 300 (the bridged registry, span metrics) | at 30 s: about 12 M samples |

A 5 GiB volume per store is ten times the expected need. ClickHouse gets
the same few tens of MB; its volume (50 GiB) must be under 80% used before
go-live, checked in task 4: it was 79% on 2026-12-03, and the Tetragon
trim and the partitions expiring through 2026-12-05 lower it. At 80% or
more, task 4 waits and says so in chat; growing the volume is not part of
this spec (Requirement 8.5).

Memory: about 0.9 GiB of requests and 3.6 GiB of limits in total; every
node had more than 18 GiB free on 2026-12-04.

## Testability

- Go unit tests (`dashboard/internal/telemetry`, the existing collector and
  web tests with an in-memory exporter): the allow-list, the synthetic
  marker, the theme mapping, no telemetry when disabled or unset, the
  `traceparent` on the push and its extraction, the log bridge carrying
  trace IDs, and (B) the fault parser and matcher. Coverage stays above
  the `dashboard 80` floor.
- Python unit tests (`tests/test_o11y_compare.py`): `queries.json`
  validation, the dashboard renders against the committed files, the
  benchmark's interleaving, percentiles and error accounting (against a
  local `http.server`), the measurement script with a fake `kubectl`
  (`--check` windows, `--out` refusal, the disk arithmetic), the collector
  config checks, the load generator's mix from its seed.
- promtool: the three exclusions.
- CI render, kubeconform, Kyverno and kube-linter over
  `deploy/platform/o11y-compare/`; `otel-fanout` and `o11y-loadgen` boot
  in the kind job (`ci/kind-workloads.txt`).
- Live: `--check` after each deployment task, and the measurement itself.

## Open facts, checked in task 1

Read-only, from the chart sources, the product docs at the pinned
versions and the live cluster; the answers go into this design (in place)
before any manifest:

1. The current `grafana-community/loki` and `grafana-community/tempo`
   charts run a single binary on a filesystem, ingest OTLP/HTTP and ship
   arm64 images. If Tempo's current chart cannot keep blocks on a local
   filesystem, the newest chart version that can is pinned, held in
   Renovate, and the hold is a `deferred` issue.
2. SigNoz v0.153 serves `/api/v5/query_range` for logs, traces and PromQL,
   accepts a Viewer API key on it, and evaluates PromQL
   `histogram_quantile` without the ClickHouse UDF. If the last fails, the
   UDF is turned on in its own weekday pull request before task 4.
3. Grafana 13.3 bundles Logs, Traces and Metrics Drilldown, and the
   data-source sidecar of the chart reloads a new `grafana_datasource`
   ConfigMap without a restart.
4. The names each store gives the bridged metrics (`_total`, unit
   suffixes, dots), for `queries.json`.
5. The SigNoz table and column names of [How disk is measured](#how-disk-is-measured)
   in v0.153 (`scope_name`, `serviceName`, the resource tables), and
   whether `CREATE TABLE ... AS <table> ENGINE = MergeTree` keeps the
   source's skip indexes and projections (`SHOW CREATE TABLE` of both);
   where it does not, the scratch tables add them explicitly, so their
   bytes count them.
6. Whether `monitoring` restricts Grafana's egress and ingress, for the
   network policy rows.

## Results

Filled by the measurement tasks: the headline figures of each report, no
personal data.

## Why it is like this

- One small first-party service, not a busy third-party one: the
  attributes and the fault are ours, the soak is cheap, and nothing the
  household uses is at risk. Scaling is a separate decision.
- A separate Prometheus for the experiment, not the main one: its bytes
  can be measured alone, and a mistake in the experiment cannot touch the
  Prometheus that pages. Mimir was left out: it adds horizontal scale on
  object storage, which a one-replica homelab does not use.
- One fan-out collector, not two SDK exporters: one batch, the same bytes
  to each contender, and counters that prove it.
- Logs through the SDK, not a second Vector sink: trace IDs on every
  record, and no change to Vector while the Tetragon trim works on it.
- Scratch copies in ClickHouse, not table totals: totals would measure the
  Tetragon trim (Requirement 5.2).
- Query times through Grafana's and SigNoz's own APIs, from the cluster:
  what the UI waits for, without the Gateway and the tailnet in the
  numbers.
