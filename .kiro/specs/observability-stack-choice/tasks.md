# Tasks: observability-stack-choice

One PR per task, in this order, each `Spec: observability-stack-choice#<n>`,
merged with `scripts/pr-merge.sh` from an up-to-date worktree; CI is the
gate. Other runs deploy at the same time (the Tetragon trim among them):
rebase before each merge and never revert their work.

Every task that changes what Argo CD deploys merges in the weekday window
(Monday to Friday, 08:00-21:00Z, `scripts/pr-merge.sh` started before
19:00Z). Tasks marked **live** (a volume, a stateful workload, a restart
of the experiment service) and the measurement tasks' ClickHouse scratch
copies run in weekday daytime only. Spec-only and docs-only PRs (1, 9,
12, 17 and the results PRs) and the PRs that change nothing Argo CD
deploys (14, 16a) may merge at any time. Deploying tasks end
with `scripts/o11y-compare-measure.py --check` (from task 8 on; before
that, the check named in the task). No task touches Tetragon, Vector's
Tetragon pipeline, the SigNoz logs retention or the ClickHouse volume
size. Requirement numbers in brackets.

## Experiment A

- [x] 1. `docs(specs): observability-stack-choice open facts answered`:
      the six open facts of [design.md](design.md#open-facts-checked-in-task-1),
      answered in place, read-only (chart sources at their current
      versions, the product docs, `helm template`, the live SigNoz and
      Grafana APIs, `SHOW CREATE TABLE`); SigNoz's retention read through
      its API and recorded in design "Retention"; the design adjusted
      where an answer changes it, including Tempo's three backend
      queries with `flush_to_storage: false` and the ClickHouse caches
      and the place for task 4a (open facts 1 and 2). [2.2, 4.2, 5.3,
      6.1, 6.3] (#2185)
- [x] 2. `fix(alerts): never page on o11y-compare volumes or pods`:
      `PersistentVolumeNearlyFull` and `PersistentVolumeCriticallyFull`
      in `platform/kube-prometheus-stack/routes/alerts.yaml` leave out
      `namespace="o11y-compare"` next to `signoz`;
      `PodStuckNotRunningLongTerm` gets its first exclusion,
      `namespace="o11y-compare"`; promtool cases in `tests/prometheus/`
      (fires elsewhere, silent in `o11y-compare`). The broken-deploy
      pages stay. Before any experiment workload exists. Check: `ci`
      green; the rules loaded after the sync. [8.2] (#2187)
- [x] 3. `feat(dashboard): OpenTelemetry traces, logs and metrics`:
      `dashboard/internal/telemetry` (set-up, `AllowedKeys` from
      `allowed-keys.json`, the synthetic marker, the theme mapping), the
      spans of [design, Spans and attributes](design.md#spans-and-attributes)
      in the collector and web roles, `traceparent` on the push, the
      fan-out `slog.Handler` with `otelslog`, the Prometheus bridge; the
      Go tests of [design, Testability](design.md#testability); the
      `go.mod` additions pass govulncheck. With no
      `OTEL_EXPORTER_OTLP_ENDPOINT` nothing changes at run time, so the
      new image is safe before task 5. Check: `ci` green (dashboard job,
      coverage floor); the publish workflow builds and signs the image.
      [2.1, 2.2, 3.1-3.3, 8.3] (#2186)
- [x] 4. **live** `feat(o11y): o11y-compare stores and fan-out collector`:
      namespace `o11y-compare` (`restricted`);
      `clusters/homelab/platform/o11y-compare.yaml`; the two chart
      repositories in `sourceRepos` of
      `clusters/homelab/bootstrap/project-platform.yaml` (URLs from task
      1); `platform/o11y-compare/` (values for `opentelemetry-collector`,
      `loki`, `tempo` with the settings of
      [design, Components](design.md#components-in-o11y-compare), 30-day
      retention; `resources/`: the `Prometheus` `o11y-compare` with its
      `restricted` `securityContext`, the network policies,
      ServiceMonitors `otel-fanout` and `prometheus-o11y-compare` (label
      `release: kube-prometheus-stack`), the Grafana data-source
      ConfigMap); `enforce-default-deny` for the namespace in
      `90-enforcement.yaml`; the ingress rule on `signoz-otel-collector`;
      Grafana's egress to the three stores in `88-monitoring.yaml`; the
      Renovate `packageRule` holding the three charts and their images;
      `task render`; the `ci/` lists repo-policy asks for; the "Stack
      comparison" section of `docs/observability.md`. Before the merge:
      `helm template` of the three charts renders no cluster-scoped kind;
      CI Kyverno passes over the rendered pods; `kubectl apply
      --dry-run=server` of the rendered Deployments and StatefulSets,
      with `metadata.namespace` set to `homelab-dashboard` by `yq` (a
      `restricted` namespace, open fact 6), prints no PodSecurity
      warning; the containers and init containers of the live
      `monitoring/prometheus-kube-prometheus-stack-prometheus-0`, with the
      `o11y-compare` pod `securityContext`, the namespace
      `homelab-dashboard`, no status and no unresolvable volumes,
      dry-run the same way as a Pod with no PodSecurity warning or
      denial; one dry run per object, stopping at the first Kyverno
      rejection to fix the render (no retry loop: rejections count toward
      `KyvernoDenied`); ClickHouse's volume under 80% used; the bytes and rows of
      `signoz_traces` and `signoz_metrics` (the baseline) in the PR body.
      Check: the Application Synced and Healthy; the three stores Ready
      on their volumes; `otel-fanout` Ready; Grafana lists the three data
      sources and each answers its test; no alert firing that was not
      before. [2.1, 2.3, 5.5, 8.1, 8.2, 8.6, 12.1] (#2190)
- [x] 4a. `chore(signoz): query condition cache off for the query user`:
      `use_query_condition_cache = 0` (and `..._for_top_k = 0`) for the
      ClickHouse user SigNoz's query service connects as (`admin`,
      profile `default`), in `clickhouse.profiles` of
      `platform/signoz/values.yaml` (task 1), with no
      ClickHouse restart; weekday window, before task 5. Check:
      `SELECT getSetting('use_query_condition_cache')` as that user
      returns 0; the ClickHouse pod's start time unchanged; SigNoz's
      explorers answer. [6.3, 8.6] (#2189)
- [x] 5. **live** `feat(dashboard): send telemetry to otel-fanout`: the
      image of task 3 (digest in both Deployments),
      `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-fanout.o11y-compare.svc:4318`,
      `OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf`,
      `OTEL_RESOURCE_ATTRIBUTES` from the Downward API, memory limits
      +32Mi on each role with `GOMEMLIMIT` at 80%; egress to
      `otel-fanout:4318` in `56-homelab-dashboard.yaml`. Check: the
      PostSync smoke passes; within 15 minutes spans, log records and
      metrics of both services in Loki, Tempo, the `o11y-compare`
      Prometheus and SigNoz (Grafana Explore and SigNoz explorers), and
      `otelcol_exporter_send_failed_*` at 0; `homelab` probes stay up.
      [1.1, 2.1-2.3, 8.3, 8.6] (#2217)
- [x] 6. `feat(o11y): synthetic load generator for homelab-dashboard`:
      `platform/o11y-compare/loadgen/loadgen.py` and its Deployment
      (`LOADGEN_TARGET`, `LOADGEN_INTERVAL_S`, `LOADGEN_SEED`), the web
      role's ingress rule from `o11y-loadgen`, tests of the mix and the
      configuration rules; `ci/` lists; docs. Check: `app.synthetic=true`
      spans at one every 5 s in Tempo and SigNoz; the public figures
      unchanged. [1.2] (#2219)
- [x] 7. `feat(o11y): experiment A dashboards in Grafana and SigNoz`:
      `platform/o11y-compare/bench/queries.json` (M1-M3, L1-L4, T1-T5;
      SigNoz log bodies on `scope_name = 'homelab-dashboard'`, the
      no-cache flag on every SigNoz body),
      `scripts/o11y-dashboards-render.py`, the Grafana dashboard
      `o11y-compare-a` and its ConfigMap in `monitoring` (default
      folder), the SigNoz JSON and `scripts/o11y-signoz-dashboards.py`,
      run once after the merge; `tests/test_o11y_compare.py`
      (validation, renders equal to the committed files). Check: both
      dashboards open and every panel has data. [4, 6.3] (#2221)
- [x] 8. `feat(o11y): benchmark Job and measurement script`: `bench.py`
      and CronJob `o11y-bench` (suspended, `ci/non-backup-cronjobs.txt`);
      the Grafana service account `o11y-bench` (Viewer) and the SigNoz
      service account `o11y-bench` (role `signoz-viewer`) with its API
      key, created through their APIs by this task's
      run, in `platform/secrets/o11y-bench.sops.yaml` with its
      `.example`; the network policy rows for the bench (Grafana's
      ingress in `88-monitoring.yaml`, the SigNoz UI's in
      `platform/signoz/resources/network-policy.yaml`);
      `scripts/o11y-compare-measure.py` (`--check` with the completeness
      rule, the restart list and `suggested_window`; `--go-live-a`,
      `--go-live-b`, `--baseline`; `--disk` with its time and volume
      guards, the source check and `kubectl exec` to `clickhouse-client`,
      `--bench`, `--works`; `--out` accepted outside any work tree or
      git-ignored); `docs/runbooks/o11y-compare.md` (the procedure, the
      operator check, switching the experiment off with
      `OTEL_SDK_DISABLED=true`); the tests. Check: one benchmark Job on a
      1-hour window completes with every query answered on both and
      `cache: off`; `--check` prints the complete period so far.
      [5, 6, 7, 9.1, 12.2] (#2223)
- [x] 9. `docs(techradar): Loki and Tempo on trial for #801`: Loki moves
      from `hold` to `trial`, Tempo added in `trial`, both linked to #801;
      `apps/website/techradar/` regenerated. [12.3] (#2224)
- [x] 10. Measure experiment A, one session, after 72 hours of complete
      data counted from the later of tasks 5 and 6 going live, and at
      most 13 days after it, on `--check`'s `suggested_window`, `--disk`
      in weekday daytime: the
      [procedure](design.md#measurement-procedure-experiment-a), the
      operator check (pause), his feedback applied, the report in the
      results directory, then
      `docs(specs): observability-stack-choice experiment A results`
      (the figures in [design, Results](design.md#results)). [2.4, 4.3,
      5, 6, 7, 9] (#2434, #2442, #2487, #2491, #2488; shorter
      windows and no operator check, on his word: design Results)
- [x] 11. The operator's go on experiment B, asked in chat with report A.
      No go: tasks 12-18 move to a `deferred` issue with his reason and
      are removed here, then task 19. [10] (go 2026-12-21: Honeycomb in,
      SigNoz out of B, check on 2026-12-24)

## Experiment B (after the go of task 11)

The Grafana stack against Honeycomb; SigNoz is out of B (operator,
2026-12-21). Merge order: 12, 14, 16, 16a, 15, 17, 13, 15a, 18. Live:
15 (restarts both `homelab-dashboard` roles and `otel-fanout`; writes
resume into the existing Loki, Tempo and `o11y-compare` Prometheus
volumes) and 15a (restarts `otel-fanout`, adds `world` 443 egress and
two SOPS secrets). No task adds a volume or a stateful workload.

- [x] 12. `docs(specs): observability-stack-choice experiment B facts`:
      read-only, each answer with its source URL and date, in design
      "Open facts of experiment B, checked in task 12": the free plan's
      terms at the date (EU region, no card, events a month, retention,
      triggers, no SLO feature, BubbleUp, dataset and column limits);
      the ingest and configuration key types and the endpoints the
      configuration key reaches (queries, boards, derived columns,
      query results); whether the Query Data API or the Honeycomb MCP
      server's query tool works on the free plan, and with which key;
      how Honeycomb counts spans, span events, links, logs and metric
      data points, and the formula `--events` uses for metrics; OTTL
      `keep_keys` in the `resource`, `scope`, `span` and `spanevent`
      contexts and the exact status-message path at collector 0.166.0,
      and what `error_mode: propagate` does on a failed statement;
      Tempo 3.1.1 `compare()` through Grafana `/api/ds/query` and its
      response shape; dataset naming from `service.name`; whether a
      trigger-shaped query can be evaluated over a past range. The
      design adjusted in place. [11.2, 11.4, 11.6, 11.8, 11.9] (#2745)
- [x] 13. Operator, on 2026-12-24 (asked in chat at 08:00Z, earlier if
      he offers): the Honeycomb account (EU, free plan, no card), the
      environment `homelab-o11y`, the ingest and configuration keys and,
      optional, the MCP Management key (read scopes only), with the
      steps of [design, Honeycomb set-up](design.md#honeycomb-set-up);
      the keys go in his local secrets file as `HONEYCOMB_INGEST_KEY`,
      `HONEYCOMB_CONFIG_KEY` and `HONEYCOMB_MCP_KEY`, never in chat.
      [11.2, 11.10] (operator, 2026-12-22: keys early, Honeycomb live 2026-12-22)
- [x] 14. `feat(dashboard): fault switch for synthetic requests`:
      `DASHBOARD_FAULT` parser and matcher in
      `dashboard/internal/telemetry`, the delay and the 500s in the web
      middleware, the INFO `fault switch configured` record with start
      and end only; no fault attribute, metric or log line on the
      request path; tests (no fault without the header, outside the
      window, on a bad value; no span key added by a faulty request).
      Off without the variable, so the published image is safe before
      task 15; the PR changes nothing Argo CD deploys. [8.4, 11.4, 11.5] (#2744)
- [x] 15. **live** `feat(o11y): experiment B pipelines and fault window`,
      `scripts/pr-merge.sh` started Monday to Wednesday before 19:00Z,
      live between 2026-12-21 17:00Z and 2026-12-23 21:00Z: the
      `otlp_http/signoz` exporter removed, so the pipelines of
      [design, The fan-out collector](design.md#the-fan-out-collector)
      send each signal to its Grafana store only; `o11y-loadgen` back to
      one replica; `OTEL_SDK_DISABLED` removed from both roles; the
      image of task 14 in both Deployments;
      `DASHBOARD_FAULT=fr-light@2026-12-23T07:00:00Z/2026-12-23T13:00:00Z`
      on the web role; the HTTPRoute removes `X-Homelab-Synthetic`; the
      fan-out tests; docs. Not live by
      2026-12-23 21:00Z: the fallback of
      [design, The fault](design.md#the-fault). Check: the PostSync
      smoke passes and `homelab` probes stay up; the web pod logs one
      `fault switch configured` with the window's `start` and `end` (no
      such line: the image lacks task 14's code, bump the digest);
      within 15 minutes spans
      in Tempo, logs in Loki, metrics in the `o11y-compare` Prometheus;
      `otelcol_exporter_send_failed_*` at 0; `--check` runs; the go-live
      recorded as B's `--go-live-b`. [8.4, 8.6, 11.1, 11.4, 11.10] (#2758)
- [x] 15a. **live** `feat(o11y): send experiment B traces to Honeycomb`,
      on 2026-12-24 after task 13, live by 09:45Z: `otlp_http/honeycomb`
      with `transform/honeycomb` in its own pipeline (the generated
      `values-otel-fanout-honeycomb.yaml` from `allowed-keys.json`),
      Secret `o11y-compare/honeycomb` from
      `platform/secrets/o11y-honeycomb.sops.yaml`,
      `o11y-honeycomb-config.sops.yaml` and (if the key exists)
      `o11y-honeycomb-mcp.sops.yaml` outside every generator, sealed
      by the merge step that day as
      [design, Honeycomb set-up](design.md#honeycomb-set-up) says, with
      their `ci/secret-rotation.tsv` lines; `world` 443
      egress for `otel-fanout`; the allow-list CI test; a CI test that
      fails until every `secretKeyRef` of `values-otel-fanout.yaml` names
      a Secret and key a `platform/secrets` generator produces, so the
      pull request cannot merge without the sealed file; docs. Not live by
      09:45Z: the fallback of [design, The fault](design.md#the-fault).
      Check: spans in Honeycomb and Tempo; Honeycomb's dataset columns
      all in the allow-list (a column outside it: the pipeline turned
      off by a pull request, the operator told); then
      `scripts/o11y-honeycomb-board.py` run once, its URLs kept for the
      check list. [3.4, 8.6, 11.1, 11.2] (#2763)
- [x] 16. `feat(o11y): experiment B SLO dashboards and queries`:
      `platform/o11y-compare/bench/queries-b.json` (SLO panels S1-S6,
      hunt queries H1-H3, alert queries A1-A8), Grafana
      `o11y-compare-slo` and its ConfigMap in `monitoring`, the
      Honeycomb board body, `scripts/o11y-honeycomb-board.py` (board,
      derived columns, saved queries; run by task 15a), the bench for B
      (Grafana only in the cluster, `queries-b.json` in its ConfigMap);
      A's renders byte-identical; tests. Weekday window (Grafana and
      bench ConfigMaps). Check: the Grafana dashboard opens. [4.2, 6.1,
      11.3, 11.8] (#2747)
- [x] 16a. `feat(o11y): measurement for experiment B`:
      `scripts/o11y-compare-measure.py` for B without SigNoz (`--check`
      with Honeycomb apart, `--disk` without ClickHouse, `--bench` on
      `queries-b.json`, `--works` B items, the 59-day bound) and the new
      `--hunt`, `--slo`, `--alerts` and `--events`; the runbook's
      experiment B procedure and operator check with the BubbleUp steps;
      tests. Scripts and docs only, any time. [9, 11.3, 11.4, 11.6,
      11.8, 11.9] (#2751)
- [x] 17. `docs(techradar): Honeycomb on trial for #801`: the
      "Honeycomb and OBI" entry split, Honeycomb in `trial` linked to
      #801, OBI in `assess` linked to #734. After task 15. [12.3] (#2762)
- [x] 18. Measure experiment B, one session: after the hunt range ends,
      `--check`, the settings, `--hunt`, `--slo`, `--alerts` and the
      operator check of every row of B's list (pause); from `W1` + 1 h,
      in weekday daytime and at most 13 days after task 15 went live (or
      its follow-up), with `W1` at most 59 days after A's go-live or the
      Grafana-stack disk lines `invalid`: `--disk`, `--bench`, `--works`,
      `--events`; his feedback applied, the report in the results
      directory, then
      `docs(specs): observability-stack-choice experiment B results`.
      The [procedure](design.md#measurement-experiment-b). [9, 11] (#2799, #2870; 29 h window and the fault on 2026-12-23, on his word: design Results)
- [ ] 19. The operator's choice recorded in #801, the migration issue (and
      what happens to SigNoz, #2104 and #2153, and to `o11y-compare`)
      opened, the Renovate hold of task 4 removed or carried into that
      issue, task 4a's condition-cache setting reverted in its own
      weekday PR, the `o11y-bench` service accounts deleted in Grafana
      and SigNoz when `o11y-compare` goes
      ([switch-off](../../../docs/observability.md#stack-comparison)),
      #734 updated or closed; header `status: done`. [Out of
      scope: the migration itself]

## To settle at implementation

Layout facts found while planning tasks 4 to 8; they change where files
go, not what the experiment measures.

- One kustomization root per directory that ships a file. Kustomize
  refuses a `configMapGenerator` file outside the kustomization root, so
  `platform/o11y-compare/resources/`, `loadgen/` (`loadgen.py`), `bench/`
  (`bench.py`, `queries.json`) and `grafana/` (the dashboard JSON) are
  each their own kustomization root, rendered by `task render` to
  `deploy/platform/o11y-compare/<dir>`, and each is a path source of the
  `o11y-compare` Application, added by the task that creates it (4, 6, 8
  and 7). `resources/` sets no `namespace:` transformer: it holds the
  Grafana data-source ConfigMap in `monitoring`, so every object there
  names its own namespace.
- `otel-fanout` cannot boot in the kind job. It is an upstream chart
  source, which `scripts/render-deploy.sh` does not render into
  `deploy/`, and `scripts/ci/kind-preprod.sh` boots only the `deploy/`
  paths listed in `ci/kind-workloads.txt`. Only `o11y-loadgen` goes on
  that list (task 6). `otel-fanout` is proven by `helm template` of the
  committed values, Kyverno CI over the render of
  `scripts/ci/render_apps.py`, and task 4's one-object server dry runs
  in `homelab-dashboard`.
- Dashboard formats (task 7). SigNoz v0.153 keeps v2 dashboards (Perses,
  `schemaVersion: v6`) behind `/api/v2/dashboards`, and a panel takes
  exactly one query: T4's count and mean are two aggregations of one
  builder query, while Tempo needs two TraceQL metrics queries (one
  function each), sent in one `/api/ds/query` request, so `queries.json`
  holds Grafana `targets` as a list. SigNoz PromQL selects the dotted
  histogram names in the quoted form (`{"<name>.bucket"}`), as its v5
  `PromQuery` documents; the import after task 7 shows the series.
- Measurement counts (task 10). SigNoz's exporter retries a batch after a
  ClickHouse timeout that had in fact been written, so `signoz_index_v3` and
  `logs_v2` hold some items twice (up to 23% of one hour's spans on
  2026-12-09, while ClickHouse inserts timed out). SigNoz's items are
  therefore distinct items (`uniqExact(traceID, spanID)`; for logs
  `uniqExact(timestamp, trace_id, span_id, body)`), and `--disk` gives the
  duplicate rows apart: SigNoz's bytes per item include them, as its disk
  does. Tempo's TraceQL metrics stamp each step with its end, so the sample
  at `T` counts `[T - 1 h, T)`. `--min-hours` lowers the 72 h floor of
  `--window` only on the operator's word (2026-12-10: measure on the window
  available on 2026-12-11 08:00Z); the report names the window and what the
  shorter soak makes less certain.
