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

Experiment B reuses the Grafana half of it: the fan-out collector stops
sending anything to SigNoz (left out of B, operator, 2026-12-21), starts
sending traces to Honeycomb (EU, free plan) through an attribute
allow-list, and the web role gets a fault switch that only synthetic
requests can trip, in a fixed window. B's SLO panels, hunt queries and
alert queries come from their own file, `queries-b.json`.

```mermaid
flowchart LR
  LG[o11y-loadgen] -- synthetic requests --> WEB
  GW[shared Gateway: visitors, probes] --> WEB[homelab-dashboard-web]
  COL[homelab-dashboard-collector] -- push + traceparent --> WEB
  COL -- OTLP/HTTP --> FO[otel-fanout]
  WEB -- OTLP/HTTP --> FO
  FO -- A only: traces, logs, metrics --> SZC[signoz-otel-collector] --> CH[(ClickHouse)]
  FO -- logs --> LOKI[(Loki)]
  FO -- traces --> TEMPO[(Tempo)]
  FO -- metrics --> PO[(Prometheus o11y-compare)]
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
`grafana-community` charts (`loki` in `Monolithic` mode, `tempo`
monolithic), filesystem storage; a Prometheus custom resource managed by the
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
| `http.request` (root) | web | server | `http.request.method`, `http.route` (`/`, `/fr/`, `/snapshot.json`, `/theme.css`, `/set-theme`, `/assets`, `other`), `http.response.status_code`, `app.lang` (`en`, `fr`), `app.theme` (`light`, `dark`, `default`), `app.synthetic`, `app.response_bytes`, `app.template` (`page`, `notfound`, `none`), `app.render_ms`, `app.snapshot_age_s`, `app.blocks_stale`, `app.duration_ms` |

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
5 s, timeout 10 s), batch log processor (same), endpoint from the
standard variables `OTEL_EXPORTER_OTLP_ENDPOINT` and
`OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`. The Go SDK does not
implement `OTEL_SDK_DISABLED`, so `dashboard/internal/telemetry` reads it
itself: `true` installs no-op providers and no exporter
([Inputs and validation](#inputs-and-validation)). No sampling. On
`SIGTERM` the providers flush for at most 5 s.

## Components in o11y-compare

One Argo CD Application `o11y-compare` (`clusters/homelab/platform/o11y-compare.yaml`,
project `platform`, sync wave 25, after SigNoz), multi-source like
`signoz`: the three charts with their values from
`platform/o11y-compare/values-*.yaml`, and the rendered local manifests
under `deploy/platform/o11y-compare/`, one source per kustomization root
([tasks.md, To settle at implementation](tasks.md#to-settle-at-implementation)).
Namespace `o11y-compare` in
`infrastructure/namespaces/namespaces.yaml`, Pod Security `restricted`
enforced, `Delete=false,Prune=false` like the others.

The `platform` AppProject (`clusters/homelab/bootstrap/project-platform.yaml`)
permits neither chart repository today; without them Argo CD refuses the
Application, it goes Degraded and `ArgoCDAppStillDegraded` pages. Task 4
adds both URLs to `sourceRepos`, each with a comment naming its chart:
`https://open-telemetry.github.io/opentelemetry-helm-charts` and
`https://grafana-community.github.io/helm-charts` (open fact 1). The
charts must render no cluster-scoped kind (`helm template` with the
committed values, checked in task 4): the `clusterResourceWhitelist`
stays as it is. Loki's chart renders a ClusterRole and ClusterRoleBinding
unless `rbac.namespaced: true`; the other two render none with presets
off and `clusterRole.create: false` (the default).

| Chart (repository) | Version | App | Image (multi-arch index, arm64 in it) |
| --- | --- | --- | --- |
| `opentelemetry-collector` (open-telemetry) | 0.184.1 | 0.166.0 | `otel/opentelemetry-collector-contrib:0.166.0@sha256:3e18fe04181de50bdd72e23ad4a4d6214b54351e63d496f1c58127cc4541ad7f` |
| `loki` (grafana-community) | 21.6.5 | 3.7.11 | `docker.io/grafana/loki:3.7.11@sha256:4c86f2ad5003304c8da84d29da2279b04eb999d716f8089c88e4fa4a44b0781e` |
| `tempo` (grafana-community) | 3.2.1 | 3.1.1 | `docker.io/grafana/tempo:3.1.1@sha256:64e2fbd56d9c2b3412a4b430a58ea59e91a670b1e75f920a0c702213ad145044` |

| Component | Source | Storage | Resources (request / limit) |
| --- | --- | --- | --- |
| `otel-fanout` | chart `opentelemetry-collector`, `mode: deployment`, image contrib | none (memory queues) | 20m, 64Mi / 256Mi |
| `loki` | chart `loki` (grafana-community), `deploymentMode: Monolithic` | PVC 5 GiB `iscsi` (chunks, TSDB index, compactor); WAL on a memory `emptyDir`, 256Mi | 50m, 256Mi / 1Gi |
| `tempo` | chart `tempo` (grafana-community), monolithic (`target: all`) | PVC 5 GiB `iscsi` (backend blocks only, `/var/tempo/traces`); the live-store WAL and local blocks (`/var/tempo/live-store`) and `storage.trace.wal.path` (`/var/tempo/wal`) on a memory `emptyDir`, 256Mi | 50m, 256Mi / 1Gi |
| `prometheus-o11y-compare` | `Prometheus` resource `o11y-compare` (local manifest) | PVC 5 GiB `iscsi` (TSDB and WAL) | 50m, 256Mi / 1Gi |
| `o11y-loadgen` | Deployment, `loadgen.py` from a ConfigMap | none | 5m, 16Mi / 64Mi |
| `o11y-bench` | CronJob, suspended, `bench.py`, `queries.json` and (B) `queries-b.json` from a ConfigMap | none | 50m, 64Mi / 256Mi |

`iscsi`, not `iscsi-retain`: the data is disposable telemetry, as
SigNoz's is. The WALs go to memory so that each volume holds persisted
data only (the disk figures stay clean) and the eMMC sees no WAL writes.

Placement: Loki, Tempo, the `o11y-compare` Prometheus and the benchmark
pod carry a preferred pod affinity to the ClickHouse pod
(`app.kubernetes.io/name: clickhouse` in `signoz`, topology
`kubernetes.io/hostname`). Every store then shares one node's CPU, memory
and iSCSI path, so a query time difference is not a node difference. Today
that node is `homelab-w-1`; its CPU use is recorded with every benchmark.

Retention: 30 days on each experiment store during A (Loki
`retention_period: 720h` with the compactor's retention on, Tempo
`block_retention: 720h`, Prometheus `retention: 30d`, `retentionSize:
4GB`), 60 days since the parking of 2026-12-11 (#2488: Loki
`retention_period: 1440h`, Tempo `retention: 1440h`, Prometheus
`retention: 60d`, `retentionSize` unchanged). The stores are not
recreated for experiment B, so they keep 60 days from A's go-live. SigNoz
keeps its settings, read live on 2026-12-04 from the ClickHouse TTLs:
logs 15 days (unchanged, Requirement 8.5), traces 15 days
(`signoz_index_v3`, `signoz_spans`, `traces_v3_resource`: 1,296,000 s),
metrics 30 days (`samples_v4`, `time_series_v4`: 2,592,000 s). The
SigNoz API gave the same on 2026-12-04 (task 1): `GET
/api/v2/settings/ttl` `default_ttl_days: 15` (logs; the v1 logs answer,
`-1`, reads the old logs schema), `GET /api/v1/settings/ttl?type=traces`
`traces_ttl_duration_hrs: 360`, `?type=metrics`
`metrics_ttl_duration_hrs: 720`, no cold storage. Measurement step 2
compares against those. Each window's `W1`, and the measurement
itself, fall at most 13 days after that experiment's go-live (SigNoz
traces keep 15 days) and, in B, at most 59 days after A's go-live (the
Grafana stores keep 60): no store has deleted any experiment data yet,
and the volume differences and scratch copies cover the same rows. When
B's second bound fails, `--disk` marks the Loki, Tempo and Prometheus
lines `invalid` with the reason, and the report says so.

Settings that shape the comparison, all else at the product's defaults:

- Loki: `deploymentMode: Monolithic` (`SingleBinary` is its deprecated
  alias in chart 21), `auth_enabled: false`, schema v13 with the TSDB
  index, OTLP
  ingestion with the default resource-attribute labels (`service_name`,
  `k8s_namespace_name`, ...) and every other attribute as structured
  metadata; the chart's memcached caches (`chunksCache.enabled`,
  `resultsCache.enabled`), `gateway`, `lokiCanary`, `test` and
  `sidecar.rules` off, the `read`, `write` and `backend` replicas 0,
  `rbac.namespaced: true`;
  `query_range.cache_results: false`, so no query is answered from a
  results cache (Requirement 6.3); `ingester.flush_on_shutdown: true`,
  so a planned restart writes its in-memory chunks before it stops.
  Retention: `limits_config.retention_period` and
  `compactor.retention_enabled` with `delete_request_store: filesystem`.
- Tempo 3.1 has no ingester and no `local-blocks` processor (open fact
  1): in monolithic mode the distributor hands spans in-process to the
  live-store, which serves the most recent data, cuts WAL blocks
  (`max_block_duration` 30 s), completes them into local blocks and
  writes those to the backend (`backend: local`, the PVC), once each
  (replication factor 1). TraceQL metrics (`count_over_time()`,
  `quantile_over_time()`, `compare()`) need no metrics generator: the
  query frontend sends the part of a query older than
  `query_frontend.metrics.query_backend_after` (default 15m) to the
  backend blocks and the rest to the live-store. The metrics generator
  stays off (`tempo.metricsGenerator.enabled: false`, the chart
  default): no span metrics, no service graphs, no remote write, so the
  `o11y-compare` Prometheus holds the bridged metrics only and the
  metrics comparison is the same series on both sides (Requirement
  5.3). Settings: receivers OTLP/HTTP only, through the chart's `config`
  value (its Service template reads `tempo.receivers.jaeger`, so that key
  cannot be removed; the Service keeps unused ports that the network
  policy does not open); `tempo.retention: 720h` (the chart writes
  `backend_scheduler.provider.compaction.compaction.block_retention` and
  `backend_worker.compaction.block_retention`);
  `query_frontend.metrics.max_duration: 168h` (default 24h) and
  `query_frontend.search.max_duration: 168h` (the default) let the 24 h
  and 72 h queries through; `tempo.reportingEnabled: false`. There is
  no `flush_all_on_shutdown`: on `SIGTERM` the live-store abandons the
  WAL blocks it has not completed and replays them from its WAL at the
  next start. With the WAL in memory, a pod recreation loses those
  blocks, about the last minute of spans; a container restart keeps the
  `emptyDir`. The completeness rule counts the loss ([Measurement
  procedure](#measurement-procedure-experiment-a)). Tempo's frontend
  cache stays unconfigured (no results cache); the live-store's own
  per-block `query_range` cache covers only its local blocks (the last
  `complete_block_timeout`, 20m), which no benchmark window reaches
  (`W1` is at least 1 h old).
- Prometheus `o11y-compare`: `enableOTLPReceiver: true`,
  `enableRemoteWriteReceiver: false`, OTLP `promoteResourceAttributes:
  [service.name, k8s.pod.name]`, a `scrapeConfigSelector` that matches
  no object, no `serviceMonitorSelector`, `podMonitorSelector`,
  `probeSelector`, `ruleSelector` or `alerting`: it scrapes nothing,
  evaluates nothing, sends nothing. The selector is there because
  operator v0.94 leaves the configuration unmanaged when every selector
  is empty, and an unmanaged configuration has no `otlp` settings: the
  series then carry neither `service_name` nor `k8s_pod_name` (found in
  task 10). Label
  `homelab.lilalala.com/prometheus: o11y-compare`; its own ServiceAccount
  with no RBAC; `securityContext: {runAsNonRoot: true, runAsUser: 65534,
  runAsGroup: 65534, fsGroup: 65534, seccompProfile: {type:
  RuntimeDefault}}`, because the operator's pods have only run in the
  `privileged` `monitoring` namespace so far and this one runs under
  `restricted`; a Service `prometheus-o11y-compare` on 9090; the main
  Prometheus scrapes its `/metrics` through ServiceMonitor
  `o11y-compare/prometheus-o11y-compare` (label `release:
  kube-prometheus-stack`, which the main Prometheus's default
  `serviceMonitorSelector` needs), so the `prometheus_tsdb_*` values at
  W0 and W1 are on record.
- `otel-fanout`: [The fan-out collector](#the-fan-out-collector).
- SigNoz: no change but the collector's network policy; the ClickHouse
  UDF stays off, because the metric panels use PromQL, which SigNoz's
  query service evaluates without it (open fact 2). Its collector's traces pipeline
  runs `signozspanmetrics/delta` (ConfigMap `signoz-otel-collector`) and
  keeps doing so: those derived series are measured on their own row
  ([How disk is measured](#how-disk-is-measured)). ClickHouse 26.11 has
  `use_query_condition_cache` on by default (read live on 2026-12-04),
  which would let SigNoz skip non-matching granules on the bench's
  repeated runs. Task 4a turns it off for the ClickHouse user the query
  service connects as: user `admin` (`CLICKHOUSE_USER` of StatefulSet
  `signoz`, DSN `tcp://signoz-clickhouse:9000/?username=...`), whose
  profile is `default` (the chart writes `admin/profile: default`). The
  place is `clickhouse.profiles` in `platform/signoz/values.yaml`, empty
  today, which the chart merges over its `defaultProfiles` into the
  CHI's `configuration.profiles`:
  `default/use_query_condition_cache: "0"` and
  `default/use_query_condition_cache_for_top_k: "0"`. No ClickHouse
  restart: the operator's `configurationRestartPolicy` restarts only for
  `settings/*`, `zookeeper/*`, `files/config.d/*.xml` and the
  `profiles/default/background_*_pool_size` and `max_*_for_server`
  keys, and ClickHouse reloads `users.d` live. The `default` profile is
  also the pod's `default` user's, which `--disk` and the 4a check use;
  the collector connects as `admin` too, and the setting changes only
  reads. A new session sees the value at once; SigNoz's pooled
  connections pick it up when they reconnect, within the ClickHouse Go
  driver's `ConnMaxLifetime` (1 h), long before the first benchmark.
  Rejected: a DSN setting, which changes the `signoz` pod template and
  restarts the query service. Task 19 reverts it.
- Renovate: a `packageRule` in `.github/renovate.json5` for the three new
  charts (`opentelemetry-collector`, `loki`, `tempo`) and their images,
  `automerge: false` with the `no-automerge` label, so no update recreates
  a store during a soak. Task 19 removes it.

Grafana: three data sources in a ConfigMap in `monitoring` labelled
`grafana_datasource: "1"` (the chart's sidecar loads it without a
restart), from `platform/o11y-compare/resources/grafana-datasources.yaml`:
`o11y-loki`, `o11y-tempo` (trace-to-logs on `o11y-loki` by trace ID, no
service map) and `o11y-prom`, fixed uids. The data-source sidecar watches
only its own namespace, so the ConfigMap must be in `monitoring` (open
fact 3). Logs, Traces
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
  otlp_http/signoz: { endpoint: http://signoz-otel-collector.signoz.svc.cluster.local:4318 }
  otlp_http/loki: { logs_endpoint: http://loki.o11y-compare.svc:3100/otlp/v1/logs }
  otlp_http/tempo: { traces_endpoint: http://tempo.o11y-compare.svc:4318/v1/traces }
  otlp_http/prom: { metrics_endpoint: http://prometheus-o11y-compare.o11y-compare.svc:9090/api/v1/otlp/v1/metrics }
service:
  pipelines:
    traces: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlp_http/signoz, otlp_http/tempo] }
    logs: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlp_http/signoz, otlp_http/loki] }
    metrics: { receivers: [otlp], processors: [memory_limiter, batch], exporters: [otlp_http/signoz, otlp_http/prom] }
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

Exporter names are `otlp_http/<contender>`: collector 0.144 renamed
`otlphttp` to `otlp_http`, and chart 0.184 rewrites the old name
(`rewriteDeprecatedComponentNames`), so the values use the new one and the
counters carry `exporter="otlp_http/<contender>"`. Chart settings around
this block: `image.repository: otel/opentelemetry-collector-contrib`,
`command.name: otelcol-contrib`, every preset off, the chart's default
`jaeger`, `zipkin` and `prometheus` receivers and the `otlp` gRPC
protocol set to `null`, and `ports.<name>.enabled: false` for `otlp`,
`jaeger-compact`, `jaeger-thrift`, `jaeger-grpc` and `zipkin`, `metrics`
on for 8888.

Experiment B, in two steps. Task 15 removes `otlp_http/signoz`: the
pipelines become `traces: [otlp_http/tempo]`, `logs: [otlp_http/loki]`,
`metrics: [otlp_http/prom]`, each with `[memory_limiter, batch]`. Task 15a
adds a second traces pipeline on the same receiver, `traces/honeycomb`:
processors `[memory_limiter, batch, transform/honeycomb]`, exporter
`otlp_http/honeycomb` ([Honeycomb set-up](#honeycomb-set-up)). The filter
sits in its own pipeline so that Tempo keeps receiving the unfiltered
spans.

## Network policies

Namespace `o11y-compare` is enforced from the start: an
`enforce-default-deny` in `infrastructure/network-policies/90-enforcement.yaml`
(kubelet probes in, cluster DNS out), and allow-lists in
`platform/o11y-compare/resources/network-policy.yaml`, one per component:

| Component | In | Out |
| --- | --- | --- |
| `otel-fanout` | `homelab-dashboard` collector and web pods on 4318; main Prometheus on 8888 | `signoz-otel-collector` 4318, `loki` 3100, `tempo` 4318, `prometheus-o11y-compare` 9090; B: `world` 443 (task 15a), and the SigNoz rule stays, unused, until task 19 |
| `loki` | `otel-fanout` and Grafana on 3100 | none |
| `tempo` | `otel-fanout` on 4318, Grafana on 3200 | none |
| `prometheus-o11y-compare` | `otel-fanout`, Grafana and the main Prometheus on 9090 | none |
| `o11y-loadgen` | none | `homelab-dashboard-web` 8080 |
| `o11y-bench` | none | Grafana 3000, `signoz` (UI service) 8080 |

Matching rules in the existing files: egress to `otel-fanout:4318` for both
roles and ingress from `o11y-loadgen` on 8080 for the web role
(`infrastructure/network-policies/56-homelab-dashboard.yaml`); ingress
from `otel-fanout` on 4318 to `signoz-otel-collector` and from
`o11y-bench` on 8080 to the SigNoz UI
(`platform/signoz/resources/network-policy.yaml`). `monitoring` is
enforced in both directions (`90-enforcement.yaml`), and the `grafana`
policy in `infrastructure/network-policies/88-monitoring.yaml` allows
egress only to `kube-apiserver` 6443 and `world` 443, so two rules are
added there: Grafana egress to `o11y-compare` on `loki` 3100, `tempo`
3200 and `prometheus-o11y-compare` 9090, and Grafana ingress from
`o11y-bench` on 3000. The main Prometheus's egress (`toEntities:
cluster`) already covers scraping `otel-fanout:8888` and
`prometheus-o11y-compare:9090`. Honeycomb egress is `world` on 443, not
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

Configuration, from the Deployment's environment: `LOADGEN_TARGET` (the
URL above), `LOADGEN_INTERVAL_S` (5) and `LOADGEN_SEED` (a fixed integer
in the manifest), validated in [Inputs and validation](#inputs-and-validation).
It logs one JSON line per minute (requests, errors by status), never
retries, and exits 2 only on a bad configuration. It calls the
Service directly, so the public Gateway figures and the blackbox SLO do
not include it; the dashboard's own `homelab_dashboard_http_requests_total`
does, which no alert or public figure reads.

## Dashboards

`platform/o11y-compare/bench/queries.json` is experiment A's single source: each
entry has an `id`, a `panel` title, a `signal`, a `range` (`1h`, `24h`,
`72h`), and per contender (`grafana`, `signoz`) the query
body: for Grafana the data source uid and the PromQL, LogQL or TraceQL;
for SigNoz the `/api/v5/query_range` composite query (PromQL for metrics,
the builder for logs and traces). Experiment B's queries are in their own
file, `platform/o11y-compare/bench/queries-b.json` (`experiment: "b"`,
contenders `grafana` and `honeycomb`, [SLO dashboards](#slo-dashboards)):
`queries.json` and its validation keep A's fixed id set and contenders,
so A's committed dashboards and tests stay byte-identical. Metric names differ after each OTLP
translation (histogram suffixes, open fact 4); each body uses its
contender's name, and the agreeing counts (Requirement 4.3) prove the
panels mean the same thing.

| Id | Panel (experiment A) | Signal | Range |
| --- | --- | --- | --- |
| M1 | Web requests per second by status code | metrics | 24h |
| M2 | Web p95 duration | metrics | 24h |
| M3 | Collector block duration p95 by block | metrics | 72h |
| L1 | Log records per minute by severity | logs | 24h |
| L2 | Last 100 records with severity WARN or higher, or `status` 400 or more | logs | 24h |
| L3 | Records whose body contains `push` | logs | 72h |
| L4 | Request records with `path=/snapshot.json`, count by `status` | logs | 72h |
| T1 | Spans per minute by service | traces | 24h |
| T2 | p95 span duration by span name | traces | 24h |
| T3 | `collect.block` spans with `app.block=security` over 500 ms, newest 20 | traces | 72h |
| T4 | `prometheus.query` count and mean duration by `app.figure` | traces | 72h |
| T5 | One trace by ID (benchmark only, no panel) | traces | 72h |

L2 always has rows: the generator's `/does-not-exist` requests write a
`request` record with `status` 404 every 100 s or so. T5's trace ID is
the one of the first `collect.cycle` span at or after `W0`, which the
bench reads from Tempo before the rounds and uses for every contender.
Every SigNoz log body filters `scope_name = 'homelab-dashboard'` (the
OTLP path): Vector's copy of the same stdout lines has scope `vector`,
and without the filter SigNoz would count each record twice
(Requirement 4.3). `tests/test_o11y_compare.py` fails on a SigNoz log
body without that filter.

L4 filters on a structured field (Loki structured metadata, a ClickHouse
map column); T3 and T4 filter and group on span attributes, T4 on the
widest one (`app.figure`, one value per dashboard figure, tens of
values): the wide-event cases.

Grafana: `platform/o11y-compare/grafana/o11y-compare-a.json`, uid
`o11y-compare-a`, in a ConfigMap in `monitoring` labelled
`grafana_dashboard: "1"`. It lands in the default folder: the chart's
sidecar sets no `folderAnnotation`, and this spec does not change it. SigNoz:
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
| SigNoz, traces | the experiment's rows of `signoz_index_v3`, the only table the exporter writes one row per span (open fact 5; `signoz_spans` exists but exporter v0.166 no longer writes it), of `signoz_error_index_v2` (one row per exception event, if any) and of `traces_v3_resource`, copied into scratch tables ([below](#clickhouse-scratch-copies)); plus, as the full footprint, `sum(bytes_on_disk)` of all active parts of `signoz_traces` minus the baseline recorded before go-live | spans in `signoz_index_v3` with the experiment's `serviceName`, in the window |
| SigNoz, logs | the experiment's rows of `signoz_logs.logs_v2` (`scope_name = 'homelab-dashboard'`, the OTLP path; Vector's copy has scope `vector`) and their `logs_v2_resource` rows, in scratch tables | those rows |
| SigNoz, metrics (bridged) | the experiment's rows of `signoz_metrics.samples_v4` and `time_series_v4` (`resource_attrs['service.name']` of the experiment), without the metric names `signozspanmetrics` emits (`metric_name LIKE 'signoz\_%'`, open fact 5), in scratch tables | metric points: `otelcol_exporter_sent_metric_points_total{exporter="otlp_http/signoz"}` increase over the window; `samples_v4` rows in their own column |
| SigNoz, span metrics (derived, no counterpart) | the same tables, those metric names only, in their own scratch tables; on its own row of the report, in A | `samples_v4` rows only, no per-item figure |
| SigNoz, metrics, full footprint | all of `signoz_metrics` minus the baseline; includes the derived series, and says so | metric points sent to SigNoz; `samples_v4` rows, both kinds, in their own column |
| Loki | `kubelet_volume_stats_used_bytes` of its PVC at W1, minus the value at W0 (WAL in memory, so this is chunks, index and compactor files) | `sum(count_over_time({service_name=~"homelab-dashboard-.+"}[<window>]))` |
| Tempo | the same volume difference on its PVC (backend blocks only: the live-store WAL and local blocks are in memory, and the metrics generator is off) | spans: TraceQL metrics `{resource.service.name=~"homelab-dashboard-.+"} \| count_over_time()` summed over the window (read from the backend blocks, open fact 1) |
| Prometheus `o11y-compare` | `prometheus_tsdb_storage_blocks_bytes` at W1 minus at W0; WAL and head chunks (`prometheus_tsdb_wal_storage_size_bytes`, `prometheus_tsdb_head_chunks_storage_size_bytes`) apart | metric points: `otelcol_exporter_sent_metric_points_total{exporter="otlp_http/prom"}` increase over the window; `prometheus_tsdb_head_samples_appended_total` increase in its own column |
| Honeycomb (B) | not visible (vendor storage) | `otelcol_exporter_sent_spans{exporter="otlp_http/honeycomb"}` |

The volume difference works because each store's volume holds only that
store's persisted data, each span or record once, and nothing expires
before `W1` ([Retention](#components-in-o11y-compare)). Loki and Tempo
compact as they go; a difference over 72 hours or more holds the
compacted size of the early data and the fresher blocks of the last
hours, as a running install would.

### ClickHouse scratch copies

Only the scratch copies give per-service bytes: SigNoz's tables mix every
service (and, for logs, every namespace, Tetragon included), and their
size is a total. For each table:

```sql
CREATE DATABASE IF NOT EXISTS o11y_bench;
-- The source's engine without `Replicated` (MergeTree, or ReplacingMergeTree
-- for the *_resource and time_series_v4 tables) and the source's table
-- SETTINGS. At 26.11, `AS <table>` with a MergeTree engine copies the
-- columns, codecs, skip indexes, projections and the PARTITION BY, ORDER BY
-- and PRIMARY KEY clauses; not TTL, not SETTINGS (open fact 5). Never
-- `AS <table>` alone: that copies the Replicated engine and its ZooKeeper
-- path.
CREATE TABLE o11y_bench.logs_v2 AS signoz_logs.logs_v2
  ENGINE = MergeTree
  SETTINGS index_granularity = 8192, object_serialization_version = 'v3',
    object_shared_data_serialization_version = 'advanced';
INSERT INTO o11y_bench.logs_v2 SELECT * FROM signoz_logs.logs_v2
  WHERE scope_name = 'homelab-dashboard' AND <window on timestamp>
  SETTINGS max_memory_usage = 1000000000;
OPTIMIZE TABLE o11y_bench.logs_v2 FINAL;
SELECT sum(bytes_on_disk), sum(rows) FROM system.parts
  WHERE database = 'o11y_bench' AND table = 'logs_v2' AND active;
```

These are writes to the live ClickHouse, which has a stuck replication
queue (#2153) and a volume near 80%: `--disk` refuses to run outside
Monday to Friday 08:00-19:00Z (exit 2, the time it may start) and when
the ClickHouse volume is 80% used or more (exit 2, the figure). The
copies are plain MergeTree, outside the replication queue, and a few
tens of MB. `--disk` reaches ClickHouse as
[SigNozVolumeNearlyFull](../../../docs/runbooks/alerts/SigNozVolumeNearlyFull.md)
does: `kubectl -n signoz exec chi-signoz-clickhouse-cluster-0-0-0 -c
clickhouse -- clickhouse-client`, as the pod's default user, the SQL on
stdin, bounded by `--request-timeout` and `max_execution_time`; no user
switch and no filesystem search inside the pod.

`OPTIMIZE ... FINAL` merges the copy fully, so these figures are
ClickHouse's best case; the full-footprint lines (traces, metrics) show the
live, partly merged state and the auxiliary tables (attribute keys,
summaries, the 5m and 30m rollups). The full footprint covers all the
experiment data held, not the window: it is divided by all the
experiment's items in those tables at measurement time, and that
per-item figure times the window's items is the window's full footprint.
The report gives both. The full-footprint lines also list
`signoz_meter`, the growth of `signoz_metrics.metadata` and the growth of
the `signoz_metadata` database (written by the collector's
`metadataexporter` for every signal) apart, each marked as shared with
every other source. The
measurement drops `o11y_bench` at its start (if a previous run left it)
and at its end. The baseline of `signoz_traces` and `signoz_metrics`
(their bytes and rows before any experiment data: 1.8 KiB and about
173 KiB on 2026-12-04, drifting by a few KiB a day) is recorded in the
pull request of task 4 and passed to the script as `--baseline`.

A database total is valid only while the experiment's services are its
only sources (Requirement 5.2). `--disk` counts the distinct
`serviceName` values in `signoz_traces.signoz_index_v3` and the distinct
resource `service.name` values in `signoz_metrics.time_series_v4`, all
time, leaving out the series of the derived metric names
(`metric_name LIKE 'signoz\_%'`, open fact 5).
Any value other than `homelab-dashboard-collector` and
`homelab-dashboard-web`, an empty `service.name` included, marks that
database's full-footprint line `invalid` in `disk.json`, with the extra
names; the per-service lines are unaffected.

Per-item bytes (bytes divided by items) are the headline when counts
differ by more than 1% (Requirement 2.4): they do not depend on a gap.
For metrics every contender divides by the same item, the points
`otel-fanout` sent it: each store expands a histogram point into its own
rows (Prometheus one sample per bucket plus `_sum` and `_count`, SigNoz
its own `samples_v4` layout), so store-native sample counts differ by
construction and stay in their own column.

## How query time is measured

`platform/o11y-compare/bench/bench.py`, run as a Job from the suspended
CronJob `o11y-compare/o11y-bench`
(`kubectl -n o11y-compare create job --from=cronjob/o11y-bench o11y-bench-<utc>`):

- Grafana: `POST http://kube-prometheus-stack-grafana.monitoring.svc/api/ds/query`
  with the data source uid, the query and the window, bearer token of the
  Grafana service account `o11y-bench` (Viewer).
- SigNoz: `POST http://signoz.signoz.svc:8080/api/v5/query_range`, header
  `SIGNOZ-API-KEY`: the key of a SigNoz service account `o11y-bench`
  with role `signoz-viewer` (at v0.153 API keys belong to service
  accounts; the route accepts the admin, editor and viewer roles).
- Both tokens: Secret `o11y-compare/o11y-bench` (keys `grafana-token`,
  `signoz-api-key`) from `platform/secrets/o11y-bench.sops.yaml`.
- Order: for each query, one warm-up run per contender, then 20 rounds,
  each round running the contenders in alternating order, 2 s apart.
  Wall time from request sent to body read, in milliseconds.
- Each run records the HTTP status, the bytes returned and the number of
  rows or series; a 200 with an error body counts as an error.
- Every query uses the same absolute `[start, end)` for all its runs, so
  the data does not move under the benchmark.
- No results cache answers a run (Requirement 6.3): Loki runs with
  `cache_results: false`, every SigNoz body sets the query service's
  no-cache flag, the top-level `"noCache": true` of the v5
  `QueryRangeRequest` (next to `schemaVersion`, `start`, `end`,
  `requestType` and `compositeQuery`; open fact 2), Prometheus and Tempo
  have no results cache, Grafana's data-source query caching is an
  Enterprise feature and off here. ClickHouse's query cache is off by
  default (`use_query_cache = 0`), but its query condition cache is on
  by default at 26.11 (`use_query_condition_cache = 1` and
  `use_query_condition_cache_for_top_k = 1`, read live on 2026-12-04):
  task 4a turns both off for SigNoz's query user before task 5. No other
  default-on cache at 26.11.9 answers a repeated query (open fact 2): the
  columns, page and uncompressed caches are off for queries
  (`use_columns_cache`, `use_page_cache_for_local_disks`,
  `use_uncompressed_cache` all 0); the mark, index mark, primary index,
  text index and statistics caches only hold file contents and
  metadata, like the OS page cache, which warms every store alike and
  which the warm-up run absorbs. `bench.json` records `cache: off` and
  the value of `getSetting('use_query_condition_cache')` read live as
  the `default` profile's user (SigNoz's `admin` has the same profile).
  No cached pass is run: repeated hits on one dashboard are not the
  question.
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
6. The window lies in a complete period (the rule of measurement step
   1), ingestion was never refused (`otelcol_exporter_send_failed_*` 0),
   and every restart of a pipeline component in the window is listed with
   its reason.
7. The operator's own check (his answer, verbatim in substance).

## Measurement procedure, experiment A

One agent session, in this order. Every number comes from
`scripts/o11y-compare-measure.py` (standard library, runs on the
operator's Mac with `KUBECONFIG`, calls `kubectl` with
`--request-timeout`; refuses an `--out` that git could commit, so no
result reaches git by mistake). `docs/runbooks/o11y-compare.md`
holds the same steps with their commands. The results directory is
passed as `--out`; it is git-ignored, which the script accepts.

Soak: at least 72 hours of complete data before step 3, counted from
the later of tasks 5 and 6 going live, and at most 13 days after go-live
(Retention). The session starts with step 1 and stops there if the soak
is not over.

1. `--check`: lists every contender and signal with its first and last
   data point, the sent and failed counters, the complete periods and,
   in A, `suggested_window`. A complete period has, for every contender
   and signal, zero failed sends for its exporter and, for logs and
   traces, the store's item count over the period (the Items column of
   [How disk is measured](#how-disk-is-measured)) within 1% of its
   exporter's `otelcol_exporter_sent_log_records` or
   `otelcol_exporter_sent_spans` increase over the same period;
   for metrics, zero failed sends (both metric stores persist before they
   acknowledge). Restarts and recreations of `otel-fanout`, `loki`,
   `tempo`, `prometheus-o11y-compare`, `signoz-otel-collector` and
   `chi-signoz-clickhouse-cluster-0-0-0` are listed in `check.json` with
   their reason (`kube_pod_container_status_last_terminated_reason`,
   `kube_pod_start_time` from the main Prometheus) and in the report;
   they do not end the period: Renovate (kube-prometheus-stack about
   daily, SigNoz weekly) and tuppr restart them without losing data, and
   a loss shows in the counts. A loss inside `otel-fanout` reaches every
   contender alike and is already in the counts. In A, `W0` is the start
   of the first complete period of at least 72 h, rounded up to the
   hour, and `W1` = `W0` + 72 h; `--check` prints this pair as
   `suggested_window`. Expected: a complete period of at least 72 h.
   Otherwise: pause (`warning`) with the hour it will be reached, and
   stop.
2. Read and record the settings that must be unchanged: SigNoz retention
   through its API, compared with the values task 1 recorded (logs 15 d,
   traces 15 d, metrics 30 d on 2026-12-04), and the absence of alert
   rules and channels in SigNoz and Grafana. A difference stops the run
   and is reported.
3. `--disk --window <W0>/<W1> --go-live-a <t> --baseline <file>`: the
   table of [How disk is measured](#how-disk-is-measured), with the
   SigNoz baseline from task 4. Writes `disk.json`. Weekday
   08:00-19:00Z only ([scratch copies](#clickhouse-scratch-copies)); if
   the session reaches it outside that time, it pauses (`warning`) with
   the time it resumes.
4. `--bench --window <W0>/<W1>`: creates the benchmark Job, waits for it
   (bounded: 60 min), reads its log, records node and node CPU use, writes
   `bench.json`. About 12 queries x 2 contenders x 21 runs x 2 s: 20 minutes.
5. `--works`: the counts, restarts and failures of the checklist, and the
   panel query results; writes `works.json`. Items 2, 3 and 7 of the
   checklist are the operator's.
6. Pause: `send_message` with severity `warning` to the orchestrator: the
   operator-check list below, the headline numbers so far, and the
   question "Anything wrong or missing on these dashboards?".
7. After the answer: apply his feedback (a dashboard fix is a pull
   request through `scripts/pr-merge.sh`, in the weekday window, then
   steps 4 and 5 again for the queries it changes; if that falls after
   the 13-day bound, the changed queries are measured on the latest
   complete 72 h window instead, and the report gives that window next to
   the original one), then write
   `report-a.md` in the results directory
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

Starts only after the operator's go on report A (Requirement 10), given
on 2026-12-21: the Grafana stack (logs, metrics, traces) against
Honeycomb (traces only, free plan). SigNoz is out of B and not repaired
for it: ClickHouse has been in CrashLoopBackOff since about 10:30Z that
day. The operator signed up to Honeycomb on 2026-12-22 and checks B's
dashboards on 2026-12-23, after the fault window (Requirement 11.10).

### Honeycomb set-up

On 2026-12-24 (task 13, asked in chat at 08:00Z, earlier if he offers),
the operator creates a free Honeycomb account in the EU region
(`ui.eu1.honeycomb.io`), with no payment card, an environment
`homelab-o11y`, an ingest key with "Can create services/datasets" on,
and a configuration key with "Queries and columns" and "Public Boards"
only, so that it cannot create a trigger (Requirement 8.1). For the
measurement he may also create a team Management API key with the
"Model Context Protocol" and "Environments" read scopes only, for
Honeycomb MCP ([open fact 3](#open-facts-of-experiment-b-checked-in-task-12)).
These are owner actions, asked in chat with these exact steps. He puts
the keys in his local secrets file (the plaintext working copy of
[docs/secrets.md](../../../docs/secrets.md)) as `HONEYCOMB_INGEST_KEY`,
`HONEYCOMB_CONFIG_KEY` and `HONEYCOMB_MCP_KEY` (`<key id>:<secret>`),
never in chat. The merge step of task 15a seals them from there, checks
their presence without printing them, and adds the generator and
rotation lines before that pull request merges:

- The ingest key goes to `platform/secrets/o11y-honeycomb.sops.yaml`
  (key `ingest-key`, Secret `o11y-compare/honeycomb`, listed in
  `platform/secrets/secret-generator.yaml`), read by `otel-fanout` as
  env `HONEYCOMB_INGEST_KEY` and sent as the header `x-honeycomb-team`.
- The configuration key goes to
  `platform/secrets/o11y-honeycomb-config.sops.yaml` (key `config-key`),
  which no Secret generator lists: only `scripts/o11y-honeycomb-board.py`
  reads it, on the Mac, through `scripts/lib/sops-age.sh`; it never
  reaches the cluster.
- The MCP key, if he creates one, goes to
  `platform/secrets/o11y-honeycomb-mcp.sops.yaml` (key `mcp-key`), also
  outside every generator: only the measuring session's Honeycomb MCP
  connection reads it, on the Mac, the same way. No script reads it: the
  session passes what MCP returns to `scripts/o11y-compare-measure.py` as
  the `--honeycomb-*` files.
- Each file gets a line in `ci/secret-rotation.tsv`.
- Only the ingest file has a `.example` template and a seal-script map
  line, sealed with `scripts/seal-secrets-from-env.sh`. They land in
  task 15a's pull request with the sealed file and its generator line:
  `scripts/secrets-check.sh` fails on a template that no generator lists
  and on a listed file that is missing. The configuration and MCP files
  have no committed template; the merge step writes each as a Secret on
  the Mac and seals it in place with `task secrets:seal`.

Exporter `otlp_http/honeycomb`: endpoint `https://api.eu1.honeycomb.io`,
dataset from the service name, its own queue and retries. Processor
`transform/honeycomb`, the last one before that exporter, keeps only
allow-listed keys with OTTL, in every place a key can hide:

```yaml
transform/honeycomb:
  error_mode: propagate # a failing statement drops the batch, never sends it unfiltered
  trace_statements:
    - context: resource
      statements: ['keep_keys(resource.attributes, [<resource allow-list>])']
    - context: scope
      statements: ['keep_keys(scope.attributes, [])']
    - context: span
      statements:
        - 'keep_keys(span.attributes, [<span allow-list>])'
        - 'set(span.status.message, "")'
    - context: spanevent
      statements: ['keep_keys(spanevent.attributes, [])']
```

Paths carry their context's prefix at collector 0.166.0. The processor
runs after `batch`, so a failing statement drops that batch for
Honeycomb only: Tempo keeps its copy, the SDK sees no error, and the gap
shows in `--check` ([open fact 5](#open-facts-of-experiment-b-checked-in-task-12)).

`app.error` stays on the allow-list: it holds Go error strings from the
collector role's own outbound calls (the in-cluster Prometheus and the
GitHub API), which name those services and paths, never a visitor's
request. The span status message is cleared anyway, so no error text
reaches Honeycomb outside an allow-listed key.

The two lists come from `dashboard/internal/telemetry/allowed-keys.json`:
`scripts/o11y-dashboards-render.py` writes them into a generated values
file, `platform/o11y-compare/values-otel-fanout-honeycomb.yaml`, the
chart's second value file, which holds only this processor. Span links
carry no attributes here. `keep_keys`, not the `redaction` processor: it
works on resource and event attributes too, and fails closed. `tests/test_o11y_compare.py` fails if the Honeycomb
pipeline lacks the processor or has another processor after it, if
`error_mode` is not `propagate`, if the `scope` statement or the
`status.message` statement is missing, if a list differs from
`allowed-keys.json`, or if `allowed-keys.json` holds any key in
`FORBIDDEN` (`client.address`, `client.port`, `source.address`,
`network.peer.address`, `user_agent.original`, `url.full`, `url.query`,
`http.request.header.*`, `enduser.*`, `user.*`, `session.id`).

Volume: about 70,000 spans a day is 2.1 M a month, about 10% of the free
plan's 20 M events (one event per span; metrics would count against a
separate 100 M data points). The plan keeps events 60 days and has no
SLO feature (SLOs start on the Pro plan), two triggers (none used),
BubbleUp and Honeycomb MCP; the Query Data API is Enterprise only. Over
the monthly limit Honeycomb notifies, then throttles after a second
month; with no card there is nothing to bill. What the whole homelab would send is the
[Events per month](#events-per-month) estimate.

### SLO dashboards

Two objectives of the web role, both 99.5% over the dashboard's time
range (no recording rules, which Honeycomb lacks):

- Availability: requests not answered 5xx, out of all requests.
- Latency: requests answered within 100 ms (`le="0.1"`, the largest
  bucket of `homelab_dashboard_http_request_duration_seconds`), out of all
  requests.

Panels S1-S6 of `queries-b.json`, the same on each contender: the two
SLIs over the range, the error budget left at 99.5%, the burn rate over
1 h and 6 h, bad requests per minute. Grafana computes them from the
metrics in the `o11y-compare` Prometheus (the standard way there),
Honeycomb from the `http.request` spans of dataset
`homelab-dashboard-web`. Grafana `O11y compare / SLO` (uid
`o11y-compare-slo`, a ConfigMap in `monitoring` like A's dashboard);
Honeycomb board `O11y compare / SLO` with one saved query per panel
(calculated fields `sli_available` and `sli_fast`), created by
`scripts/o11y-honeycomb-board.py` from the `honeycomb` bodies of
`queries-b.json`, once the configuration key exists (2026-12-24).
`--slo` also computes Grafana's SLIs from Tempo's spans, so the
agreement (Requirement 11.3) can be read against the same source as
well as against the metrics.

### The fault

`DASHBOARD_FAULT` on the web Deployment, format
`fr-light@<start RFC 3339>/<end RFC 3339>`. Inside the window, a request
that is synthetic and has `app.lang=fr` and `app.theme=light` waits
1.5 s, and three in ten of them (a counter, deterministic) answer 500.
About 7.5% of the generator's requests (`/fr/` 25% x `light` 30%, one
every 67 s) match. The HTTPRoute removes `X-Homelab-Synthetic` from
every request through the Gateway, so only `o11y-loadgen`, which calls the
Service directly, can opt in. Visitors and the blackbox probes never send the
synthetic header, so the public SLO and the household never see the
fault (Requirement 8.4).

Nothing in the telemetry marks a faulty request (Requirement 11.5): no
attribute, no metric, no log line on the request path. A fault label
would rank first in every tool's comparison and the hunt would find the
label, not the cause. At start the web role logs one INFO record
`fault switch configured` with the window's `start` and `end` only, not
the matcher. The ground truth for the report is the `DASHBOARD_FAULT`
value and the matcher's Go tests.

Timing (operator, 2026-12-22). The Honeycomb keys came early and the
export went live on 2026-12-22 09:56Z, so the fault runs the next
morning and the operator checks that afternoon:
`DASHBOARD_FAULT=fr-light@2026-12-23T07:00:00Z/2026-12-23T13:00:00Z`,
set by a pull request merged the evening before, so no later merge
starts or stops it. Honeycomb gets 21 h of normal traffic before the
fault instead of about 48 h. This replaces the earlier plan (2026-12-24
10:00-16:00Z, after a signup that day).

- Task 15 went live on 2026-12-22 08:04Z, task 15a on 2026-12-22 09:56Z.
- B's measurement window is `W0` = task 15's go-live rounded up to the
  hour, `W1` = `W0` + 72 h: 2026-12-22 09:00Z to 2026-12-25 09:00Z, with
  the fault window and the hunt range inside it.
- `--window` for B exits 2 unless it contains the whole fault window,
  which the script reads from the live `DASHBOARD_FAULT` of Deployment
  `homelab-dashboard-web`.

Fallbacks:

- Task 15 not live by 2026-12-23 21:00Z: the fault window moves to
  10:00-16:00Z of the first weekday after both task 15's go-live day and
  Honeycomb's go-live day (in task 15's pull request if it has not
  merged, else in a follow-up), and the orchestrator tells the operator
  that his check on the 24th will not show the fault.
- Task 15a not live by 2026-12-24 09:45Z: a follow-up pull request moves
  the fault window to the first whole hour at least 1 h after
  Honeycomb's go-live, 6 h long, if it then ends by 19:00Z that day;
  otherwise to `2026-12-28T10:00:00Z/2026-12-28T16:00:00Z`. If the moved
  window ends after `W1`, B's `W0` becomes the go-live of the follow-up,
  which restarts the web role.
- The free plan needs a card or a paid feature: Honeycomb leaves B
  (Requirement 11.2), task 15a does not merge, and B runs on the Grafana
  stack alone, with the report saying why. The fault window stays, and
  `H0` is the fault day's 00:00Z.

### The hunt

Started from the symptom only: "the SLO dashboard shows bad requests on
<fault day>; find what they have in common". The hunt range is
`[H0, fault end + 1 h)`, where `H0` is the first whole hour with
Honeycomb spans or the fault start, whichever is later (so the bad
requests are the fault day's, not two days of visitor traffic); both
contenders use the same range, 2026-12-23 07:00Z to 14:00Z. Bad requests are the SLO's bad events:
`http.request` spans (or request records) answered 5xx or slower than
100 ms. The measuring session knows the fault from this spec, so the
protocol is mechanical: the same fixed steps and stopping rule give the
same query count whoever runs them, and the session reads only the
contenders' query APIs during the hunt.

- Grafana stack: the SLO dashboard; then Tempo's TraceQL `compare()`
  (what Traces Drilldown's Comparison tab runs) with the bad requests as
  the selection and all `http.request` spans as the baseline; then Loki
  for the request records of `homelab-dashboard-web` filtered by their
  structured fields, `status >= 500` or `duration_ms > 100`, newest 20.
  These are the same requests as the bad spans, so no trace ID has to
  cross from one query to the next. Logs and metrics may be used: the
  stack has all three.
- Honeycomb: BubbleUp on the bad requests in the latency SLI query's
  heatmap. With the MCP key, the session runs it through MCP
  (`run_query` for the heatmap over the hunt range, then `run_bubbleup`
  on the bad requests, [open fact 3](#open-facts-of-experiment-b-checked-in-task-12));
  otherwise the operator runs BubbleUp during his check, with three
  written steps, and reports what it showed.

The group-by walk, the fallback for a contender whose comparison does
not find the cause:

1. Candidates: the string and boolean attributes of the `http.request`
   allow-list, plus `http.response.status_code` (a category here), in
   alphabetical order; never the numeric ones (`*_ms`, `*_bytes`, `*_s`,
   counts), where a group-by is meaningless. Resource attributes are not
   candidates: the web role is one pod, so they have one value.
2. Level 1: for each candidate in order, one query groups the bad spans
   by it and one groups all `http.request` spans by it. The first
   candidate with a value that covers 90% or more of the bad spans and
   under 50% of all spans is fixed to that value. The 50% bound skips
   values that are simply common (`GET`, `app.synthetic=true`), which a
   baseline comparison would skip too.
3. Next level: the same within the values fixed so far (both the bad
   spans and the baseline filtered by them), skipping the attributes
   already fixed.
4. Stop when a full pass fixes nothing, or after 3 levels.

"Found", for every contender: `app.lang=fr` and `app.theme=light` are
both named, among the top 5 attributes of `compare()` or BubbleUp ranked
by the difference between selection and baseline, or by the walk's fixed
values. Recorded per contender: each query, the attributes it named,
the number of queries until "found" (or "not found" at the stop), the
sum of their response times.

### Alerts as span queries

The homelab's `SLOErrorBudgetBurnFast`
(`platform/kube-prometheus-stack/routes/slo.yaml`) is true when the
error ratio is over 14.4 x 0.5% = 7.2% in both the 1 h and the 5 m
window, or over 6 x 0.5% = 3% in both the 6 h and the 30 m window. B
writes the same pairs for each SLI of [SLO dashboards](#slo-dashboards)
as entries A1-A8 of `queries-b.json`, and creates no rule, trigger or
channel anywhere (Requirement 8.1):

| Ids | SLI | Pairs | Grafana body | Honeycomb body |
| --- | --- | --- | --- | --- |
| A1, A2 | availability | fast, slow | PromQL on `o11y-prom` (the metrics) | none: Honeycomb has no metrics in B |
| A3, A4 | latency | fast, slow | PromQL on `o11y-prom` | none |
| A5, A6 | availability | fast, slow | TraceQL metrics on `o11y-tempo` (the spans) | one trigger-shaped query per window |
| A7, A8 | latency | fast, slow | TraceQL metrics on `o11y-tempo` | one trigger-shaped query per window |

A trigger-shaped query is what a Honeycomb trigger would run: dataset
`homelab-dashboard-web`, `name = http.request`, `AVG(sli_available)` or
`AVG(sli_fast)` over a time range equal to the window, true below
1 - 0.072 = 0.928 (fast pair) or 1 - 0.03 = 0.97 (slow pair). Eight in
all, saved on the board by `scripts/o11y-honeycomb-board.py`.

Expected outcomes with [The fault](#the-fault). It matches 7.5% of the
generator's requests (54 an hour at one request every 5 s), all slow and
three in ten 500. Blackbox probes and visitors stay in the denominator:
855 web requests in the hour of 2026-12-10 12:00Z against the
generator's 720. So the bad share in the fault window is at most 2.25%
(about 1.9% with that traffic) for availability and at most 7.5% (about
6.3%) for latency, against 7.2% for the fast pair and 3% for the slow
pair:

| Ids | Pair | Expected over the hunt range |
| --- | --- | --- |
| A1, A5 | availability, fast | never true: 2.25% at most is under 7.2% |
| A2, A6 | availability, slow | never true: 2.25% at most is under 3% |
| A3, A7 | latency, fast | not true, unless other traffic stays under 30 requests an hour (about 6.3% against 7.2%) |
| A4, A8 | latency, slow | true from 09:25-09:55Z (the 6 h window crosses 3% after 2.4 h of fault at 7.5%, 2.9 h at 6.3%) to about 13:15Z (the 30 m window drops under 3%) |

Honeycomb's trigger-shaped rows over the windows ending at the fault end
read the same way: below their threshold for A8's two windows; A7's 5 m
window (about 5 matching requests in 70) can dip under 0.928 by chance.
`first_true: null` for six entries is this expected result, not a
failure of alerts as span queries. A true minute outside these
expectations is a finding: real failures or slow visitor requests.

`--alerts --range <hunt range>` evaluates the Grafana bodies at 60 s
steps. An entry is true at a minute when both its windows are over the
threshold; the rule's `for: 2m` is left out, so "first true" is the
condition's first minute. Per entry, `alerts.json` gives the first true,
the last true and the minutes true inside and outside the fault window.
The long windows reach before `H0`: Grafana has that data, Honeycomb has
none before `H0`, so Honeycomb's windows cover less than their length
until `H0` + 6 h, and the report says so. Triggers only run over the
last `time_range` ([open fact 8](#open-facts-of-experiment-b-checked-in-task-12)),
so with the MCP key the session reads per-minute `COUNT`,
`SUM(sli_available)` and `SUM(sli_fast)` over the hunt range through MCP
`run_query` and computes each window's `AVG` itself, and runs each of
the eight saved queries once with `end_time` at the fault end as a
check. Without it, the operator reads each at his check, over the
window ending at the fault end, and says whether it is over its
threshold.

### Events per month

`--events` estimates what the whole homelab would send to Honeycomb in a
month, against the free plan's 20,000,000 events (Requirement 11.9).
Read-only, from the main Prometheus:

- Logs: `vector_component_sent_events_total` of Vector's two sinks
  (`signoz_pods`, `signoz_talos`) over the 7 complete days that end at
  `--until`, x 30 / 7, with the last of those days x 30 apart (the
  Tetragon trim runs in parallel). Tetragon apart:
  `vector_log_events_total{exported_namespace="tetragon"}`, which
  `pods_route` never drops. Not `vector_log_events_total` as a whole:
  it counts before `pods_route` drops ClickHouse's own lines (58.7 M of
  62 M on 2026-12-20). `--until` defaults to the start of the current UTC
  day. While SigNoz is down the session passes
  `--until 2026-12-21T00:00:00Z`: Vector's pod sink blocks when SigNoz
  does not answer, which stops Vector reading, so later days undercount
  (44 events/s at 15:40Z on 2026-12-21 against 602 a week before).
- Spans: `otelcol_exporter_sent_spans` of `otlp_http/tempo` over the
  last complete day, x 30. `homelab-dashboard` is the only traced
  service; the load generator's requests are included, and the report
  says so.
- Metrics: data points, which Honeycomb counts against a separate
  100,000,000 a month, from the main Prometheus by the formula of
  [open fact 4](#open-facts-of-experiment-b-checked-in-task-12): an upper
  bound (every sample, histogram buckets and recording rules included)
  and a lower bound (one point per histogram).
- Logs and spans against 20,000,000 events, with and without Tetragon,
  and the metric bounds against 100,000,000, in `events.json`.

### Measurement, experiment B

One agent session, as in A, with `scripts/o11y-compare-measure.py`
producing every number. Soak and window: `[W0, W1)` of
[The fault](#the-fault), 72 hours with the fault window inside it,
complete by step 1's rule, `W1` at most 13 days after B's go-live and at
most 59 days after A's go-live, else the Loki, Tempo and Prometheus disk
lines are `invalid` ([Retention](#components-in-o11y-compare)).

After the hunt range ends (2026-12-23 14:00Z):

1. `--check --go-live-a <t> --go-live-b <t>`: the Grafana stack's
   periods as in A. Honeycomb's completeness is kept apart: its period
   starts at its first sent hour (`honeycomb_periods`), its spans are
   `otelcol_exporter_sent_spans` of `otlp_http/honeycomb` against
   Tempo's span count over the same hours, and it never ends the Grafana
   stack's periods. Without this, the days before the signup would make
   every B period incomplete.
2. Settings: no alert rule, contact point or notification policy in
   Grafana for the experiment, no trigger in Honeycomb, and Honeycomb's
   dataset columns checked against `allowed-keys.json`, the two
   calculated fields and the columns Honeycomb adds to every span
   ([open fact 7](#open-facts-of-experiment-b-checked-in-task-12)). Any
   other column stops the run, the Honeycomb pipeline is turned off by a pull
   request, and the operator is told.
3. `--hunt --range <H0>/<fault end + 1 h>`: [The hunt](#the-hunt) for
   the Grafana stack, through the API server's service proxy to Tempo and
   Loki; Honeycomb's rows from `--honeycomb-hunt <file>`. Writes
   `hunt.json`.
4. `--slo --range <same>`: Grafana's SLIs from the metrics and from the
   spans, and the agreement within 0.1 point with Honeycomb's values from
   `--honeycomb-sli <file>`. Writes `slo.json`.
5. `--alerts --range <same>`: [Alerts as span queries](#alerts-as-span-queries),
   Honeycomb's rows from `--honeycomb-alerts <file>`. Writes
   `alerts.json`.
6. Pause: `send_message` with severity `warning` to the orchestrator: the
   B check list below, the hunt, SLO and alert figures so far, and the
   question "Anything wrong or missing on these dashboards?".

The Honeycomb files are written by the session through MCP when the
MCP key exists, otherwise from the operator's answer to step 6; steps
3 to 5 then run again with them (they only read).

From `W1` + 1 h, in the weekday time `--disk` allows:

7. `--disk --window <W0>/<W1>`: the Loki, Tempo and Prometheus lines as
   in A, and Honeycomb's events-sent row. No ClickHouse at all: no
   scratch copies, no full-footprint or shared lines, no volume guard, no
   `--baseline`.
8. `--bench --window <W0>/<W1>`: the Job with
   `BENCH_QUERIES=/app/queries-b.json`, Grafana only; no ClickHouse
   setting read. Honeycomb query times, with the MCP key: the session
   runs each S entry ten times through MCP `run_query` from the Mac and
   records the times on separate rows of the report, labelled "from the
   Mac through Honeycomb MCP, WAN and MCP server included, not comparable
   to the in-cluster figures"; without it, "not measurable on the free
   plan".
9. `--works --window <W0>/<W1>`: item 1 per Grafana signal and for
   Honeycomb's traces, the SLO dashboards (the operator's), the hunt's
   "found", the alert queries answered, item 7 (the operator's).
10. `--events --until <t>`: [Events per month](#events-per-month). Writes
    `events.json`.
11. After both the operator's answer and steps 7 to 10: apply his
    feedback as in A's step 7, write `report-b.md` in the results
    directory, and open the pull request that adds the figures to
    [Results](#results).
12. End with the report path and the question for task 19, the choice.

A's dashboards stay as they are and are not part of B's check. SigNoz's
`O11y compare / homelab-dashboard` keeps its experiment A data and gets
nothing new.

The operator-check list for B (filled with real URLs by the session).
Every SLO row shows, in the fault window, about one bad request a minute
(the matching synthetic requests: all slow, three in ten 500), and none
outside it, apart from real slow visitor requests.

| Name | Contender | URL | Shows | Login |
| --- | --- | --- | --- | --- |
| O11y compare / SLO | Grafana | `https://grafana.lilalala.com/d/o11y-compare-slo` | the two SLIs, budget left, burn 1 h and 6 h, bad requests per minute; the dip and the burn in the fault window | Keycloak (group `admins`, TOTP) |
| Traces Drilldown, Comparison tab, bad `http.request` spans in the hunt range | Grafana | `https://grafana.lilalala.com/a/grafana-exploretraces-app` | `app.lang=fr` and `app.theme=light` ranked at the top | Keycloak |
| Logs Drilldown, `service_name=homelab-dashboard-web`, `status >= 500` or `duration_ms > 100` | Grafana | `https://grafana.lilalala.com/a/grafana-lokiexplore-app` | the bad request records of the fault window, with `trace_id` links | Keycloak |
| O11y compare / SLO | Honeycomb | `https://ui.eu1.honeycomb.io/<team>/environments/homelab-o11y/board/<id>` | the board of the saved queries below | his Honeycomb account |
| Availability SLI | Honeycomb | the saved query's URL | `sli_available` over the range, the dip in the fault window | the same |
| Latency SLI | Honeycomb | the saved query's URL | `sli_fast` over the range, the dip in the fault window | the same |
| Error budget left | Honeycomb | the saved query's URL | the budget at 99.5%, lower after the fault window | the same |
| Burn rate 1 h | Honeycomb | the saved query's URL | a peak in the fault window; fixed 1 h buckets (`granularity` 3600), where Grafana's burn rate is a rolling window | the same |
| Burn rate 6 h | Honeycomb | the saved query's URL | a lower, longer peak; fixed 6 h buckets (`granularity` 21600), so the 07:00-13:00Z fault can split across two buckets and peak lower than Grafana's rolling 6 h: not a disagreement | the same |
| Bad requests per minute | Honeycomb | the saved query's URL | about one a minute in the window, near zero outside | the same |
| BubbleUp on the latency heatmap | Honeycomb | from the latency SLI query: Heatmap, select the slow band in the fault window, BubbleUp | `app.lang=fr` and `app.theme=light` at the top | the same |
| A5 availability fast, 1 h window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 1 h ending at the fault end, and whether it is below 0.928; set against Grafana's A5 in `alerts.json` | the same |
| A5 availability fast, 5 m window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 5 m ending at the fault end, and whether it is below 0.928; set against Grafana's A5 in `alerts.json` | the same |
| A6 availability slow, 6 h window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 6 h ending at the fault end, and whether it is below 0.97; set against Grafana's A6 in `alerts.json` | the same |
| A6 availability slow, 30 m window | Honeycomb | the saved query's URL | `AVG(sli_available)` over the 30 m ending at the fault end, and whether it is below 0.97; set against Grafana's A6 in `alerts.json` | the same |
| A7 latency fast, 1 h window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 1 h ending at the fault end, and whether it is below 0.928; set against Grafana's A7 in `alerts.json` | the same |
| A7 latency fast, 5 m window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 5 m ending at the fault end, and whether it is below 0.928; set against Grafana's A7 in `alerts.json` | the same |
| A8 latency slow, 6 h window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 6 h ending at the fault end, and whether it is below 0.97; set against Grafana's A8 in `alerts.json` | the same |
| A8 latency slow, 30 m window | Honeycomb | the saved query's URL | `AVG(sli_fast)` over the 30 m ending at the fault end, and whether it is below 0.97; set against Grafana's A8 in `alerts.json` | the same |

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
| Load generator configuration | a `LOADGEN_*` value out of its rule | no | exit 2; the pod crash-loops and `--check` reports the gap; CI's tests of the manifest's values catch it before merge | ERROR once |
| `--disk` outside its time or over 80% | weekend, night, volume at 80% or more (in B, the time only) | yes, later | exit 2 with the time or the figure; nothing written to ClickHouse | to stderr |
| SigNoz full footprint with another source | a service other than the two in `signoz_traces` or `signoz_metrics` | yes | that line `invalid` in `disk.json` with the extra names; the per-service lines stand | to stderr |
| `DASHBOARD_FAULT` parse (B) | not `fr-light@<start>/<end>`, end before start, window over 8 h | yes | fault off | ERROR once at start |
| Benchmark query | HTTP error, error body, 60 s timeout | yes | the run counts as an error; the query is `failed` in the report if more than 2 of 21 runs fail | one JSON line per run |
| Benchmark authentication | 401 or 403 | no | exit 2 naming the Secret key | ERROR line |
| `queries.json`, `queries-b.json` | duplicate id, missing body, unknown range | no | the Job exits 2 before any query; CI fails earlier | ERROR line |
| Measurement script, a `kubectl` call | timeout, non-zero exit | no for that step | exit 1 naming the step; files already written stay; a rerun is safe | to stderr |
| ClickHouse scratch copy | memory limit, timeout | no for that figure | that figure `error` in `disk.json`, the others still computed; `o11y_bench` dropped in a `finally` | to stderr |
| SigNoz dashboard import | login or API error | no | exit 1; dashboards already replaced stay, a rerun replaces the rest | to stderr |
| Honeycomb ingest (B) | 401 bad key, 429 | 401 no, 429 yes | its exporter fails or retries; Tempo, Loki and Prometheus unaffected | WARN by the collector |
| `--hunt`, `--slo`, `--alerts` Honeycomb file (B) | not given | yes | Honeycomb's rows `not given`, the Grafana figures still computed; a rerun with the file adds them | to stderr |
| A hunt, SLO or alert query (B) | HTTP error, timeout | no for that query | that query `error` in its JSON with the step; the others still run; exit 1 at the end | to stderr |
| `--events` counter (B) | a counter with no samples over its days | yes | that line `missing` with its range, the total marked partial | to stderr |
| Honeycomb MCP call (B), by the session | 401, 429, timeout | 401 no, 429 yes after the wait it names | that query `error` in the `--honeycomb-*` file, the others still run; a 401 stops the MCP rows, which then come from the operator's answer (the key never printed) | in the session's notes |
| Honeycomb board script | missing key, API error | no | exit 1 naming the step (`key` on a missing key, never printed); objects already replaced stay, a rerun replaces the rest | to stderr |

## Inputs and validation

| Input | Required | Rule | On failure |
| --- | --- | --- | --- |
| `X-Homelab-Synthetic` header | no | exactly `o11y-loadgen` sets `app.synthetic=true`; the HTTPRoute removes the header from requests through the Gateway | anything else: `false`; the value is never recorded |
| `theme` cookie | no | `light` or `dark` | anything else: `default` |
| Incoming `traceparent` on public requests | no | ignored | not applicable |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | no | absolute `http` or `https` URL | unset: telemetry off; invalid: off and ERROR |
| `OTEL_SDK_DISABLED` | no, default `false` | `true` or `false`, read by `dashboard/internal/telemetry`; `true` installs no-op providers and no exporter | anything else: `false`, ERROR once |
| `DASHBOARD_FAULT` (B) | no | `fr-light@<RFC 3339>/<RFC 3339>`, start before end, at most 8 h | off and ERROR |
| `queries.json` (A), `queries-b.json` (B) | yes | JSON; `experiment` `a` or `b`; unique `id`; `range` in `1h`, `24h`, `72h`; a body for every contender the experiment names (in B, a `honeycomb` body on every panel and on A5-A8, none elsewhere); Grafana bodies name one of the three uids | bench exits 2; CI test fails |
| Bench tokens | yes | non-empty Secret keys | exit 2 |
| `LOADGEN_TARGET` | yes | absolute `http` URL | exit 2, ERROR line |
| `LOADGEN_INTERVAL_S` | no, default 5 | integer, 1 to 60 | exit 2, ERROR line |
| `LOADGEN_SEED` | no, default the manifest's fixed integer | integer | exit 2, ERROR line |
| Measurement `--out` | yes | an existing directory that git could not commit: outside every git work tree, or inside one and git-ignored (`git -C <out> check-ignore -q .` exits 0) | exit 2 |
| Measurement `--window` | for `--disk`, `--bench`, `--works` | `<W0>/<W1>` in RFC 3339, whole hours, at least 72 h, `W1` at least 1 h ago and at most 13 days after that experiment's go-live, `[W0, W1)` inside a complete period `--check` reports; in B, contains the whole fault window read from the live `DASHBOARD_FAULT`; in B, `W1` more than 59 days after `--go-live-a` marks the Loki, Tempo and Prometheus lines `invalid` | exit 2 |
| Measurement `--range` | for `--hunt`, `--slo`, `--alerts` (B) | `<H0>/<H1>` in RFC 3339, whole hours, `H1` in the past, `[H0, H1)` after `--go-live-b` and containing the whole fault window | exit 2 |
| Measurement `--honeycomb-hunt`, `--honeycomb-sli`, `--honeycomb-alerts` | no | a JSON file the session writes from Honeycomb's API or the operator's answer | not given: Honeycomb's rows `not given`; not parseable: exit 2 |
| Honeycomb MCP key | no | `platform/secrets/o11y-honeycomb-mcp.sops.yaml` key `mcp-key`, `<key id>:<secret>`, read by the session's MCP connection through `scripts/lib/sops-age.sh`, never printed or in argv; no script reads it | absent: Honeycomb's rows come from the operator's files and its query times are "not measurable on the free plan" |
| Measurement `--until` | no, for `--events`; default the start of the current UTC day | RFC 3339 at 00:00Z, in the past | exit 2 |
| Measurement `--go-live-a` | yes | RFC 3339: the later of the syncs of tasks 5 and 6, from the Argo CD history | missing or not parseable: exit 2 |
| Measurement `--go-live-b` | in B | RFC 3339: the sync of task 15 (or of its follow-up, [The fault](#the-fault)) | missing or not parseable: exit 2 |
| Measurement `--baseline` | for `--disk` in A | JSON file with the `signoz_traces` and `signoz_metrics` bytes and rows from task 4's PR body | missing or not parseable: exit 2 |
| Time of `--disk` | yes | Monday to Friday, 08:00-19:00Z, and, in A, the ClickHouse volume under 80% used | exit 2 with the time it may start, or the figure |

## Invariants and who enforces them

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| Alertmanager is the only paging path | CI (`tests/test_o11y_compare.py`: the `o11y-compare` Prometheus has no `alerting` and no rule selector, the experiment adds no Grafana alerting provisioning, the collector config has no alerting exporter); the measurement's step 2 reads SigNoz and Grafana live | CI sees git; SigNoz alerts and Honeycomb triggers live only in their UIs |
| No volume or pod-runtime rule pages for the experiment | promtool cases in `tests/prometheus/` for the three exclusions; the broken-deploy pages stay, prevented by CI Kyverno over the rendered charts and a server dry run under `restricted` before each deploying merge | the rules are the only path to a page; a broken deploy should page, so it is prevented rather than silenced |
| No telemetry marks a faulty request | the matcher in `dashboard/internal/telemetry` sets no attribute; the Go allow-list test (no fault key on the list) | a label would be the hunt's answer |
| No user-identifying field | the web middleware (built by hand, no `otelhttp`), the Go allow-list test, the Honeycomb `transform/honeycomb` allow-list and its CI test; B's measurement lists Honeycomb's dataset columns and checks them against the allow-list | three layers: the code that creates the data, the test that proves it, the egress that does not trust either |
| Every contender gets the same data | `otel-fanout`: one receiver, one batch, then the exporters; the measurement's counts check | the collector is the only place that sees all of it |
| The experiment service never waits on telemetry | the SDK's async batch processors with bounded queues; the kill switch | the service is the one thing with an SLO |
| Tetragon, Vector's Tetragon pipeline, SigNoz logs retention unchanged | the task list touches none of them; the measurement's step 2 records the retention | no CI check can see a UI setting |
| Results never in git | `--out` refused where git could commit it | the results directory is local by rule; git-ignored paths are fine |

## Sizing

| Signal | Per day (estimate) | 30 days |
| --- | --- | --- |
| Spans | collector 1,440 cycles x about 35 spans = 50,000; web 2,900 + 17,280 requests = 20,000 | about 2 M spans; a few hundred MB raw, under 100 MB stored |
| Log records | about 20,000 (one per request, plus the collector's) | 600,000 |
| Metric series | about 300 (the bridged registries of both roles; SigNoz adds its derived span metrics) | at 30 s: about 26 M samples |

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
  validation (every SigNoz log body filters `scope_name =
  'homelab-dashboard'`, every SigNoz body sets the no-cache flag), the
  dashboard renders against the committed files, the benchmark's
  interleaving, percentiles and error accounting (against a local
  `http.server`), the measurement script with a fake `kubectl` and a
  fake clock (`--check` windows, the completeness rule and
  `suggested_window`, restarts listed without ending a period, the
  `--go-live-*` and `--baseline` inputs, `--out` refused in
  a tracked directory and accepted in a git-ignored one and outside any
  work tree, `--window` bounds and B's fault-window rule, `--disk`
  refused at the weekend, at night and at 80%, the full-footprint
  `invalid` marking, the disk arithmetic), the group-by walk on a fixed
  set of spans (stops, levels, "found"), the collector config checks
  (Honeycomb `scope` and `status.message` statements included, no
  remote write from Tempo, Loki `cache_results: false`), the load
  generator's mix from its seed and its configuration rules; in B,
  `--check` with Honeycomb starting late, `--hunt`, `--slo`, `--alerts`
  and `--events` against the same fakes.
- promtool: the three exclusions.
- CI render, kubeconform, Kyverno and kube-linter over
  `deploy/platform/o11y-compare/`; `o11y-loadgen` boots in the kind job
  (`ci/kind-workloads.txt`); `otel-fanout`, a chart source, is proven by
  `helm template`, Kyverno over the render and task 4's server dry run
  ([tasks.md, To settle at implementation](tasks.md#to-settle-at-implementation)).
- Live: `--check` after each deployment task, and the measurement itself.

## Open facts, checked in task 1

Read-only, from the chart sources, the product docs at the pinned
versions and the live cluster; the answers go into this design (in place)
before any manifest. Each question is followed by its answer, checked on
2026-12-04, and the design above is adjusted where an answer changed it.

1. The current `grafana-community/loki` and `grafana-community/tempo`
   charts run a single binary on a filesystem, ingest OTLP/HTTP and ship
   arm64 images; the exact Helm repository URL of each chart (for the
   AppProject's `sourceRepos`); and, at the pinned Tempo version, the
   key names of `flush_all_on_shutdown`, `local_blocks.flush_to_storage`,
   the two generator paths, `query_frontend.metrics.max_duration`,
   `query_backend_after` and `search.max_duration`, and whether a 72 h
   `count_over_time()`, a 24 h `quantile_over_time()` by span name and a
   `compare()` older than `query_backend_after` read the backend blocks
   with `flush_to_storage: false` (against a scratch Tempo, or from the
   docs and code at the tag); if not, how the generator's blocks are told
   apart from the ingester's ([Settings](#components-in-o11y-compare)). If Tempo's current chart
   cannot keep blocks on a local filesystem, the newest chart version
   that can is pinned, held in Renovate, and the hold is a `deferred`
   issue.

   Answer. Repositories: `https://grafana-community.github.io/helm-charts`
   (the HTTP repository in the README of `grafana-community/helm-charts`;
   the same charts are at `oci://ghcr.io/grafana-community/helm-charts`)
   and `https://open-telemetry.github.io/opentelemetry-helm-charts`.
   Current versions (`helm search repo`): `opentelemetry-collector`
   0.184.1 (collector 0.166.0), `loki` 21.6.5 (Loki 3.7.11), `tempo`
   3.2.1 (Tempo 3.1.1). Each image's index on Docker Hub lists
   `linux/arm64`; the index digests are in [Components in
   o11y-compare](#components-in-o11y-compare). `helm template` with a
   draft of the settings above (kept out of git) renders: Loki
   `Monolithic` with `storage.type: filesystem`, a StatefulSet `loki`,
   ConfigMaps `loki` and `loki-runtime`, Services `loki`,
   `loki-headless`, `loki-memberlist`, ServiceAccounts `loki` and
   `loki-memcached`, and, without `rbac.namespaced: true`, ClusterRole
   `loki-clusterrole` and its binding; Tempo `backend: local`, a
   StatefulSet `tempo` with one PVC on `/var/tempo`, ConfigMap, two
   Services, a ServiceAccount; the collector a Deployment, ConfigMap,
   Service, ServiceAccount. No cluster-scoped kind with
   `rbac.namespaced: true`. Loki's config takes OTLP on
   `/otlp/v1/logs` (port 3100) and Tempo's receivers OTLP/HTTP on 4318.
   Tempo 3.1.1 (docs and code at tag `v3.1.1`: the 3.0 release notes,
   `docs/sources/tempo/configuration/manifest.md`,
   `modules/livestore/config.go`, `modules/frontend/config.go`,
   `modules/frontend/metrics_query_range_sharder.go`,
   `tempodb/backend/block_meta.go`): the ingester and the compactor are
   removed, so `ingester.flush_all_on_shutdown` does not exist; the
   generator's processors are `service_graphs`, `span_metrics` and
   `host_info` only, so `local_blocks`, `flush_to_storage` and
   `traces_storage.path` do not exist; `metrics_generator.storage.path`
   remains (remote-write WAL, unused with the generator off). Keys and
   defaults: `query_frontend.metrics.max_duration` 24h,
   `query_frontend.metrics.query_backend_after` 15m,
   `query_frontend.search.max_duration` 168h,
   `query_frontend.search.query_backend_after` 15m,
   `live_store.wal.path` `/var/tempo/live-store/traces`,
   `live_store.complete_block_timeout` 20m. In monolithic mode the
   live-store writes each completed block to the backend with
   replication factor 1, and the metrics sharder sends the part of a
   query before `now - query_backend_after` to the backend blocks whose
   replication factor is 1, the rest to the live-store. So the 72 h
   `count_over_time()`, T2's 24 h `quantile_over_time()` by span name and
   a `compare()` over a window older than 15 minutes all read the
   backend blocks, with no generator. The `flush_to_storage` fallback and
   the `meta.json` method are dropped: Tempo's bytes are the volume
   difference. The chart keeps blocks on a local filesystem
   (`tempo.storage.trace.backend: local`, the default): no hold issue.
2. SigNoz v0.153 serves `/api/v5/query_range` for logs, traces and PromQL,
   accepts a Viewer API key on it, evaluates PromQL `histogram_quantile`
   without the ClickHouse UDF, and the name of its no-cache flag. If the
   UDF is needed, it is turned on in its own weekday pull request before
   task 4. Also: the ClickHouse user the query service connects as, the
   place to set `use_query_condition_cache = 0` for it without a
   ClickHouse restart (task 4a), and that no other default-on cache at
   the live version (query cache, condition cache, mark and uncompressed
   caches) answers a repeated query.

   Answer. `GET /api/v1/version` through a port-forward to `svc/signoz`
   returns `v0.153.0`. `POST /api/v5/query_range`, logged in as the
   SigNoz admin, answered 200 for a logs builder count, a traces builder
   count and three PromQL queries, among them
   `histogram_quantile(0.95, sum by (le) (rate(...)))`, with the UDF off:
   PromQL runs in the query service's Prometheus engine, so the UDF is
   not needed and stays off. The route accepts the roles
   `signoz-admin`, `signoz-editor` and `signoz-viewer`
   (`pkg/apiserver/signozapiserver/querier.go` at `v0.153.0`); API keys
   belong to service accounts with a role, sent as `SIGNOZ-API-KEY`
   (`pkg/identn/config.go`), so the bench uses a service account with
   `signoz-viewer`. The no-cache flag is the top-level `noCache` of
   `QueryRangeRequest`
   (`pkg/types/querybuildertypes/querybuildertypesv5/req.go`). The query
   service connects as ClickHouse user `admin`, profile `default`; the
   4a place is `clickhouse.profiles` in `platform/signoz/values.yaml`,
   with no restart ([Settings](#components-in-o11y-compare)). ClickHouse
   26.11.9.22, `system.settings` and `system.server_settings`:
   `use_query_cache` 0, `use_query_condition_cache` 1,
   `use_query_condition_cache_for_top_k` 1, `use_uncompressed_cache` 0,
   `use_columns_cache` 0, `use_page_cache_for_local_disks` 0; the mark,
   index mark, primary index, text index and statistics caches are on and
   hold file contents or metadata only, no results ([How query time is
   measured](#how-query-time-is-measured)).
3. Grafana 13.3 bundles Logs, Traces and Metrics Drilldown, and the
   data-source sidecar of the chart reloads a new `grafana_datasource`
   ConfigMap without a restart.

   Answer. `/api/health`: Grafana 13.3.2. `/api/plugins/<id>/settings`:
   `grafana-lokiexplore-app`, `grafana-exploretraces-app` and
   `grafana-metricsdrilldown-app`, each 3.0.0, enabled and auto-enabled,
   signature `grafana` (bundled). kube-prometheus-stack 94.4.2 turns the
   data-source sidecar on (`grafana.sidecar.datasources.enabled: true`,
   label `grafana_datasource: "1"`); the live container
   `grafana-sc-datasources` (k8s-sidecar 2.14.3) runs `METHOD=WATCH` with
   no `NAMESPACE`, so it watches `monitoring` only, and after a change
   posts to `/api/admin/provisioning/datasources/reload`: no restart.
   The dashboard sidecar watches every namespace (`NAMESPACE=ALL`).
4. The names each store gives the bridged metrics (`_total`, unit
   suffixes, dots), for `queries.json`.

   Answer. `go.opentelemetry.io/contrib/bridges/prometheus` (v1.47.0,
   `producer.go`) keeps each family's name, sets no unit, and maps a
   counter to a cumulative monotonic Sum and a histogram to a Histogram,
   scope `go.opentelemetry.io/contrib/bridges/prometheus`. The
   `o11y-compare` Prometheus (v3.16.0, OTLP
   `translation_strategy` default `UnderscoreEscapingWithSuffixes`,
   `prometheus/otlptranslator` v1.0.0) adds `_total` to a monotonic Sum
   after removing an existing one, and no unit suffix without a unit.
   SigNoz's `signozclickhousemetrics` exporter (collector v0.166.0)
   stores the OTLP name and splits a histogram into `.count`, `.sum`,
   `.min`, `.max` and `.bucket` (label `le`); the `labels` JSON holds the
   point attributes and the resource attributes, so PromQL selects
   `"service.name"` directly.

   | Metric (`dashboard/internal/metrics`) | Labels | `o11y-compare` Prometheus | SigNoz (`metric_name`) |
   | --- | --- | --- | --- |
   | `homelab_dashboard_http_requests_total` (counter, web) | `code`, `method` | `homelab_dashboard_http_requests_total` | `homelab_dashboard_http_requests_total` |
   | `homelab_dashboard_http_request_duration_seconds` (histogram, web) | none | `..._bucket` (`le`), `..._sum`, `..._count` | `....bucket` (`le`), `.count`, `.sum`, `.min`, `.max` |
   | `homelab_dashboard_collect_duration_seconds` (histogram, collector) | `block` | `..._bucket` (`block`, `le`), `..._sum`, `..._count` | `....bucket` (`block`, `le`), `.count`, `.sum`, `.min`, `.max` |

   Prometheus also sets `job` (`homelab-dashboard/<service.name>`),
   `instance` (`service.instance.id`) and the promoted `service_name`
   and `k8s_pod_name`. SigNoz's PromQL parsed both
   `{"<name>.bucket"}` and `<name>_bucket` on 2026-12-04 with no data
   to return; task 7 keeps the form that returns the series once task 5
   is live.
5. The SigNoz table and column names of [How disk is measured](#how-disk-is-measured)
   in v0.153 (`scope_name`, `serviceName`, the resource tables), and
   whether `CREATE TABLE ... AS <table> ENGINE = MergeTree` keeps the
   source's skip indexes and projections (`SHOW CREATE TABLE` of both);
   where it does not, the scratch tables add them explicitly, so their
   bytes count them. Also: which `signoz_traces` tables the exporter
   writes per span (`signoz_spans` among them or not), every one of
   which gets a scratch copy; and the metric names
   `signozspanmetrics/delta` emits, which the bridged-metrics copy
   leaves out.

   Answer. `SHOW CREATE TABLE` on the live ClickHouse 26.11.9.22:
   `signoz_logs.logs_v2` (ReplicatedMergeTree) has `scope_name`,
   `resources_string` and `resource`, ORDER BY `(ts_bucket_start,
   resource_fingerprint, severity_text, timestamp, id)`, table SETTINGS
   `index_granularity = 8192, object_serialization_version = 'v3',
   object_shared_data_serialization_version = 'advanced'`, 22 skip
   indexes; `logs_v2_resource` and `signoz_traces.traces_v3_resource` are
   ReplicatedReplacingMergeTree (`labels`, `fingerprint`);
   `signoz_traces.signoz_index_v3` (ReplicatedMergeTree) has
   `resource_string_service$$name` with the alias `serviceName`,
   `resources_string`, the same SETTINGS as `logs_v2`, 30 skip indexes;
   `signoz_metrics.samples_v4` is ReplicatedMergeTree and
   `time_series_v4` ReplicatedReplacingMergeTree, with
   `resource_attrs Map(LowCardinality(String), String)`, so the service
   is `resource_attrs['service.name']`. No table has a projection.
   `InterpreterCreateQuery.cpp` at `v26.11.9.22-stable`: `CREATE TABLE x
   AS y ENGINE = <...MergeTree>` copies columns and codecs, the explicit
   skip indexes, projections, and PRIMARY KEY, PARTITION BY, ORDER BY and
   SAMPLE BY when the statement gives none; it copies neither TTL nor
   SETTINGS, so the scratch tables repeat the source's SETTINGS
   ([scratch copies](#clickhouse-scratch-copies)). The traces exporter
   (collector v0.166.0, `exporter/clickhousetracesexporter`) writes per
   span to `signoz_index_v3` only, plus `signoz_error_index_v2` per
   exception event, `traces_v3_resource` per resource and the attribute
   tables; `signoz_spans` is not written. The metrics exporter writes
   `samples_v4` and `time_series_v4` directly (metric reduction off by
   default; the `*_buffer` tables stay empty); materialized views feed
   the 5m and 30m rollups and `time_series_v4_6hrs`, `_1day`, `_1week`.
   `signozspanmetricsprocessor` (v0.166.0, `processor.go`) emits
   `signoz_latency` (stored as `signoz_latency.bucket`, `.count`,
   `.sum`, `.min`, `.max`), `signoz_calls_total`,
   `signoz_db_latency_sum`, `signoz_db_latency_count`,
   `signoz_external_call_latency_sum` and
   `signoz_external_call_latency_count`, scope
   `signozspanmetricsprocessor`: every derived name starts with
   `signoz_`, and no bridged name does, so the copies split on
   `metric_name LIKE 'signoz\_%'`. On 2026-12-04 `signoz_traces` and
   `signoz_metrics` held no telemetry rows (only `schema_migrations_v2`
   and `metadata`), as the baseline says.
6. That `homelab-dashboard` still enforces and warns at `restricted`, for
   the pre-merge server dry run of task 4.

   Answer. Namespace `homelab-dashboard` carries
   `pod-security.kubernetes.io/enforce`, `warn` and `audit` all
   `restricted` (`kubectl get ns`).

## Open facts of experiment B, checked in task 12

Read-only, on 2026-12-21, from the vendor docs, the source at the pinned
versions and the live Tempo and Grafana (experiment A's data, read with
the read-only Grafana token). The design above is adjusted where an
answer changed it.

1. Honeycomb's free plan: EU region, no card, events a month, retention,
   triggers, SLOs, BubbleUp, dataset and column limits.

   Answer. EU: the signup page has a "Switch to European Union" choice;
   EU accounts use `https://api.eu1.honeycomb.io` and
   `https://ui.eu1.honeycomb.io`
   ([base URLs](https://docs.honeycomb.io/api/introduction#base-urls),
   [create an account](https://docs.honeycomb.io/get-started/create-account)).
   Card: the signup takes an e-mail or Google account and an activation
   link, with no payment step, and the free plan has no time limit
   ([create an account](https://docs.honeycomb.io/get-started/create-account),
   [llms.txt](https://www.honeycomb.io/llms.txt), December 2026); the
   operator confirms it on the day, and a card prompt is the third
   fallback of [The fault](#the-fault). Volume: 20 M events and,
   separately, 100 M metric data points a month, each tracked on its own
   ([llms.txt](https://www.honeycomb.io/llms.txt),
   [usage](https://docs.honeycomb.io/manage-data-volume/usage-center/)).
   Retention: events and logs 60 days, fixed
   ([usage](https://docs.honeycomb.io/manage-data-volume/usage-center/#how-we-retain-data)).
   Features on the free plan: 2 triggers, no SLOs (Pro and up), BubbleUp,
   Honeycomb MCP; the Query Data API is Enterprise only
   ([pricing](https://www.honeycomb.io/pricing),
   [llms.txt](https://www.honeycomb.io/llms.txt)). Limits: 100 datasets
   per environment
   ([environments](https://docs.honeycomb.io/configure/environments/manage#limitations)),
   2,000 fields and 1 MB per event, 64 KB per string
   ([limits for events](https://docs.honeycomb.io/get-started/plan-design/organize-data#limits-for-events)).
   Over the limit: e-mails, then throttling after a second month over
   ([usage](https://docs.honeycomb.io/manage-data-volume/usage-center/#how-we-handle-overages)).
2. Ingest and configuration keys, and the endpoints the configuration key
   reaches.

   Answer
   ([environment API keys](https://docs.honeycomb.io/configure/environments/manage-api-keys)):
   both are environment keys, sent as `X-Honeycomb-Team` (`x-honeycomb-team`
   for OTLP). An ingest key sends telemetry and has one permission, "Can
   create services/datasets", fixed at creation; it must be on, or the
   spans of a new `service.name` have no dataset to land in. A
   configuration key carries the permissions chosen for it: "Queries and
   columns" covers `/1/queries/{dataset}`, `/1/query_annotations/{dataset}`
   (the names of saved queries) and `/1/derived_columns/{dataset}` (the
   calculated fields, found by `?alias=`,
   [calculated fields API](https://docs.honeycomb.io/api/calculated-fields));
   "Public Boards" covers `/1/boards` (flexible boards: `panels` of type
   `query` with a `query_id` and `query_annotation_id`, `layout_generation:
   auto`,
   [flexible boards](https://docs.honeycomb.io/troubleshoot/product-lifecycle/recommended-migrations/migrate-to-flexible-boards));
   "Run queries", which `/1/query_results/{dataset}` needs, is Enterprise
   only. Design change: the configuration key gets "Queries and columns"
   and "Public Boards" only, so it cannot create a trigger
   (Requirement 8.1) ([Honeycomb set-up](#honeycomb-set-up)).
3. Whether the Query Data API or the Honeycomb MCP query tool works on
   the free plan, and with which key.

   Answer. The Query Data API: no (Enterprise, fact 2). Honeycomb MCP:
   yes, it is part of the free plan
   ([llms.txt](https://www.honeycomb.io/llms.txt)); `run_query` and
   `run_bubbleup` are read tools that need only the `environments:read`
   and `queries:read` scopes, `run_query` takes 100 calls a minute
   ([MCP tools](https://docs.honeycomb.io/integrations/mcp/tools)). It does
   not take an environment key: it takes OAuth or a team-level
   Management API key with the "Model Context Protocol" and
   "Environments" read scopes, sent as `Authorization: Bearer
   <key id>:<secret>` to `https://mcp.eu1.honeycomb.io/mcp` over
   Streamable HTTP
   ([MCP with an API key](https://docs.honeycomb.io/integrations/mcp/configuration-guide#authenticate-with-an-api-key)).
   Design change: task 13 adds a third, optional key of that kind
   ([Honeycomb set-up](#honeycomb-set-up)); with it, the session runs
   Honeycomb's hunt, SLO and alert queries and times them through MCP,
   calling `tools/call` directly from a standard-library script (JSON-RPC,
   the tool's input schema read from `tools/list`), with no model in the
   loop; without it, Honeycomb's query times are "not measurable on the
   free plan" and the operator runs those queries at his check.
4. How Honeycomb counts spans, span events, links, logs and metric data
   points, and the formula `--events` uses for metrics.

   Answer. One event per span, per span event and per link
   ([usage](https://docs.honeycomb.io/manage-data-volume/usage-center/#how-we-define-an-event);
   Honeycomb's OTLP translation emits each as its own event,
   [husky `otlp/traces.go`](https://github.com/honeycombio/husky/blob/d378587f3ce29edec8b3a8b6a08e934fd73a27b4/otlp/traces.go));
   the experiment's spans carry neither events nor links. One event per
   log record
   ([husky `otlp/logs.go`](https://github.com/honeycombio/husky/blob/d378587f3ce29edec8b3a8b6a08e934fd73a27b4/otlp/logs.go)).
   Metrics are time-series data points, one per observation of a series,
   counted against the separate 100 M limit, not against events;
   metrics-as-events are being retired on the free and Pro plans
   ([usage](https://docs.honeycomb.io/manage-data-volume/usage-center/#how-we-define-a-data-point),
   [metrics FAQ](https://docs.honeycomb.io/troubleshoot/product-lifecycle/recommended-migrations/migrate-to-time-series-metrics-faq)).
   `--events` formula for metrics, from the main Prometheus (30 s
   scrapes): upper bound
   `increase(prometheus_tsdb_head_samples_appended_total[1d])` over the
   last complete day x 30 (it counts each histogram bucket and the
   recording rules); lower bound, the same minus
   `count({__name__=~".+_bucket"})` x 2,880 x 30 (one point per histogram
   instead of one per bucket). First reading, for scale: 898 M samples a
   day and 101,681 bucket series, so both bounds are over 100 M a
   month by two orders of magnitude; logs were 4.0 M on 2026-12-20
   (`signoz_pods` 3.27 M, `signoz_talos` 0.72 M), about 120 M a month,
   both over the 24 h to 2026-12-20 15:40Z.
   `--events` gives the figures of record. Requirement 11.9 and
   [Events per month](#events-per-month) set metrics against the 100 M.
5. OTTL `keep_keys` in the `resource`, `scope`, `span` and `spanevent`
   contexts, the status-message path at collector 0.166.0, and what
   `error_mode: propagate` does.

   Answer. At v0.166.0 every path carries its context's prefix:
   `resource.attributes`, `scope.attributes`, `span.attributes`,
   `spanevent.attributes`, and the message is `span.status.message`
   ([ottlspan](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/pkg/ottl/contexts/ottlspan/README.md),
   [ottlscope](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/pkg/ottl/contexts/ottlscope/README.md),
   [ottlresource](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/pkg/ottl/contexts/ottlresource/README.md),
   [ottlspanevent](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/pkg/ottl/contexts/ottlspanevent/README.md)).
   `keep_keys(target, keys[])` removes every key of the map not in the
   list; an empty list literal `[]` is valid OTTL (the processor's own
   example `limit(span.attributes, 100, [])`)
   ([ottlfuncs](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/pkg/ottl/ottlfuncs/README.md#keep_keys)).
   A statement group still takes `context:`, `error_mode:` and
   `statements:`
   ([transform config](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/processor/transformprocessor/internal/common/config.go)).
   `propagate` returns the error up the pipeline and the payload is
   dropped
   ([transform README](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.166.0/processor/transformprocessor/README.md#general-config)).
   In `traces/honeycomb` the processor runs after `batch`, which exports
   asynchronously and logs a failed export as `Sender failed` and drops
   it
   ([batch processor v0.166.0](https://github.com/open-telemetry/opentelemetry-collector/blob/v0.166.0/processor/batchprocessor/batch_processor.go)),
   so the error never reaches the receiver: the SDK does not retry, Tempo
   gets its copy, and the lost batch shows as Honeycomb's count below
   Tempo's in `--check`. Design change: the statements use the prefixed
   paths ([Honeycomb set-up](#honeycomb-set-up)). Honeycomb's
   translation adds `library.name` and `library.version` from the scope's
   name and version, which `keep_keys` on attributes does not touch;
   they hold `homelab-dashboard` and the SDK version.
6. Tempo 3.1.1 `compare()` through Grafana `/api/ds/query`, and its
   response shape.

   Answer. It runs, read-only on 2026-12-21 against experiment A's
   spans of 2026-12-10 10:00-11:00Z
   ([compare()](https://grafana.com/docs/tempo/latest/metrics-from-traces/metrics-queries/functions/#the-compare-function)).
   Grafana 13.3.2: `POST /api/ds/query` with a query `{datasource: {uid:
   "o11y-tempo", type: "tempo"}, queryType: "traceql", query: "<TraceQL>",
   metricsQueryType: "instant"}` (or `"range"` with `step`) answered 200
   in 209 ms with 200 frames (instant) and in 597 ms with 205 frames
   (range, 5 m). One frame per series; each series has the label
   `__meta_type` (`"selection"`, `"baseline"`, `"selection_total"`,
   `"baseline_total"`) and one attribute label (`span.app.lang`,
   `resource.k8s.pod.name`, the intrinsics `name`, `kind`, ...), the
   value quoted (`"fr"`, `200`, `"nil"` when absent); the `_total` series
   carry the attribute with `"nil"` and give the denominators. The
   baseline is the outer selector's spans that the selection does not
   match: for a selection of 4xx, 30 selection and 822 baseline spans.
   Tempo's own `GET /api/metrics/query?q=&start=&end=` (seconds), through
   the API server's proxy to `tempo:3200`, returns the same series as
   `{"series": [{"labels": [{"key", "value": {"stringValue"}}], "value"}]}`.
   `compare()` takes a top N per attribute (default 10) and no
   `topk` or comparison after it. The hunt's query, instant over the
   hunt range:
   `{resource.service.name="homelab-dashboard-web" && name="http.request"} | compare({span.http.response.status_code >= 500 || duration > 100ms}, 10)`;
   the ranking is `selection / selection_total - baseline /
   baseline_total` per attribute and value, `"nil"` values left out.
7. Dataset naming from `service.name`.

   Answer. The dataset is the resource's `service.name`, trimmed; empty,
   missing or starting with `unknown_service` goes to `unknown_service`
   ([husky `getDataset`](https://github.com/honeycombio/husky/blob/d378587f3ce29edec8b3a8b6a08e934fd73a27b4/otlp/common.go)).
   B's datasets: `homelab-dashboard-web` and
   `homelab-dashboard-collector`, two of the 100 allowed. The columns
   Honeycomb adds to every span, which step 2's column check accepts
   next to `allowed-keys.json` and the two calculated fields: `name`,
   `duration_ms`, `trace.trace_id`, `trace.span_id`, `trace.parent_id`,
   `trace.trace_state`, `type`, `span.kind`, `status_code`,
   `status_message` (never set here: the message is cleared), `error`,
   `span.num_events`, `span.num_links`, `meta.signal_type`,
   `meta.invalid_duration`, `library.name`, `library.version`,
   `telemetry.instrumentation_library`, `resource.schema_url`,
   `scope.schema_url` (husky `otlp/traces.go` and `otlp/common.go`
   above).
8. Whether a trigger-shaped query can be evaluated over a past range.

   Answer. As a trigger, no: a trigger's query has no `start_time` or
   `end_time`, always ends when the trigger runs, and its `time_range`
   must be at least the trigger's frequency and at most 4 x frequency or
   24 h ([query specification, triggers](https://docs.honeycomb.io/reference/query-specification#query-specifications-in-triggers)).
   As a query, yes: the same specification with `end_time` and
   `time_range` (or `start_time` and `end_time`) runs over any past range
   ([absolute time range](https://docs.honeycomb.io/reference/query-specification#how-to-specify-an-absolute-time-range)),
   through MCP `run_query` or the UI's time picker. `--alerts` for
   Honeycomb therefore reads per-minute `COUNT` and
   `SUM(sli_available)`, `SUM(sli_fast)` (`granularity: 60`) over the
   hunt range through MCP and computes each window's `AVG` itself, the
   trigger's arithmetic, and runs each of the eight saved queries once
   with `end_time` at the fault end as a check. As real triggers, the
   homelab's four burn pairs would need eight (one per window), and the
   free plan allows two; the report says so (works checklist).

## Results

Filled by the measurement tasks: the headline figures of each report, no
personal data.

### Experiment A (measured 2026-12-11)

Closed on these figures without the operator's dashboard check
(operator, 2026-12-21). Windows shorter than the 72 h of the procedure
(operator, 2026-12-10), all before an incident at 2026-12-10 17:00Z: disk
on 2026-12-09 16:00Z to 2026-12-10 16:00Z (24 h), log and trace queries on
2026-12-09 14:00Z to 2026-12-10 16:00Z (26 h), metric queries on
2026-12-10 10:00-16:00Z (6 h, after #2434 gave the `o11y-compare`
Prometheus its `service_name` label). Counts over the 26 h agree within
1%: 22,197 log records and 206,578 spans sent; Loki 22,192, Tempo
206,632, SigNoz 22,197 and 206,632 distinct items. No failed send.

Disk per item, 24 h window:

| Signal | Grafana stack | SigNoz, merged scratch copy | SigNoz, full footprint |
| --- | --- | --- | --- |
| Traces (190,768 spans) | Tempo 116 B/span | 90 B/span | 131 B/span |
| Logs (20,490 records) | Loki 60 B/record | 123 B/record | not separable |
| Metrics (359,262 points sent) | Prometheus 5.2 B/point | 4.9 B/point | 11.0 B/point (rollups and span metrics included) |

Query time, uncached, p50 / p95 in ms, 6 h window (the quieter of the
two runs; in the 26 h run Grafana was faster on 11 of 12, SigNoz on T4 by
1.3x, SigNoz p95 up to 6.5 s):

| Query | Grafana | SigNoz |
| --- | --- | --- |
| M1 requests/s by status | 40 / 68 | 98 / 193 |
| M2 web p95 | 52 / 67 | 95 / 242 |
| M3 block p95 by block | 64 / 83 | 108 / 179 |
| L1 records/min by severity | 180 / 248 | 204 / 270 |
| L2 last 100 WARN+ or 4xx/5xx | 204 / 277 | 478 / 567 |
| L3 free text | 196 / 396 | 479 / 635 |
| L4 structured field | 87 / 117 | 237 / 341 |
| T1 spans/min by service | 108 / 134 | 348 / 1,944 |
| T2 p95 by span name | 190 / 234 | 425 / 2,470 |
| T3 attribute filter | 96 / 138 | 315 / 374 |
| T4 group by `app.figure` | 230 / 3,014 | 362 / 2,408 |
| T5 trace by ID | 91 / 137 | 680 / 2,365 |

Works: both answered every query with the same rows (T1 and T2 differ in
series count, not explained); SigNoz stores 3.7% of the spans twice
(retried inserts after ClickHouse timeouts). Both broke in the same node
restart on 2026-12-10: two ClickHouse tables read-only after ZooKeeper
came back with an older parts list (production logs of every source only
partly stored for 15 hours, repaired with `force_restore_data`), and five
empty Tempo blocks that stopped Tempo reading its block list (moved
aside). Parked on 2026-12-11 (#2488): no load, no OTLP export, the
experiment stores keep 60 days.

### Experiment B (measured 2026-12-23)

The Grafana stack against Honeycomb (EU, free plan, traces only). The
operator moved the fault to 2026-12-23 07:00-13:00Z (#2799), because
Honeycomb was live on 2026-12-22, and asked for the measurement that
day. The window is therefore 29 h (2026-12-22 09:00Z to 2026-12-23
14:00Z), not 72 h, with 21 h of Honeycomb data before the fault. Every
count agrees within 1%, with no failed send. Household probes stayed
up, and no rule, contact point or trigger was created.

- Hunt: the Grafana stack found the cause with `compare()` in 2 queries,
  398-529 ms, ranking `app.lang=fr` 1st and `app.theme=light` 3rd.
  Honeycomb's BubbleUp (one drag-select, by the operator) ranked
  `app.lang=fr` 1st, but `app.theme=light` was outside its top 5, so it
  misses the strict rule. Its query time is not measurable on the free
  plan.
- SLIs over 07:00-14:00Z:
  - Availability: 98.459% (metrics), 98.428% (Tempo spans), 98.428%
    (Honeycomb).
  - Latency: 94.743%, 94.749% and 94.749%.
  - Every pair agrees within 0.1 point.
- Alerts as queries: the slow latency pair (A4, A8) was true from 10:04Z
  to 13:10Z, and the fast latency pair (A3, A7) for 10 minutes around
  08:00Z. The availability pairs were never true. Honeycomb's
  per-window values were not read.
- Disk, Grafana stack: Loki 64 B per record, Tempo 208 B per span,
  Prometheus 3.7 B per point. Honeycomb's storage is not visible: it
  received 5.8 M spans a month for this one service, 29% of the free
  20 M.
- Query time in the cluster: SLO panels p50 35-67 ms, p95 61-97 ms.
  Tempo search 119 ms, `compare()` 477 ms, Loki 264 ms (p50). Through
  Grafana's public API from outside: p50 58-275 ms.
- Whole homelab against the free plan: about 134 M events a month (6.7x
  the 20 M) and 17-26 billion metric points (174-262x the 100 M).
- Agent access: Grafana answers PromQL, LogQL and TraceQL to a
  read-only token. On the free plan, Honeycomb runs no query over REST
  (`/1/query_results` is Enterprise only; the key got 401), BubbleUp is
  UI-only, and Honeycomb MCP was not verified.
- Found on the way:
  - Tempo was OOM-killed at 1 GiB during repeated day-long `compare()`
    runs. It restarted by itself, and no span was lost.
  - Logs Drilldown lists a field's values from the newest 1,000 lines
    only.
  - Grafana had no link from a log line to its trace; #2870 added it.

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
- Bridged metrics only in the metrics comparison: Tempo's and SigNoz's
  span metrics are different series sets, so comparing them would not be
  the same data.
- Uncached query times: a results cache on one side and not the other
  would compare a cache with a store.
- No fault marker in the telemetry: the hunt measures whether a tool
  finds the cause, not a label.
- Query times through Grafana's and SigNoz's own APIs, from the cluster:
  what the UI waits for, without the Gateway and the tailnet in the
  numbers.

## Review responses

First design review, 2026-12-04, 23 findings; all addressed in place.

| # | Finding | Response |
| --- | --- | --- |
| 1 | `--out` refused the git-ignored results directory | `--out` accepted outside any work tree or when git-ignored; tested both ways |
| 2 | `app.fault` gave away the hunt's answer | removed; no fault marker in any telemetry (Requirement 11.5); ground truth is `DASHBOARD_FAULT` and the matcher's tests |
| 3 | SigNoz traces retention is 15 d | Retention corrected (logs 15 d, traces 15 d, metrics 30 d), re-read in task 1; measurement at most 13 days after go-live |
| 4 | Metric bytes mixed derived series | Tempo runs `local-blocks` only, no remote write; SigNoz span metrics on their own row (Requirement 5.3) |
| 5 | Tempo local-blocks on the PVC, `max_duration` | generator paths on a memory `emptyDir`, `flush_to_storage: false`, `max_duration: 168h`; task 1 confirms, with a fallback span count |
| 6 | Results caches skewed p50/p95 | measured uncached (Requirement 6.3); no cached pass |
| 7 | 5.2 forbade the totals used | 5.2 amended; `--disk` checks the sources and marks `invalid` |
| 8 | 8.2 not achievable; `PodStuckNotRunningLongTerm` excludes nothing today | 8.2 narrowed to volume and pod-runtime rules; broken-deploy pages stay, prevented by Kyverno CI and a `restricted` dry run in task 4 |
| 9 | AppProject lacked the chart repositories | task 4 adds both to `sourceRepos`; no cluster-scoped kind |
| 10 | Merge window too narrow | every deploying change in the weekday window; live tasks and scratch copies in weekday daytime; `--disk` guards the time (Requirement 8.6) |
| 11 | Renovate and restarts broke the soak unseen | Renovate hold for the three charts; Loki and Tempo flush on shutdown; a pipeline restart ends the complete period |
| 12 | B's check list missing | full B table, including each Honeycomb saved query and BubbleUp; A's dashboards out of B's check, with a text panel in SigNoz |
| 13 | Fault and measurement windows could miss | task 15 merges Monday to Wednesday; fault the next weekday; `W0`/`W1` fixed; `--window` checks the fault window |
| 14 | SigNoz walk had no stopping rule | candidates, a baseline bound, 3 levels and one "found" rule for every contender. The baseline bound (under 50% of all spans) is added beyond the review: without it, common values such as `GET` would be fixed first |
| 15 | Grafana policy rows conditional | unconditional rows in `88-monitoring.yaml`; open fact 6 replaced |
| 16 | Grafana folder unsupported | default folder; the sidecar unchanged |
| 17 | L2 could be empty | WARN or higher, or `status` 400 or more |
| 18 | T5 trace ID unspecified | the first `collect.cycle` at or after `W0`, read from Tempo |
| 19 | SigNoz log scope filter | every SigNoz log body filters the scope; CI test |
| 20 | `signoz_spans` missing | every per-span `signoz_traces` table copied (open fact 5); full footprint lists `signoz_meter` and `metadata` growth |
| 21 | Honeycomb filter left scope attributes and status messages | `scope` context and `set(status.message, "")`, tested; `app.error` kept, with the reason |
| 22 | Honeycomb MCP timings | separate rows, labelled not comparable |
| 23 | Load generator and key names unspecified | `LOADGEN_*` rules in the validation table; `HONEYCOMB_INGEST_KEY`, `HONEYCOMB_CONFIG_KEY` |

Second design review, 2026-12-04, 16 findings (1 high, 7 medium, 8 nits);
all addressed in place. The spec gets no third review round.

| # | Finding | Response |
| --- | --- | --- |
| 1 | B's Grafana-stack disk figures cut by A's data expiring | Loki, Tempo and the `o11y-compare` Prometheus keep 30 days; B's `W1` at most 29 days after A's go-live, else those lines `invalid`; Requirement 9.2 amended |
| 2 | The restart rule would rarely give 72 complete hours | completeness from the counts: zero failed sends, logs and traces within 1% of what was sent; restarts listed with their reason, not period-ending; Requirement 2.4 and works check 6 updated |
| 3 | A's window and the script's go-live and baseline inputs unspecified | A's `W0` is the start of the first complete 72 h period, rounded up, `W1` = `W0` + 72 h, printed as `suggested_window`; `--window` must lie in a complete period; `--go-live-a`, `--go-live-b`, `--baseline` in the validation table |
| 4 | The operator-made Prometheus pod escaped the `restricted` check | the `Prometheus` CR sets `runAsNonRoot` and `seccompProfile: RuntimeDefault`; task 4 dry-runs the live main Prometheus pod's containers as a Pod in `homelab-dashboard` before the merge |
| 5 | ClickHouse's query condition cache is on and favours SigNoz | task 4a turns it off for SigNoz's query user without a restart, task 19 reverts it, `bench.json` records the live value; the cache sentence corrected; task 1 checks the other caches |
| 6 | The Tempo fallback covered the span count only | task 1 checks the count, T2's quantile and `compare()`; with `flush_to_storage: true`, Tempo bytes are the ingester blocks' `meta.json` sizes in the window, else the line is `invalid` |
| 7 | A late task 15 merge could start the fault before `W0` | auto-merge disabled at 21:00Z if not merged and the date moved; after the sync, a go-live later than 21:00Z the day before the fault gets a follow-up PR that moves the window and `W0` |
| 8 | Metric bytes per sample used two sample definitions | metric items are the points `otel-fanout` sent each contender; store-native counts in their own column; the derived row gives bytes and rows only |
| 9 | The Go SDK does not implement `OTEL_SDK_DISABLED` | `dashboard/internal/telemetry` reads it; row in Inputs and validation |
| 10 | How `--disk` reaches ClickHouse | `kubectl exec ... clickhouse-client` as in the SigNozVolumeNearlyFull runbook, SQL on stdin, bounded, no user switch |
| 11 | Full footprint missed `signoz_metadata` | its growth listed apart, marked shared |
| 12 | B left out SigNoz's derived span metrics | B reports the derived row as part of SigNoz's traces-only footprint; Requirement 11.6 |
| 13 | ServiceMonitor `prometheus-o11y-compare` lacked the release label | `release: kube-prometheus-stack` added |
| 14 | A rejected dry run counts toward `KyvernoDenied` | one dry run per object, stop on the first rejection, no retry loop (task 4) |
| 15 | Operator feedback after day 13 had no rule | changed queries re-measured on the latest complete 72 h window, both windows reported |
| 16 | The source check could flag the derived series | the derived metric names of task 1 ignored; an empty `service.name` elsewhere counts as another source |

Operator decisions of 2026-12-21, with his go on experiment B:

| # | Decision | Response |
| --- | --- | --- |
| 1 | SigNoz out of B, not repaired for it | B is the Grafana stack against Honeycomb (Requirement 11.1); `otel-fanout` stops exporting to SigNoz (task 15); no SigNoz row in B's measurement or check list; the walk kept as the fallback of [The hunt](#the-hunt) |
| 2 | Three extra checks | SLO dashboards from spans in Honeycomb (11.3), [Alerts as span queries](#alerts-as-span-queries) (11.8), [Events per month](#events-per-month) (11.9) |
| 3 | 72 h soak | unchanged |
| 4 | Signup and check on 2026-12-24 | the fault window fixed at 2026-12-24 10:00-16:00Z after the Honeycomb export, with fallbacks ([The fault](#the-fault)); the check after the fault window, the disk, bench and works figures after `W1` + 1 h (9.3, 9.4) |
| 5 | Technical defaults of the plan | B's queries in `queries-b.json` (A's files unchanged); the bench Grafana-only in the cluster; the hunt range `[H0, fault end + 1 h)` and Loki filtered by structured fields; Honeycomb's completeness apart in `--check`; `W1` at most 59 days after A's go-live (#2488) |

Task 1 (open fact 1) superseded the Tempo parts of rows 4 and 5 of the
first review and row 6 of the second: Tempo 3.1 has no `local-blocks`
processor, so the metrics generator is off, TraceQL metrics read the
backend blocks, and Tempo's bytes are its volume difference.
