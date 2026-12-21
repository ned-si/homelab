#!/usr/bin/env python3
"""Measure the observability stack comparison (spec observability-stack-choice).

    KUBECONFIG=kubeconfig-homelab scripts/o11y-compare-measure.py --check \\
        --go-live-a <t> --out <dir>
    ... --disk  --window <W0>/<W1> --go-live-a <t> --baseline <file> --out <dir>
    ... --bench --window <W0>/<W1> --go-live-a <t> --out <dir>
    ... --works --window <W0>/<W1> --go-live-a <t> --out <dir>
    Experiment B: add --go-live-b <t> to each (--disk takes no --baseline), and
    ... --hunt   --range <H0>/<H1> --go-live-b <t> [--honeycomb-hunt <file>] --out <dir>
    ... --slo    --range <H0>/<H1> --go-live-b <t> [--honeycomb-sli <file>] --out <dir>
    ... --alerts --range <H0>/<H1> --go-live-b <t> [--honeycomb-alerts <file>] --out <dir>
    ... --events [--until <t>] --out <dir>

--check   per contender and signal: first and last hour with data, sent and
          failed counters, the complete periods (no failed send; logs and
          traces stored within 1% of sent), restarts of the pipeline pods
          (listed, never period-ending) and, in A, suggested_window. In B,
          Honeycomb's periods apart from its first sent hour
          (honeycomb_periods). Writes check.json.
--disk    bytes and items per contender and signal over the window (design
          "How disk is measured"): in A, ClickHouse scratch copies in
          database o11y_bench and SigNoz full footprints with their source
          check; Loki, Tempo and Prometheus volume and TSDB differences; in
          B, Honeycomb's spans sent. Monday to Friday 08:00-19:00Z; in A,
          ClickHouse volume under 80%. Writes disk.json.
--bench   runs one Job from cronjob/o11y-bench on the window (B: on
          queries-b.json), waits up to 60 min, records the nodes, their CPU
          and, in A, the ClickHouse query condition cache setting. Writes
          bench.json.
--works   the works-checklist items a script can answer. Writes works.json.
--hunt    B: the Grafana hunt of design "The hunt" over --range (H1-H3 of
          queries-b.json, then the group-by walk if compare() does not name
          the cause), each query timed; Honeycomb's rows copied from
          --honeycomb-hunt. Writes hunt.json.
--slo     B: both SLIs over --range from the o11y-compare Prometheus and
          from Tempo's spans, and Honeycomb's from --honeycomb-sli, with
          their agreement within 0.1 point. Writes slo.json.
--alerts  B: the A entries of queries-b.json at 60 s steps over --range:
          first and last true, minutes true inside and outside the live
          fault window; Honeycomb's rows from --honeycomb-alerts. Writes
          alerts.json.
          --range starts at or after --go-live-b and contains the live
          fault window. A failed query is an "error" row in the file, the
          others still run, and the exit is 1.
--events  B: what the whole homelab would send to Honeycomb in a month,
          from the main Prometheus (design "Events per month"). A counter
          with no samples is listed in "missing" and marks the totals
          partial. Writes events.json.

--out must be an existing directory git cannot commit (outside every work
tree, or git-ignored). --window needs a check.json in --out from --check.
Exit 2 on a bad input, 1 when a cluster step fails (named on stderr; files
already written stay, a rerun is safe). Every cluster call is kubectl with
--request-timeout; the Prometheus, Loki and Tempo APIs through the API
server's service proxy, ClickHouse (A only) through kubectl exec
clickhouse-client with the SQL on stdin. Tests set O11Y_MEASURE_NOW and
O11Y_MEASURE_KUBECTL.

Stdlib only. Runbook: docs/runbooks/o11y-compare.md.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOUR = 3600
DAY = 86400
SOAK_H = 72
MAX_AFTER_GO_LIVE = timedelta(days=13)
GRAFANA_STORES_KEEP = timedelta(days=59)
CHUNK_S = DAY
# Scratch copies of spans and records go in by this many hours: one INSERT of a
# day of spans passes the 1 GB max_memory_usage.
COPY_CHUNK_S = 6 * HOUR
TOLERANCE = 0.01
VOLUME_LIMIT = 0.80
DISK_DAYS = range(0, 5)
DISK_HOURS = (8, 19)
BENCH_WAIT_S = 3600
POLL_S = 15
REQUEST_TIMEOUT = "60s"
CH_MAX_EXECUTION_S = 600

SERVICES = ("homelab-dashboard-collector", "homelab-dashboard-web")
SERVICE_RE = "homelab-dashboard-.+"
PROM = "/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy"
O11Y_PROM = "/api/v1/namespaces/o11y-compare/services/prometheus-o11y-compare:9090/proxy"
LOKI = "/api/v1/namespaces/o11y-compare/services/loki:3100/proxy"
TEMPO = "/api/v1/namespaces/o11y-compare/services/tempo:3200/proxy"
CH = ("signoz", "chi-signoz-clickhouse-cluster-0-0-0", "clickhouse")
CH_PVC = "data-volumeclaim-template-chi-signoz-clickhouse-cluster-0-0-0"
NS = "o11y-compare"
WEB = ("homelab-dashboard", "homelab-dashboard-web")
DERIVED = r"metric_name LIKE 'signoz\\_%'"
KINDS = {"traces": "spans", "logs": "log_records", "metrics": "metric_points"}

# (contender, signal) -> exporter of otel-fanout, per experiment.
PAIRS = {
    "a": {("signoz", "traces"): "otlp_http/signoz", ("signoz", "logs"): "otlp_http/signoz",
          ("signoz", "metrics"): "otlp_http/signoz", ("grafana", "traces"): "otlp_http/tempo",
          ("grafana", "logs"): "otlp_http/loki", ("grafana", "metrics"): "otlp_http/prom"},
    "b": {("grafana", "traces"): "otlp_http/tempo", ("grafana", "logs"): "otlp_http/loki",
          ("grafana", "metrics"): "otlp_http/prom", ("honeycomb", "traces"): "otlp_http/honeycomb"},
}
HONEYCOMB = ("honeycomb", "traces")
# Pipeline pods whose restarts check.json lists: (namespace, pod regex). SigNoz is out of B.
GRAFANA_PODS = ("o11y-compare", "otel-fanout-.+|loki-0|tempo-0|prometheus-o11y-compare-0")
RESTART_PODS = {"a": (GRAFANA_PODS, ("signoz", "signoz-otel-collector-.+|chi-signoz-clickhouse-cluster-0-0-0")),
                "b": (GRAFANA_PODS,)}
GRAFANA_STORES = (("o11y-compare", "loki-0"), ("o11y-compare", "tempo-0"), ("o11y-compare", "prometheus-o11y-compare-0"))
STORE_PODS = {"a": (*GRAFANA_STORES, CH[:2]), "b": GRAFANA_STORES}
BENCH_QUERIES_B = "/app/queries-b.json"
QUERIES_B = Path(__file__).resolve().parent.parent / "platform" / "o11y-compare" / "bench" / "queries-b.json"
ALERT_STEP_S = 60
SLO_AGREE_POINTS = 0.1
# The hunt (design "The hunt"): found when both are named.
FOUND = (("app.lang", "fr"), ("app.theme", "light"))
HUNT_TOP = 5
# The walk's candidates: the string and boolean http.request keys of allowed-keys.json and
# the status code, alphabetical; the numeric ones (*_ms, *_bytes, *_s, counts) are left out.
WALK_CANDIDATES = ("app.lang", "app.synthetic", "app.template", "app.theme", "http.request.method",
                   "http.response.status_code", "http.route")
WALK_COVER, WALK_COMMON, WALK_LEVELS = 0.9, 0.5, 3
COMPARE = re.compile(r"^\{(?P<base>.+)\} \| compare\(\{(?P<bad>.+)\}, \d+\)$")
# Events per month (design "Events per month").
EVENTS_LIMIT = 20_000_000
POINTS_LIMIT = 100_000_000
LOG_SINKS = "signoz_pods|signoz_talos"
SCRAPES_A_DAY = 2880
MAIN_PROM_JOB = "kube-prometheus-stack-prometheus"
TRIGGERS_NOTE = "the free plan allows 2 triggers; the four burn pairs as real triggers need 8, one per window"
# Volume claim per Grafana-stack store: (name, PVC regex, Prometheus TSDB job regex).
VOLUMES = {"loki": ".+-loki-0", "tempo": ".+-tempo-0", "prometheus": ".+-prometheus-o11y-compare-0"}
FAULT = re.compile(r"^fr-light@(?P<start>[^/]+)/(?P<end>[^/]+)$")


class InputError(Exception):
    """Bad input: exit 2."""


class StepError(Exception):
    """A cluster step failed: exit 1, naming the step."""

    def __init__(self, step: str, detail: str):
        super().__init__(f"{step}: {detail}")
        self.step = step


# Time and inputs.

def now() -> datetime:
    text = os.environ.get("O11Y_MEASURE_NOW")
    return parse_time(text, "O11Y_MEASURE_NOW") if text else datetime.now(timezone.utc)


def parse_time(text: str | None, name: str) -> datetime:
    try:
        t = datetime.fromisoformat((text or "").replace("Z", "+00:00"))
    except ValueError:
        t = None
    if t is None or t.tzinfo is None:
        raise InputError(f"{name}: {text!r} is not an RFC 3339 time")
    return t.astimezone(timezone.utc)


def iso(t: datetime | None) -> str | None:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def ceil_hour(t: datetime) -> datetime:
    floor = t.replace(minute=0, second=0, microsecond=0)
    return floor if floor == t else floor + timedelta(hours=1)


def floor_hour(t: datetime) -> datetime:
    return t.replace(minute=0, second=0, microsecond=0)


def check_out(path: str | None) -> Path:
    """An existing directory that git could not commit."""
    if not path:
        raise InputError("--out: required")
    out = Path(path).expanduser().resolve()
    if not out.is_dir():
        raise InputError(f"--out: {out} is not an existing directory")
    inside = subprocess.run(["git", "-C", str(out), "rev-parse", "--is-inside-work-tree"],
                            capture_output=True, text=True)
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        if subprocess.run(["git", "-C", str(out), "check-ignore", "-q", "."]).returncode != 0:
            raise InputError(f"--out: {out} is in a git work tree and not git-ignored")
    return out


def parse_window(text: str, experiment: str, go_live: datetime, at: datetime,
                 check: dict, min_hours: int = SOAK_H) -> tuple[datetime, datetime]:
    if not text or "/" not in text:
        raise InputError("--window: <W0>/<W1> in RFC 3339 required")
    a, b = text.split("/", 1)
    w0, w1 = parse_time(a, "--window W0"), parse_time(b, "--window W1")
    if w0 != floor_hour(w0) or w1 != floor_hour(w1):
        raise InputError("--window: W0 and W1 must be whole hours")
    if w1 - w0 < timedelta(hours=min_hours):
        raise InputError(f"--window: shorter than {min_hours} h")
    if w1 > at - timedelta(hours=1):
        raise InputError(f"--window: W1 must be at least 1 h ago (now {iso(at)})")
    if w1 > go_live + MAX_AFTER_GO_LIVE:
        raise InputError(f"--window: W1 is more than 13 days after the go-live {iso(go_live)}")
    if check.get("experiment") != experiment or check.get("go_live") != iso(go_live):
        raise InputError("--window: check.json in --out is for another experiment or go-live; run --check again")
    inside = [p for p in check.get("periods") or [] if p.get("complete")
              and parse_time(p["start"], "period") <= w0 and w1 <= parse_time(p["end"], "period")]
    if not inside:
        raise InputError("--window: not inside a complete period of check.json")
    return w0, w1


def read_json(path: Path, name: str) -> dict:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise InputError(f"{name}: cannot read {path} ({e})") from None
    if not isinstance(doc, dict):
        raise InputError(f"{name}: {path} is not a JSON object")
    return doc


def parse_baseline(path: str | None) -> dict:
    """{"signoz_traces": {"bytes", "rows"}, "signoz_metrics": {...}, optional more of the same shape}."""
    if not path:
        raise InputError("--baseline: required for --disk")
    doc = read_json(Path(path), "--baseline")
    for db in ("signoz_traces", "signoz_metrics"):
        v = doc.get(db)
        if not isinstance(v, dict) or not all(isinstance(v.get(k), int) for k in ("bytes", "rows")):
            raise InputError(f"--baseline: {db} needs integer bytes and rows")
    return doc


def write(out: Path, name: str, doc: dict) -> Path:
    path = out / name
    path.write_text(json.dumps(doc, indent=2, sort_keys=True) + "\n")
    print(f"wrote {path}")
    return path


# Cluster access.

class Cluster:
    def __init__(self, kubectl: str | None = None):
        self.kubectl = kubectl or os.environ.get("O11Y_MEASURE_KUBECTL") or "kubectl"

    def run(self, step: str, args: list[str], stdin: str | None = None, timeout: str = REQUEST_TIMEOUT) -> str:
        cmd = [self.kubectl, f"--request-timeout={timeout}", *args]
        try:
            feed = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=CH_MAX_EXECUTION_S + 60, **feed)
        except (OSError, subprocess.SubprocessError) as e:
            raise StepError(step, f"kubectl failed: {e}") from None
        if r.returncode != 0:
            last = (r.stderr.strip().splitlines() or ["no message"])[-1]
            raise StepError(step, f"kubectl {' '.join(args[:3])} exited {r.returncode}: {last}")
        return r.stdout

    def get_json(self, step: str, args: list[str]) -> dict:
        try:
            return json.loads(self.run(step, args))
        except ValueError:
            raise StepError(step, "answer is not JSON") from None

    def raw(self, step: str, base: str, path: str, params: dict) -> dict:
        return self.get_json(step, ["get", "--raw", f"{base}{path}?{urllib.parse.urlencode(params)}"])

    # Main Prometheus.
    def prom(self, step: str, query: str, at: datetime, base: str = PROM) -> list[dict]:
        doc = self.raw(step, base, "/api/v1/query", {"query": query, "time": int(at.timestamp())})
        if doc.get("status") != "success":
            raise StepError(step, f"Prometheus: {doc.get('error')}")
        return doc["data"]["result"]

    def prom_value(self, step: str, query: str, at: datetime, base: str = PROM) -> float | None:
        result = self.prom(step, query, at, base)
        return float(result[0]["value"][1]) if result else None

    def prom_range(self, step: str, query: str, start: datetime, end: datetime) -> list[dict]:
        doc = self.raw(step, PROM, "/api/v1/query_range", {"query": query, "start": int(start.timestamp()),
                                                           "end": int(end.timestamp()), "step": HOUR})
        if doc.get("status") != "success":
            raise StepError(step, f"Prometheus: {doc.get('error')}")
        return doc["data"]["result"]

    def clickhouse(self, step: str, sql: str) -> list[list[str]]:
        ns, pod, container = CH
        out = self.run(step, ["-n", ns, "exec", "-i", pod, "-c", container, "--", "clickhouse-client",
                              f"--max_execution_time={CH_MAX_EXECUTION_S}", "--format=TSV"], stdin=sql,
                       timeout=f"{CH_MAX_EXECUTION_S + 30}s")
        lines = out.split("\n")
        if lines[-1] == "":
            lines.pop()
        # An empty line is a row with one empty value (an empty service.name counts).
        return [[tsv_value(v) for v in line.split("\t")] for line in lines]


TSV_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "0": "\0", "b": "\b", "f": "\f", "\\": "\\", "'": "'"}


def tsv_value(v: str) -> str:
    """One TSV field as ClickHouse wrote it, unescaped (engine_full quotes its paths as \\')."""
    return re.sub(r"\\(.)", lambda m: TSV_ESCAPES.get(m[1], m[0]), v)


# Counts.

def sent_query(kind: str, exporter: str, failed: bool, rng: str) -> str:
    metric = f"otelcol_exporter_{'send_failed' if failed else 'sent'}_{KINDS[kind]}"
    return f'sum(increase({metric}{{namespace="{NS}",exporter="{exporter}"}}[{rng}]))'


def chunks(start: datetime, end: datetime):
    t = start
    while t < end:
        nxt = min(t + timedelta(seconds=CHUNK_S), end)
        yield t, nxt
        t = nxt


def ch_time(t: datetime) -> str:
    return f"toDateTime64('{t.strftime('%Y-%m-%d %H:%M:%S')}', 9, 'UTC')"


def ns(t: datetime) -> int:
    return int(t.timestamp()) * 10**9


SERVICE_LIST = ", ".join(f"'{s}'" for s in SERVICES)
TRACES_WHERE = "serviceName IN ({s}) AND timestamp >= {a} AND timestamp < {b}"
LOGS_WHERE = "scope_name = 'homelab-dashboard' AND timestamp >= {a} AND timestamp < {b}"
# Distinct items, not rows: the SigNoz exporter retries a batch after a ClickHouse
# timeout that had in fact been written, and stores it twice.
TRACES_DISTINCT = "uniqExact(traceID, spanID)"
LOGS_DISTINCT = "uniqExact(timestamp, trace_id, span_id, body)"


def traces_where(start: datetime, end: datetime) -> str:
    return TRACES_WHERE.format(s=SERVICE_LIST, a=ch_time(start), b=ch_time(end))


def logs_where(start: datetime, end: datetime) -> str:
    return LOGS_WHERE.format(a=ns(start), b=ns(end))


def store_count(c: Cluster, contender: str, signal: str, start: datetime, end: datetime) -> int:
    """Items the store holds for [start, end) (design, the Items column)."""
    step = f"count {contender} {signal}"
    if contender == "signoz" and signal == "traces":
        return int(c.clickhouse(step, f"SELECT {TRACES_DISTINCT} FROM signoz_traces.signoz_index_v3 WHERE {traces_where(start, end)}")[0][0])
    if contender == "signoz" and signal == "logs":
        return int(c.clickhouse(step, f"SELECT {LOGS_DISTINCT} FROM signoz_logs.logs_v2 WHERE {logs_where(start, end)}")[0][0])
    total = 0.0
    for a, b in chunks(start, end):
        if signal == "logs":
            doc = c.raw(step, LOKI, "/loki/api/v1/query", {
                "query": f'sum(count_over_time({{service_name=~"{SERVICE_RE}"}}[{int((b - a).total_seconds())}s]))',
                "time": ns(b)})
            result = (doc.get("data") or {}).get("result") or []
            total += float(result[0]["value"][1]) if result else 0
        else:
            doc = c.raw(step, TEMPO, "/api/metrics/query_range", {
                "q": f'{{resource.service.name=~"{SERVICE_RE}"}} | count_over_time()',
                "start": int(a.timestamp()), "end": int(b.timestamp()), "step": f"{HOUR}s"})
            for s in doc.get("series") or []:
                for p in s.get("samples") or []:
                    # Tempo stamps each step with its end: the sample at T counts [T - 1 h, T).
                    if int(a.timestamp() * 1000) < int(p.get("timestampMs", 0)) <= int(b.timestamp() * 1000):
                        total += float(p.get("value") or 0)
    return int(round(total))


def counts_agree(store: int, sent: float) -> bool:
    return sent > 0 and abs(store - sent) <= TOLERANCE * sent


# --check.

def hourly(c: Cluster, query_for, pairs: dict, start: datetime, end: datetime, failed: bool) -> dict:
    """{(contender, signal): {hour_start: increase}} from one range query per signal."""
    out: dict = {pair: {} for pair in pairs}
    for kind in sorted({s for _, s in pairs}):
        series = c.prom_range(f"{'failed' if failed else 'sent'} {kind}", query_for(kind, failed),
                              start + timedelta(hours=1), end)
        by_exporter = {s["metric"].get("exporter"): s["values"] for s in series}
        for (contender, signal), exporter in pairs.items():
            if signal != kind:
                continue
            for t, v in by_exporter.get(exporter, []):
                out[(contender, signal)][datetime.fromtimestamp(float(t), timezone.utc) - timedelta(hours=1)] = float(v)
    return out


def _hourly_query(kind: str, failed: bool) -> str:
    metric = f"otelcol_exporter_{'send_failed' if failed else 'sent'}_{KINDS[kind]}"
    return f'sum by (exporter) (increase({metric}{{namespace="{NS}"}}[1h]))'


def restarts(c: Cluster, experiment: str, start: datetime, end: datetime) -> list[dict]:
    rng = f"{int((end - start).total_seconds())}s"
    out = []
    for ns_, pods in RESTART_PODS[experiment]:
        sel = f'namespace="{ns_}",pod=~"{pods}"'
        for r in c.prom("restarts", f"increase(kube_pod_container_status_restarts_total{{{sel}}}[{rng}]) > 0", end):
            m = r["metric"]
            reasons = c.prom("restarts", f'kube_pod_container_status_last_terminated_reason{{namespace="{ns_}",'
                                         f'pod="{m["pod"]}",container="{m.get("container", "")}"}} == 1', end)
            out.append({"namespace": ns_, "pod": m["pod"], "container": m.get("container"), "kind": "restart",
                        "count": round(float(r["value"][1])),
                        "reason": reasons[0]["metric"].get("reason") if reasons else None})
        for r in c.prom("restarts", f"max_over_time(kube_pod_start_time{{{sel}}}[{rng}])", end):
            started = datetime.fromtimestamp(float(r["value"][1]), timezone.utc)
            if start <= started < end:
                out.append({"namespace": ns_, "pod": r["metric"]["pod"], "kind": "start",
                            "at": iso(started), "reason": "pod created or recreated"})
    return sorted(out, key=lambda x: (x["namespace"], x["pod"], x["kind"]))


def periods(bad_hours: set, start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    out, t, ps = [], start, None
    while t < end:
        if t in bad_hours:
            if ps is not None:
                out.append((ps, t))
            ps = None
        elif ps is None:
            ps = t
        t += timedelta(hours=1)
    if ps is not None and ps < end:
        out.append((ps, end))
    return out


def run_check(c: Cluster, experiment: str, go_live: datetime, at: datetime) -> dict:
    pairs = PAIRS[experiment]
    start, end = ceil_hour(go_live), floor_hour(at)
    doc = {"experiment": experiment, "go_live": iso(go_live), "now": iso(at), "range": [iso(start), iso(end)],
           "pairs": [], "periods": [], "restarts": [], "suggested_window": None}
    if end <= start:
        doc["note"] = "less than one whole hour since the go-live"
        return doc
    sent = hourly(c, _hourly_query, pairs, start, end, failed=False)
    failed = hourly(c, _hourly_query, pairs, start, end, failed=True)
    rng = f"{int((end - start).total_seconds())}s"
    for (contender, signal), exporter in sorted(pairs.items()):
        hours = sorted(h for h, v in sent[(contender, signal)].items() if v > 0)
        doc["pairs"].append({
            "contender": contender, "signal": signal, "exporter": exporter,
            "first_point": iso(hours[0]) if hours else None,
            "last_point": iso(hours[-1] + timedelta(hours=1)) if hours else None,
            "sent": c.prom_value("sent", sent_query(signal, exporter, False, rng), end) or 0,
            "failed": c.prom_value("failed", sent_query(signal, exporter, True, rng), end) or 0,
        })
    # Honeycomb can send nothing before the signup: it never ends the Grafana stack's periods.
    stack = {k: v for k, v in pairs.items() if k != HONEYCOMB}
    bad = {h for pair, series in failed.items() if pair in stack for h, v in series.items() if v > 0}
    for ps, pe in periods(bad, start, end):
        doc["periods"].append(period_counts(c, stack, ps, pe))
    if HONEYCOMB in pairs:
        hours = sorted(h for h, v in sent[HONEYCOMB].items() if v > 0)
        hc_bad = {h for h, v in failed[HONEYCOMB].items() if v > 0}
        doc["honeycomb_periods"] = [period_counts(c, {HONEYCOMB: pairs[HONEYCOMB]}, ps, pe)
                                    for ps, pe in periods(hc_bad, hours[0], end)] if hours else []
    doc["restarts"] = restarts(c, experiment, start, end)
    if experiment == "a":
        doc["suggested_window"], doc["complete_at"] = suggest(doc["periods"], go_live, end)
    return doc


def period_counts(c: Cluster, pairs: dict, ps: datetime, pe: datetime) -> dict:
    rng = f"{int((pe - ps).total_seconds())}s"
    counts, complete = [], True
    for (contender, signal), exporter in sorted(pairs.items()):
        if signal == "metrics":
            continue
        sent = c.prom_value("period sent", sent_query(signal, exporter, False, rng), pe) or 0
        # Honeycomb's storage is not readable: its spans are held against Tempo's.
        store_contender = "grafana" if contender == "honeycomb" else contender
        stored = store_count(c, store_contender, signal, ps, pe)
        ok = counts_agree(stored, sent)
        complete &= ok
        counts.append({"contender": contender, "signal": signal, "sent": sent, "stored": stored, "agree": ok})
    return {"start": iso(ps), "end": iso(pe), "hours": int((pe - ps).total_seconds() // HOUR),
            "complete": complete, "counts": counts}


def suggest(found: list[dict], go_live: datetime, end: datetime):
    latest = go_live + MAX_AFTER_GO_LIVE
    for p in found:
        w0 = parse_time(p["start"], "period")
        w1 = w0 + timedelta(hours=SOAK_H)
        if p["complete"] and parse_time(p["end"], "period") >= w1 and w1 <= latest:
            return {"w0": iso(w0), "w1": iso(w1), "window": f"{iso(w0)}/{iso(w1)}"}, None
    last = found[-1] if found else None
    if last and last["complete"] and last["end"] == iso(end):
        reach = parse_time(last["start"], "period") + timedelta(hours=SOAK_H)
    else:
        reach = end + timedelta(hours=SOAK_H)
    return None, iso(reach) if reach <= latest else None


# Experiment B's fault window.

def fault_window(c: Cluster) -> tuple[datetime, datetime]:
    dep = c.get_json("fault window", ["-n", WEB[0], "get", "deployment", WEB[1], "-o", "json"])
    for container in dep["spec"]["template"]["spec"]["containers"]:
        for e in container.get("env") or []:
            if e.get("name") == "DASHBOARD_FAULT":
                m = FAULT.match(e.get("value") or "")
                if not m:
                    raise InputError(f"DASHBOARD_FAULT {e.get('value')!r} is not fr-light@<start>/<end>")
                return parse_time(m["start"], "DASHBOARD_FAULT"), parse_time(m["end"], "DASHBOARD_FAULT")
    raise InputError(f"no DASHBOARD_FAULT on deployment {WEB[1]}")


def check_b_window(c: Cluster, w0: datetime, w1: datetime) -> None:
    fs, fe = fault_window(c)
    if not (w0 <= fs and fe <= w1):
        raise InputError(f"--window does not contain the fault window {iso(fs)}/{iso(fe)}")


# --disk.

def disk_allowed(at: datetime) -> str | None:
    """None when --disk may run now, else the next time it may start."""
    if at.weekday() in DISK_DAYS and DISK_HOURS[0] <= at.hour < DISK_HOURS[1]:
        return None
    t = at.replace(minute=0, second=0, microsecond=0)
    while True:
        t += timedelta(hours=1)
        if t.weekday() in DISK_DAYS and t.hour == DISK_HOURS[0]:
            return iso(t)


def clickhouse_volume(c: Cluster, at: datetime) -> float:
    sel = f'namespace="signoz",persistentvolumeclaim="{CH_PVC}"'
    v = c.prom_value("clickhouse volume", f"kubelet_volume_stats_used_bytes{{{sel}}} / "
                                          f"kubelet_volume_stats_capacity_bytes{{{sel}}}", at)
    if v is None:
        raise StepError("clickhouse volume", f"no kubelet_volume_stats for {CH_PVC}")
    return v


def copy_chunks(where, w0: datetime, w1: datetime) -> list[str]:
    out, t = [], w0
    while t < w1:
        nxt = min(t + timedelta(seconds=COPY_CHUNK_S), w1)
        out.append(where(t, nxt))
        t = nxt
    return out


def scratch_tables(w0: datetime, w1: datetime) -> dict:
    """Group -> [(scratch table, source table, SELECT filter)], design "ClickHouse scratch copies"."""
    s0, s1 = int(w0.timestamp()), int(w1.timestamp())
    m0, m1 = s0 * 1000, s1 * 1000
    groups = {
        "signoz_traces": [
            ("signoz_index_v3", "signoz_traces.signoz_index_v3", copy_chunks(traces_where, w0, w1)),
            ("signoz_error_index_v2", "signoz_traces.signoz_error_index_v2", copy_chunks(traces_where, w0, w1)),
            ("traces_v3_resource", "signoz_traces.traces_v3_resource",
             "fingerprint IN (SELECT DISTINCT resource_fingerprint FROM o11y_bench.signoz_index_v3) "
             f"AND seen_at_ts_bucket_start >= {s0 - 1800} AND seen_at_ts_bucket_start < {s1}"),
        ],
        "signoz_span_metrics": [
            ("time_series_v4_derived", "signoz_metrics.time_series_v4",
             f"{DERIVED} AND (resource_attrs['service.name'] IN ({SERVICE_LIST}) OR "
             f"JSONExtractString(labels, 'service.name') IN ({SERVICE_LIST})) "
             f"AND unix_milli >= {m0 - HOUR * 1000} AND unix_milli < {m1}"),
            ("samples_v4_derived", "signoz_metrics.samples_v4",
             f"{DERIVED} AND fingerprint IN (SELECT DISTINCT fingerprint FROM o11y_bench.time_series_v4_derived) "
             f"AND unix_milli >= {m0} AND unix_milli < {m1}"),
        ],
        "signoz_logs": [
            ("logs_v2", "signoz_logs.logs_v2", copy_chunks(logs_where, w0, w1)),
            ("logs_v2_resource", "signoz_logs.logs_v2_resource",
             "fingerprint IN (SELECT DISTINCT resource_fingerprint FROM o11y_bench.logs_v2) "
             f"AND seen_at_ts_bucket_start >= {s0 - 1800} AND seen_at_ts_bucket_start < {s1}"),
        ],
        "signoz_metrics": [
            ("time_series_v4", "signoz_metrics.time_series_v4",
             f"NOT {DERIVED} AND resource_attrs['service.name'] IN ({SERVICE_LIST}) "
             f"AND unix_milli >= {m0 - HOUR * 1000} AND unix_milli < {m1}"),
            ("samples_v4", "signoz_metrics.samples_v4",
             f"NOT {DERIVED} AND fingerprint IN (SELECT DISTINCT fingerprint FROM o11y_bench.time_series_v4) "
             f"AND unix_milli >= {m0} AND unix_milli < {m1}"),
        ],
    }
    return groups


def scratch_engine(engine: str, engine_full: str) -> str:
    """The source's engine without Replicated, and its SETTINGS (TTL left out)."""
    name = engine.removeprefix("Replicated")
    args = ""
    m = re.match(r"^\w+\((?P<args>[^)]*)\)", engine_full)
    if m and engine.startswith("Replicated"):
        rest = [a.strip() for a in m["args"].split(",")][2:]
        args = ", ".join(a for a in rest if a)
    settings = engine_full.split(" SETTINGS ", 1)[1] if " SETTINGS " in engine_full else ""
    return f"{name}({args})" + (f" SETTINGS {settings}" if settings else "")


def copy_group(c: Cluster, tables: list[tuple[str, str, str]]) -> dict:
    out = {"tables": {}, "bytes": 0, "rows": 0}
    for scratch, source, wheres in tables:
        db, name = source.split(".")
        (engine, engine_full), = c.clickhouse(f"scratch {scratch}", "SELECT engine, engine_full FROM system.tables "
                                                                    f"WHERE database = '{db}' AND name = '{name}'")
        c.clickhouse(f"scratch {scratch}", f"CREATE TABLE o11y_bench.{scratch} AS {source} "
                                           f"ENGINE = {scratch_engine(engine, engine_full)}")
        for where in [wheres] if isinstance(wheres, str) else wheres:
            c.clickhouse(f"scratch {scratch}", f"INSERT INTO o11y_bench.{scratch} SELECT * FROM {source} "
                                               f"WHERE {where} SETTINGS max_memory_usage = 1000000000")
        c.clickhouse(f"scratch {scratch}", f"OPTIMIZE TABLE o11y_bench.{scratch} FINAL")
        ((b, r),) = c.clickhouse(f"scratch {scratch}", "SELECT sum(bytes_on_disk), sum(rows) FROM system.parts "
                                                       f"WHERE database = 'o11y_bench' AND table = '{scratch}' AND active")
        out["tables"][scratch] = {"bytes": int(b), "rows": int(r)}
        out["bytes"] += int(b)
        out["rows"] += int(r)
    return out


def db_size(c: Cluster, db: str, table: str | None = None) -> dict:
    where = f"database = '{db}'" + (f" AND table = '{table}'" if table else "")
    ((b, r),) = c.clickhouse(f"size {db}", f"SELECT sum(bytes_on_disk), sum(rows) FROM system.parts WHERE {where} AND active")
    return {"bytes": int(b), "rows": int(r)}


def other_sources(c: Cluster) -> dict:
    traces = {r[0] for r in c.clickhouse("source check", "SELECT DISTINCT serviceName FROM signoz_traces.signoz_index_v3")}
    metrics = {r[0] for r in c.clickhouse(
        "source check", f"SELECT DISTINCT resource_attrs['service.name'] FROM signoz_metrics.time_series_v4 WHERE NOT {DERIVED}")}
    return {"signoz_traces": sorted(traces - set(SERVICES)), "signoz_metrics": sorted(metrics - set(SERVICES))}


def full_footprint(c: Cluster, db: str, baseline: dict, extra: list[str], items_all: float,
                   items_window: float, item: str) -> dict:
    now_size = db_size(c, db)
    line = {"bytes": now_size["bytes"] - baseline[db]["bytes"], "rows": now_size["rows"] - baseline[db]["rows"],
            "item": item, "items_held": items_all, "items_window": items_window}
    line["bytes_per_item"] = line["bytes"] / items_all if items_all else None
    line["window_bytes"] = line["bytes_per_item"] * items_window if line["bytes_per_item"] is not None else None
    if extra:
        line["invalid"] = f"other sources: {', '.join(repr(e) for e in extra)}"
        print(f"{db} full footprint invalid: {line['invalid']}", file=sys.stderr)
    return line


def per_item(line: dict) -> dict:
    if isinstance(line.get("bytes"), (int, float)) and line.get("items"):
        line["bytes_per_item"] = line["bytes"] / line["items"]
    return line


def volume_diff(c: Cluster, store: str, w0: datetime, w1: datetime) -> float | None:
    q = f'sum(kubelet_volume_stats_used_bytes{{namespace="{NS}",persistentvolumeclaim=~"{VOLUMES[store]}"}})'
    a, b = c.prom_value(f"volume {store}", q, w0), c.prom_value(f"volume {store}", q, w1)
    return None if a is None or b is None else b - a


def run_disk(c: Cluster, experiment: str, w0: datetime, w1: datetime, go_live_a: datetime,
             baseline: dict | None, at: datetime) -> dict:
    rng = f"{int((w1 - w0).total_seconds())}s"
    doc: dict = {"experiment": experiment, "window": f"{iso(w0)}/{iso(w1)}", "measured_at": iso(at), "lines": {}}
    lines = doc["lines"]
    if experiment == "a":
        signoz_disk(c, lines, w0, w1, go_live_a, baseline, at)
    invalid = None
    if experiment == "b" and w1 > go_live_a + GRAFANA_STORES_KEEP:
        invalid = (f"W1 is more than 59 days after the go-live of A ({iso(go_live_a)}): "
                   "the Grafana stores keep 60 days (#2488)")
    loki_items = store_count(c, "grafana", "logs", w0, w1)
    tempo_items = store_count(c, "grafana", "traces", w0, w1)
    lines["loki"] = per_item({"bytes": volume_diff(c, "loki", w0, w1), "items": loki_items, "item": "log records"})
    lines["tempo"] = per_item({"bytes": volume_diff(c, "tempo", w0, w1), "items": tempo_items, "item": "spans"})
    job = 'job=~".*prometheus-o11y-compare.*"'
    blocks = [c.prom_value("prometheus tsdb", f"sum(prometheus_tsdb_storage_blocks_bytes{{{job}}})", t) for t in (w0, w1)]
    lines["prometheus"] = per_item({
        "bytes": None if None in blocks else blocks[1] - blocks[0],
        "items": c.prom_value("sent", sent_query("metrics", "otlp_http/prom", False, rng), w1) or 0,
        "item": "metric points sent",
        "wal_bytes": c.prom_value("prometheus tsdb", f"sum(prometheus_tsdb_wal_storage_size_bytes{{{job}}})", w1),
        "head_chunks_bytes": c.prom_value("prometheus tsdb", f"sum(prometheus_tsdb_head_chunks_storage_size_bytes{{{job}}})", w1),
        "head_samples_appended": c.prom_value("prometheus tsdb", f"sum(increase(prometheus_tsdb_head_samples_appended_total{{{job}}}[{rng}]))", w1),
        "volume_bytes": volume_diff(c, "prometheus", w0, w1),
    })
    if experiment == "b":
        lines["honeycomb"] = {"bytes": None, "note": "vendor storage, not visible",
                              "items": c.prom_value("sent", sent_query("traces", "otlp_http/honeycomb", False, rng), w1),
                              "item": "spans sent"}
    if invalid:
        for k in ("loki", "tempo", "prometheus"):
            lines[k]["invalid"] = invalid
    return doc


def signoz_disk(c: Cluster, lines: dict, w0: datetime, w1: datetime, go_live_a: datetime,
                baseline: dict, at: datetime) -> None:
    """Experiment A's SigNoz lines: scratch copies, full footprints and the shared databases."""
    rng = f"{int((w1 - w0).total_seconds())}s"
    signoz_points = c.prom_value("sent", sent_query("metrics", "otlp_http/signoz", False, rng), w1) or 0
    c.clickhouse("drop o11y_bench", "DROP DATABASE IF EXISTS o11y_bench")
    try:
        c.clickhouse("create o11y_bench", "CREATE DATABASE IF NOT EXISTS o11y_bench")
        for group, tables in scratch_tables(w0, w1).items():
            try:
                lines[group] = copy_group(c, tables)
            except StepError as e:
                print(f"{group}: {e}", file=sys.stderr)
                lines[group] = {"error": str(e)}
        if "bytes" in lines.get("signoz_traces", {}):
            spans = int(c.clickhouse("items", f"SELECT {TRACES_DISTINCT} FROM o11y_bench.signoz_index_v3")[0][0])
            lines["signoz_traces"].update(items=spans, item="spans", duplicate_rows=(
                lines["signoz_traces"]["tables"]["signoz_index_v3"]["rows"] - spans))
        if "bytes" in lines.get("signoz_logs", {}):
            records = int(c.clickhouse("items", f"SELECT {LOGS_DISTINCT} FROM o11y_bench.logs_v2")[0][0])
            lines["signoz_logs"].update(items=records, item="log records", duplicate_rows=(
                lines["signoz_logs"]["tables"]["logs_v2"]["rows"] - records))
        if "bytes" in lines.get("signoz_metrics", {}):
            lines["signoz_metrics"].update(items=signoz_points, item="metric points sent",
                                           samples_v4_rows=lines["signoz_metrics"]["tables"]["samples_v4"]["rows"])
        if "bytes" in lines.get("signoz_span_metrics", {}):
            lines["signoz_span_metrics"].update(
                samples_v4_rows=lines["signoz_span_metrics"]["tables"]["samples_v4_derived"]["rows"],
                note="derived by signozspanmetrics, no counterpart; part of SigNoz's traces-only footprint")
        for line in lines.values():
            per_item(line)
    finally:
        c.clickhouse("drop o11y_bench", "DROP DATABASE IF EXISTS o11y_bench")
    extra = other_sources(c)
    spans_all = int(c.clickhouse("items", f"SELECT {TRACES_DISTINCT} FROM signoz_traces.signoz_index_v3 WHERE serviceName IN ({SERVICE_LIST})")[0][0])
    held_rng = f"{int((at - go_live_a).total_seconds())}s"
    points_all = c.prom_value("sent", sent_query("metrics", "otlp_http/signoz", False, held_rng), at) or 0
    lines["signoz_traces_full"] = full_footprint(c, "signoz_traces", baseline, extra["signoz_traces"],
                                                 spans_all, lines.get("signoz_traces", {}).get("items", 0), "spans")
    metrics_full = full_footprint(c, "signoz_metrics", baseline, extra["signoz_metrics"], points_all,
                                  signoz_points, "metric points sent")
    metrics_full["note"] = "includes the derived span-metric series"
    lines["signoz_metrics_full"] = metrics_full
    shared = {"signoz_meter": db_size(c, "signoz_meter"), "signoz_metrics.metadata": db_size(c, "signoz_metrics", "metadata"),
              "signoz_metadata": db_size(c, "signoz_metadata")}
    for k, v in shared.items():
        base = baseline.get(k)
        v["growth_bytes"] = v["bytes"] - base["bytes"] if isinstance(base, dict) and "bytes" in base else None
        v["note"] = "shared with every other source"
    lines["shared"] = shared


# --bench.

def run_bench(c: Cluster, experiment: str, w0: datetime, w1: datetime, at: datetime) -> dict:
    poll_s, wait_s = POLL_S, BENCH_WAIT_S
    name = f"o11y-bench-{at.strftime('%Y%m%d%H%M%S')}"
    job = c.get_json("bench job", ["-n", NS, "create", "job", name, "--from=cronjob/o11y-bench",
                                   "--dry-run=client", "-o", "json"])
    for container in job["spec"]["template"]["spec"]["containers"]:
        env = [e for e in container.get("env") or [] if e.get("name") != "BENCH_WINDOW"]
        container["env"] = env + [{"name": "BENCH_WINDOW", "value": f"{iso(w0)}/{iso(w1)}"}]
        if experiment == "b":
            container["env"] = [e for e in container["env"] if e.get("name") != "BENCH_QUERIES"] + [
                {"name": "BENCH_QUERIES", "value": BENCH_QUERIES_B}]
    c.run("bench job", ["-n", NS, "create", "-f", "-"], stdin=json.dumps(job))
    status: dict = {}
    for _ in range(max(1, int(wait_s / max(poll_s, 1e-9)))):
        status = c.get_json("bench wait", ["-n", NS, "get", "job", name, "-o", "json"]).get("status") or {}
        if status.get("succeeded") or status.get("failed"):
            break
        time.sleep(poll_s)
    else:
        raise StepError("bench wait", f"job {name} not finished after {wait_s / 60:.0f} min")
    lines = []
    for line in c.run("bench log", ["-n", NS, "logs", f"job/{name}"]).splitlines():
        try:
            lines.append(json.loads(line))
        except ValueError:
            continue
    pods = c.get_json("bench pod", ["-n", NS, "get", "pods", "-l", f"job-name={name}", "-o", "json"]).get("items") or []
    nodes = {f"{n}/{p}": node_of(c, n, p) for n, p in STORE_PODS[experiment]}
    started = parse_time(status.get("startTime") or iso(at), "job start")
    ended = parse_time(status.get("completionTime") or iso(now()), "job end")
    rng = f"{max(60, int((ended - started).total_seconds()))}s"
    cpu = {}
    for r in c.prom("node cpu", f"1 - avg by (instance) (rate(node_cpu_seconds_total{{mode=\"idle\"}}[{rng}]))", ended):
        cpu[r["metric"].get("instance")] = round(float(r["value"][1]), 4)
    names = {r["metric"].get("instance"): r["metric"].get("nodename") for r in c.prom("node cpu", "node_uname_info", ended)}
    final = next((x for x in reversed(lines) if x.get("msg") == "done"), {})
    doc = {
        "job": name, "window": f"{iso(w0)}/{iso(w1)}", "succeeded": bool(status.get("succeeded")),
        "started": iso(started), "ended": iso(ended),
        "bench_node": pods[0]["spec"].get("nodeName") if pods else None, "store_nodes": nodes,
        "node_cpu": {names.get(i, i): v for i, v in cpu.items()},
        "cache": final.get("cache"), "summaries": [x for x in lines if "summary" in x],
        "failed": final.get("failed"), "runs": sum(1 for x in lines if "round" in x),
        "errors": [x for x in lines if x.get("level") == "ERROR"],
    }
    if experiment == "a":
        condition = c.clickhouse("query condition cache", "SELECT getSetting('use_query_condition_cache'), "
                                                          "getSetting('use_query_condition_cache_for_top_k')")[0]
        off = final.get("cache") == "off" and all(v in ("0", "false") for v in condition)
        doc.update(use_query_condition_cache=condition[0], use_query_condition_cache_for_top_k=condition[1],
                   cache="off" if off else "on")
    return doc


def node_of(c: Cluster, ns_: str, pod: str) -> str | None:
    return (c.get_json("store nodes", ["-n", ns_, "get", "pod", pod, "-o", "json"]).get("spec") or {}).get("nodeName")


# --works.

def arrivals(c: Cluster, experiment: str, w0: datetime, w1: datetime) -> list[dict]:
    rng = f"{int((w1 - w0).total_seconds())}s"
    arrive = []
    for (contender, signal), exporter in sorted(PAIRS[experiment].items()):
        failed = c.prom_value("works failed", sent_query(signal, exporter, True, rng), w1) or 0
        row = {"contender": contender, "signal": signal, "failed": failed}
        if signal != "metrics":
            sent = c.prom_value("works sent", sent_query(signal, exporter, False, rng), w1) or 0
            stored = store_count(c, "grafana" if contender == "honeycomb" else contender, signal, w0, w1)
            row.update(sent=sent, stored=stored, agree=counts_agree(stored, sent))
        row["ok"] = failed == 0 and row.get("agree", True)
        arrive.append(row)
    return arrive


def run_works(c: Cluster, experiment: str, w0: datetime, w1: datetime, bench: dict | None,
              hunt: dict | None = None, alerts: dict | None = None) -> dict:
    arrive = arrivals(c, experiment, w0, w1)
    summaries = {(s["summary"], s["contender"]): s for s in (bench or {}).get("summaries") or []}
    if experiment == "b":
        return {"experiment": "b", "window": f"{iso(w0)}/{iso(w1)}", "items": works_b(arrive, summaries, hunt, alerts)}

    def answered(qid):
        got = [summaries.get((qid, k)) for k in ("grafana", "signoz")]
        return all(g and not g["failed"] and g["rows"] for g in got)

    def same_rows(qid):
        g, s = summaries.get((qid, "grafana")), summaries.get((qid, "signoz"))
        return bool(g and s and g["rows"] == s["rows"])

    items = {
        "1_every_signal_arrives": {"ok": all(r["ok"] for r in arrive), "rows": arrive},
        "2_panels_render": {"ok": None, "by": "operator", "panel_queries": [
            {"id": k[0], "contender": k[1], "rows": v["rows"], "errors": v["errors"], "failed": v["failed"]}
            for k, v in sorted(summaries.items())]},
        "3_trace_to_logs": {"ok": None, "by": "operator"},
        "4_search_and_filter_same_rows": {"ok": same_rows("L3") and same_rows("L4") if summaries else None,
                                          "L3": same_rows("L3"), "L4": same_rows("L4")},
        "5_span_attributes_and_trace_id": {"ok": all(answered(q) for q in ("T3", "T4", "T5")) if summaries else None},
        "6_complete_no_refusal_restarts_listed": {
            "ok": all(r["failed"] == 0 for r in arrive), "window": f"{iso(w0)}/{iso(w1)}",
            "restarts": restarts(c, experiment, w0, w1)},
        "7_operator_check": {"ok": None, "by": "operator"},
    }
    if not summaries:
        items["note"] = "no bench.json in --out: run --bench first for items 4 and 5"
    return {"experiment": experiment, "window": f"{iso(w0)}/{iso(w1)}", "items": items}


def works_b(arrive: list[dict], summaries: dict, hunt: dict | None, alerts: dict | None) -> dict:
    """B's items (design "Measurement, experiment B", step 9) from bench.json, hunt.json and alerts.json."""
    contenders = (hunt or {}).get("contenders") or {}
    grafana_alerts = (alerts or {}).get("grafana") or []
    items = {
        "1_every_signal_arrives": {"ok": all(r["ok"] for r in arrive), "rows": arrive},
        "slo_dashboards": {"ok": None, "by": "operator", "panel_queries": [
            {"id": k[0], "contender": k[1], "rows": v["rows"], "errors": v["errors"], "failed": v["failed"]}
            for k, v in sorted(summaries.items()) if k[0].startswith("S")]},
        "hunt_found": {"ok": (contenders.get("grafana") or {}).get("found") if hunt else None,
                       **{k: v.get("found") for k, v in contenders.items()}},
        "alert_queries_answered": {
            "ok": bool(grafana_alerts) and all(r["answered"] for r in grafana_alerts) if alerts else None,
            "grafana": len(grafana_alerts), "honeycomb": ((alerts or {}).get("honeycomb") or {}).get("source"),
            "triggers": TRIGGERS_NOTE},
        "7_operator_check": {"ok": None, "by": "operator"},
    }
    missing = [f for f, d in (("bench.json", summaries), ("hunt.json", hunt), ("alerts.json", alerts)) if not d]
    if missing:
        items["note"] = f"not in --out: {', '.join(missing)}"
    return items


# Experiment B's queries, ranges and contender files.

def queries_b() -> dict:
    """queries-b.json by id."""
    return {q["id"]: q for q in read_json(QUERIES_B, "queries-b.json")["queries"]}


def parse_range(text: str | None, at: datetime) -> tuple[datetime, datetime]:
    if not text or "/" not in text:
        raise InputError("--range: <H0>/<H1> in RFC 3339 required")
    a, b = text.split("/", 1)
    h0, h1 = parse_time(a, "--range H0"), parse_time(b, "--range H1")
    if h0 != floor_hour(h0) or h1 != floor_hour(h1):
        raise InputError("--range: H0 and H1 must be whole hours")
    if not h0 < h1 <= at:
        raise InputError(f"--range: needs H0 < H1 <= now ({iso(at)})")
    return h0, h1


def check_range(h0: datetime, h1: datetime, go_live_b: datetime, fault: tuple[datetime, datetime]) -> None:
    if h0 < go_live_b:
        raise InputError(f"--range: H0 before --go-live-b {iso(go_live_b)}")
    if not (h0 <= fault[0] and fault[1] <= h1):
        raise InputError(f"--range does not contain the fault window {iso(fault[0])}/{iso(fault[1])}")


def attempt(errors: list[dict], fn, *args):
    """One query of --hunt, --slo or --alerts: a failed step is recorded and the others still run."""
    try:
        return fn(*args)
    except StepError as e:
        errors.append({"step": e.step, "error": str(e)})
        print(f"error: step {e}", file=sys.stderr)
        return None


def read_contender(path: str | None, name: str, need: str) -> dict | None:
    """A file of Honeycomb rows the session (through MCP) or the operator recorded, copied as is."""
    if not path:
        return None
    doc = read_json(Path(path), name)
    if doc.get("source") not in ("mcp", "operator") or not isinstance(doc.get(need), list):
        raise InputError(f"{name}: needs source \"mcp\" or \"operator\" and a list {need}")
    return doc


def read_sli(path: str | None) -> dict | None:
    if not path:
        return None
    doc = read_json(Path(path), "--honeycomb-sli")
    ok = all(isinstance(doc.get(k), (int, float)) and 0 <= doc[k] <= 1 for k in ("availability", "latency"))
    if doc.get("source") not in ("mcp", "operator") or not ok:
        raise InputError("--honeycomb-sli: needs source \"mcp\" or \"operator\", availability and latency in [0, 1]")
    return doc


def tempo_instant(c: Cluster, step: str, q: str, h0: datetime, h1: datetime) -> list[dict]:
    doc = c.raw(step, TEMPO, "/api/metrics/query", {"q": q, "start": int(h0.timestamp()), "end": int(h1.timestamp())})
    return doc.get("series") or []


def series_total(series: list[dict]) -> float:
    return sum(float(s.get("value") or 0) for s in series)


def label_value(v: dict) -> tuple[str, str]:
    """A Tempo label value as (text, TraceQL literal)."""
    if "stringValue" in v:
        text = v["stringValue"]
        text = text[1:-1] if len(text) > 1 and text[0] == text[-1] == '"' else text
        return text, json.dumps(text)
    for k in ("boolValue", "intValue", "doubleValue"):
        if k in v:
            text = str(v[k]).lower() if k == "boolValue" else str(v[k])
            return text, text
    return "nil", "nil"


def labels_of(series: dict) -> dict:
    return {lb["key"]: label_value(lb.get("value") or {}) for lb in series.get("labels") or []}


def plain(key: str) -> str:
    return key.removeprefix("span.")


def found_in(named: list[tuple[str, str]]) -> bool:
    return all(f in named for f in FOUND)


# --hunt.

def rank_compare(series: list[dict]) -> list[dict]:
    """compare()'s attributes by selection share minus baseline share, "nil" left out (open fact 6)."""
    counts: dict = {"selection": {}, "baseline": {}}
    totals: dict = {"selection_total": {}, "baseline_total": {}}
    for s in series:
        labels = labels_of(s)
        kind = labels.pop("__meta_type", ("", ""))[0]
        if len(labels) != 1:
            continue
        ((key, (text, _)),) = labels.items()
        value = float(s.get("value") or 0)
        if kind in totals:
            totals[kind][key] = value
        elif kind in counts and text != "nil":
            counts[kind][(key, text)] = value

    def share(kind, key, text):
        total = totals[f"{kind}_total"].get(key) or 0
        return counts[kind].get((key, text), 0) / total if total else 0

    ranked = [{"attribute": plain(k), "value": t, "difference": round(share("selection", k, t) - share("baseline", k, t), 6)}
              for k, t in set(counts["selection"]) | set(counts["baseline"])]
    return sorted(ranked, key=lambda r: (-r["difference"], r["attribute"], r["value"]))


def group_counts(series: list[dict], key: str) -> dict:
    out = {}
    for s in series:
        labels = labels_of(s)
        if key in labels:
            out[labels[key]] = out.get(labels[key], 0) + float(s.get("value") or 0)
    return out


def run_hunt(c: Cluster, h0: datetime, h1: datetime, honeycomb: dict | None) -> dict:
    q = queries_b()
    s0, s1 = int(h0.timestamp()), int(h1.timestamp())
    rows: list[dict] = []
    errors: list[dict] = []

    def timed(step, base, path, params, query):
        t = time.monotonic()
        doc = attempt(errors, c.raw, f"hunt {step}", base, path, params)
        rows.append({"step": step, "api": path, "query": query, "ms": round((time.monotonic() - t) * 1000, 1), "named": []})
        if doc is None:
            rows[-1]["error"] = errors[-1]["error"]
        return doc or {}

    h1q = q["H1"]["grafana"]["targets"][0]
    doc = timed("H1", TEMPO, "/api/search", {"q": h1q["query"], "start": s0, "end": s1, "limit": h1q["limit"]}, h1q["query"])
    rows[-1]["rows"] = len(doc.get("traces") or [])
    h2q = q["H2"]["grafana"]["targets"][0]["query"]
    doc = timed("H2", TEMPO, "/api/metrics/query", {"q": h2q, "start": s0, "end": s1}, h2q)
    top = rank_compare(doc.get("series") or [])[:HUNT_TOP]
    rows[-1]["named"] = top
    found_at = 2 if found_in([(r["attribute"], r["value"]) for r in top]) else None
    h3q = q["H3"]["grafana"]["targets"][0]
    doc = timed("H3", LOKI, "/loki/api/v1/query_range", {
        "query": h3q["expr"], "start": ns(h0), "end": ns(h1), "limit": h3q["maxLines"], "direction": h3q["direction"]},
        h3q["expr"])
    rows[-1]["rows"] = sum(len(r.get("values") or []) for r in (doc.get("data") or {}).get("result") or [])
    found_by = "compare" if found_at else None
    if not found_at:
        m = COMPARE.match(h2q)
        if not m:
            raise InputError("queries-b.json: H2 is not <selector> | compare({<bad>}, <n>)")
        if walk(timed, rows, m["base"], m["bad"], s0, s1):
            found_at, found_by = len(rows), "walk"
    until = rows[:found_at] if found_at else rows
    grafana = {"queries": rows, "found": bool(found_at), "found_by": found_by, "queries_until_found": found_at,
               "ms_until_found": round(sum(r["ms"] for r in until), 1) if found_at else None,
               "ms_total": round(sum(r["ms"] for r in rows), 1)}
    return {"range": f"{iso(h0)}/{iso(h1)}", "found_when": [f"{k}={v}" for k, v in FOUND], "errors": errors,
            "note": "ms: the kubectl call through the API server's service proxy, kubectl start included",
            "contenders": {"grafana": grafana,
                           **({"honeycomb": honeycomb} if honeycomb else {})}}


def walk(timed, rows: list[dict], base: str, bad: str, s0: int, s1: int) -> bool:
    """The group-by walk of design "The hunt"; True when it fixes both FOUND values."""
    fixed: dict = {}
    for level in range(1, WALK_LEVELS + 1):
        for attr in WALK_CANDIDATES:
            if attr in fixed:
                continue
            where = "".join(f" && span.{k}={lit}" for k, (_, lit) in fixed.items())
            by = f" | count_over_time() by (span.{attr})"
            got = []
            for which, sel in (("bad", f"{{{base} && ({bad}){where}}}{by}"), ("all", f"{{{base}{where}}}{by}")):
                doc = timed(f"walk {level} {attr} {which}", TEMPO, "/api/metrics/query", {"q": sel, "start": s0, "end": s1}, sel)
                got.append(group_counts(doc.get("series") or [], f"span.{attr}"))
            bad_n, all_n = got
            bad_sum, all_sum = sum(bad_n.values()), sum(all_n.values())
            pick = next((v for v, n in sorted(bad_n.items(), key=lambda x: -x[1]) if v[0] != "nil" and bad_sum
                         and n / bad_sum >= WALK_COVER and all_sum and all_n.get(v, 0) / all_sum < WALK_COMMON), None)
            if pick:
                fixed[attr] = pick
                rows[-1]["named"] = [{"attribute": attr, "value": pick[0]}]
                break
        else:
            return False
        if found_in([(k, v[0]) for k, v in fixed.items()]):
            return True
    return False


# --slo.

def instant_over(expr: str, secs: int) -> str:
    """S1/S2's 5-minute rate ratio as one ratio of increases over the range."""
    return re.sub(r"\brate\(", "increase(", expr).replace("[5m]", f"[{secs}s]")


def run_slo(c: Cluster, h0: datetime, h1: datetime, honeycomb: dict | None) -> dict:
    q = queries_b()
    secs = int((h1 - h0).total_seconds())
    errors: list[dict] = []

    def spans_of(step, qid, target):
        series = attempt(errors, tempo_instant, c, step, q[qid]["grafana"]["targets"][target]["query"], h0, h1)
        return None if series is None else series_total(series)

    metrics = {sli: attempt(errors, c.prom_value, f"slo {sli} metrics",
                            instant_over(q[qid]["grafana"]["targets"][0]["expr"], secs), h1, O11Y_PROM)
               for sli, qid in (("availability", "S1"), ("latency", "S2"))}
    spans_all = spans_of("slo spans", "A5", 1)
    bad = {sli: spans_of(f"slo {sli} spans", qid, 0) for sli, qid in (("availability", "A5"), ("latency", "A7"))}
    spans = {sli: 1 - n / spans_all if spans_all and n is not None else None for sli, n in bad.items()}
    values = {"grafana_metrics": metrics, "grafana_spans": spans}
    if honeycomb:
        values["honeycomb"] = {k: honeycomb[k] for k in ("availability", "latency")}
    agreement = []
    for a, b in (("grafana_metrics", "grafana_spans"), ("honeycomb", "grafana_metrics"), ("honeycomb", "grafana_spans")):
        for sli in ("availability", "latency"):
            x, y = (values.get(a) or {}).get(sli), (values.get(b) or {}).get(sli)
            diff = abs(x - y) * 100 if x is not None and y is not None else None
            agreement.append({"sli": sli, "a": a, "b": b, "difference_points": round(diff, 4) if diff is not None else None,
                              "agree": diff <= SLO_AGREE_POINTS + 1e-9 if diff is not None else None})
    return {"range": f"{iso(h0)}/{iso(h1)}", "objective": 0.995, "values": values,
            "spans": {"all": spans_all, **{f"bad_{k}": v for k, v in bad.items()}},
            "honeycomb_source": honeycomb.get("source") if honeycomb else None, "agreement": agreement, "errors": errors}


# --alerts.

def seconds(text: str) -> int:
    m = re.fullmatch(r"(\d+)([mh])", text)
    if not m:
        raise InputError(f"queries-b.json: window {text!r} is not <n>m or <n>h")
    return int(m[1]) * (60 if m[2] == "m" else HOUR)


def condition_minutes(c: Cluster, entry: dict, h0: datetime, h1: datetime) -> set[int]:
    doc = c.raw(f"alerts {entry['id']}", O11Y_PROM, "/api/v1/query_range", {
        "query": entry["grafana"]["targets"][0]["expr"], "start": int(h0.timestamp()),
        "end": int(h1.timestamp()) - ALERT_STEP_S, "step": ALERT_STEP_S})
    if doc.get("status") != "success":
        raise StepError(f"alerts {entry['id']}", f"Prometheus: {doc.get('error')}")
    return {int(float(t)) for s in doc["data"]["result"] for t, v in s.get("values") or [] if v != "NaN"}


def counts_minutes(c: Cluster, entry: dict, h0: datetime, h1: datetime) -> set[int]:
    alert = entry["alert"]
    windows = [seconds(w) for w in alert["windows"]]
    start, end = int(h0.timestamp()), int(h1.timestamp())
    per = []
    for target in entry["grafana"]["targets"][:2]:
        doc = c.raw(f"alerts {entry['id']}", TEMPO, "/api/metrics/query_range", {
            "q": target["query"], "start": start - max(windows), "end": end, "step": f"{ALERT_STEP_S}s"})
        by_t: dict = {}
        for s in doc.get("series") or []:
            for p in s.get("samples") or []:
                t = int(p.get("timestampMs", 0)) // 1000
                by_t[t] = by_t.get(t, 0) + float(p.get("value") or 0)
        per.append(by_t)
    bad, total = per
    true = set()
    for t in range(start, end, ALERT_STEP_S):
        # Tempo stamps each step with its end: the window ending at t holds the samples in (t - w, t].
        over = []
        for w in windows:
            a = sum(v for k, v in bad.items() if t - w < k <= t)
            b = sum(v for k, v in total.items() if t - w < k <= t)
            over.append(b > 0 and a / b > alert["threshold"])
        if all(over):
            true.add(t)
    return true


def run_alerts(c: Cluster, h0: datetime, h1: datetime, fault: tuple[datetime, datetime], honeycomb: dict | None) -> dict:
    fs, fe = (int(t.timestamp()) for t in fault)
    rows, errors = [], []
    for entry in (e for e in queries_b().values() if "alert" in e):
        alert = entry["alert"]
        fn = condition_minutes if alert["kind"] == "condition" else counts_minutes
        got = attempt(errors, fn, c, entry, h0, h1)
        true = sorted(got or ())
        inside = sum(1 for t in true if fs <= t < fe)
        rows.append({"id": entry["id"], "title": entry["title"], "kind": alert["kind"], "threshold": alert["threshold"],
                     "windows": alert["windows"], "answered": got is not None,
                     **({} if got is not None else {"error": errors[-1]["error"]}),
                     "first_true": iso(datetime.fromtimestamp(true[0], timezone.utc)) if true else None,
                     "last_true": iso(datetime.fromtimestamp(true[-1], timezone.utc)) if true else None,
                     "minutes_true_inside": inside, "minutes_true_outside": len(true) - inside})
    return {"range": f"{iso(h0)}/{iso(h1)}", "fault_window": f"{iso(fault[0])}/{iso(fault[1])}", "step_s": ALERT_STEP_S,
            "note": "true at a minute when both windows are over the threshold; the rule's for: 2m is left out",
            "grafana": rows, "honeycomb": honeycomb, "errors": errors}


# --events.

def run_events(c: Cluster, until: datetime, at: datetime) -> dict:
    day_end = at.replace(hour=0, minute=0, second=0, microsecond=0)
    week, day = f"{7 * DAY}s", f"{DAY}s"
    span_7d = f"{iso(until - timedelta(days=7))}/{iso(until)}"
    span_day = f"{iso(until - timedelta(days=1))}/{iso(until)}"
    span_prom = f"{iso(day_end - timedelta(days=1))}/{iso(day_end)}"
    missing: list[dict] = []

    def need(line: str, rng: str, value: float | None) -> float:
        # A stalled or renamed counter must not shrink the estimate in silence.
        if not value:
            missing.append({"line": line, "range": rng})
            print(f"warning: --events: {line} has no samples over {rng}; the totals are partial", file=sys.stderr)
        return value or 0

    def by_sink(rng, span):
        q = f'sum by (component_id) (increase(vector_component_sent_events_total{{component_id=~"{LOG_SINKS}"}}[{rng}]))'
        got = {r["metric"].get("component_id"): float(r["value"][1]) for r in c.prom("events logs", q, until)}
        return {sink: need(f"logs {sink}", span, got.get(sink)) for sink in LOG_SINKS.split("|")}

    def tetragon(rng, span):
        q = f'sum(increase(vector_log_events_total{{exported_namespace="tetragon"}}[{rng}]))'
        return need("logs tetragon", span, c.prom_value("events tetragon", q, until))

    sent_7d, sent_day = by_sink(week, span_7d), by_sink(day, span_day)
    tet_7d, tet_day = tetragon(week, span_7d), tetragon(day, span_day)
    logs = {"window_7d": span_7d, "last_day": span_day,
            "sent_7d": sent_7d, "sent_last_day": sent_day, "tetragon_7d": tet_7d, "tetragon_last_day": tet_day,
            "month_7d": sum(sent_7d.values()) * 30 / 7, "month_last_day": sum(sent_day.values()) * 30,
            "tetragon_month_7d": tet_7d * 30 / 7, "tetragon_month_last_day": tet_day * 30}
    spans_day = need("spans otlp_http/tempo", span_prom,
                     c.prom_value("events spans", sent_query("traces", "otlp_http/tempo", False, day), day_end))
    spans = {"day": span_prom, "sent_day": spans_day, "month": spans_day * 30,
             "note": "homelab-dashboard is the only traced service; the load generator's requests are included"}
    samples = need("metrics samples", span_prom, c.prom_value(
        "events metrics", f'sum(increase(prometheus_tsdb_head_samples_appended_total{{job="{MAIN_PROM_JOB}"}}[{day}]))', day_end))
    buckets = need("metrics bucket series", iso(day_end),
                   c.prom_value("events metrics", 'count({__name__=~".+_bucket"})', day_end))
    metrics = {"day": spans["day"], "samples_day": samples, "bucket_series": buckets, "limit": POINTS_LIMIT,
               "upper_month": samples * 30, "lower_month": (samples - buckets * SCRAPES_A_DAY) * 30,
               "note": "upper: every sample, buckets and recording rules included; lower: one point per histogram"}
    totals = {}
    for basis in ("7d", "last_day"):
        with_t = logs[f"month_{basis}"] + spans["month"]
        without_t = with_t - logs[f"tetragon_month_{basis}"]
        totals[basis] = {k: {"month": v, "share": v / EVENTS_LIMIT, "over": v > EVENTS_LIMIT, "partial": bool(missing)}
                         for k, v in (("with_tetragon", with_t), ("without_tetragon", without_t))}
    return {"measured_at": iso(at), "until": iso(until), "events_limit": EVENTS_LIMIT, "logs": logs, "spans": spans,
            "metrics": metrics, "totals": totals, "missing": missing}


# Entry point.

B_MODES = ("hunt", "slo", "alerts", "events")


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n", 1)[1])
    mode = p.add_mutually_exclusive_group(required=True)
    for m in ("check", "disk", "bench", "works", *B_MODES):
        mode.add_argument(f"--{m}", action="store_true")
    p.add_argument("--window", help="<W0>/<W1>, RFC 3339, whole hours (--disk, --bench, --works)")
    p.add_argument("--range", help="<H0>/<H1>, RFC 3339, whole hours: the hunt range (--hunt, --slo, --alerts)")
    p.add_argument("--go-live-a", help="RFC 3339: the later of the syncs of tasks 5 and 6")
    p.add_argument("--go-live-b", help="RFC 3339: the sync of task 15 (experiment B; also --hunt, --slo, --alerts)")
    p.add_argument("--min-hours", type=int, default=SOAK_H,
                   help=f"shortest --window in hours (default {SOAK_H}, the spec's soak; lower only on the operator's word)")
    p.add_argument("--baseline", help="JSON with signoz_traces and signoz_metrics bytes and rows (--disk, A)")
    p.add_argument("--honeycomb-hunt", help="JSON {source, queries, ...}: Honeycomb's hunt rows (--hunt)")
    p.add_argument("--honeycomb-sli", help="JSON {source, availability, latency}: Honeycomb's SLIs (--slo)")
    p.add_argument("--honeycomb-alerts", help="JSON {source, rows, ...}: Honeycomb's alert rows (--alerts)")
    p.add_argument("--until", help="RFC 3339: end of the 7 days of logs (--events; default start of the UTC day)")
    p.add_argument("--out", help="results directory, git-ignored or outside any work tree")
    return p.parse_args(argv)


def run_b_mode(c: Cluster, args, at: datetime) -> int:
    out = check_out(args.out)
    if args.events:
        until = parse_time(args.until, "--until") if args.until else at.replace(hour=0, minute=0, second=0, microsecond=0)
        if until > at:
            raise InputError(f"--until: after now ({iso(at)})")
        write(out, "events.json", run_events(c, until, at))
        return 0
    h0, h1 = parse_range(args.range, at)
    go_live_b = parse_time(args.go_live_b, "--go-live-b")
    fault = fault_window(c)
    check_range(h0, h1, go_live_b, fault)
    if args.hunt:
        doc = run_hunt(c, h0, h1, read_contender(args.honeycomb_hunt, "--honeycomb-hunt", "queries"))
        write(out, "hunt.json", doc)
    elif args.slo:
        doc = run_slo(c, h0, h1, read_sli(args.honeycomb_sli))
        write(out, "slo.json", doc)
    else:
        doc = run_alerts(c, h0, h1, fault, read_contender(args.honeycomb_alerts, "--honeycomb-alerts", "rows"))
        write(out, "alerts.json", doc)
    return 1 if doc["errors"] else 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    c = Cluster()
    try:
        at = now()
        if any(getattr(args, m) for m in B_MODES):
            return run_b_mode(c, args, at)
        go_live_a = parse_time(args.go_live_a, "--go-live-a")
        go_live_b = parse_time(args.go_live_b, "--go-live-b") if args.go_live_b else None
        experiment = "b" if go_live_b else "a"
        go_live = go_live_b or go_live_a
        out = check_out(args.out)
        if args.check:
            write(out, "check.json", run_check(c, experiment, go_live, at))
            return 0
        baseline = None
        if args.disk:
            baseline = parse_baseline(args.baseline) if experiment == "a" else None
            later = disk_allowed(at)
            if later:
                raise InputError(f"--disk runs Monday to Friday 08:00-19:00Z only; it may start at {later}")
        check = read_json(out / "check.json", "check.json")
        if not 1 <= args.min_hours <= SOAK_H:
            raise InputError(f"--min-hours: between 1 and {SOAK_H}")
        w0, w1 = parse_window(args.window, experiment, go_live, at, check, args.min_hours)
        if experiment == "b":
            check_b_window(c, w0, w1)
        if args.disk:
            if experiment == "a":
                used = clickhouse_volume(c, at)
                if used >= VOLUME_LIMIT:
                    raise InputError(f"--disk: the ClickHouse volume is {used:.1%} used (limit {VOLUME_LIMIT:.0%})")
            write(out, "disk.json", run_disk(c, experiment, w0, w1, go_live_a, baseline, at))
        elif args.bench:
            write(out, "bench.json", run_bench(c, experiment, w0, w1, at))
        else:
            found = {n: read_json(out / n, n) if (out / n).exists() else None
                     for n in ("bench.json", "hunt.json", "alerts.json")}
            write(out, "works.json", run_works(c, experiment, w0, w1, found["bench.json"],
                                               found["hunt.json"], found["alerts.json"]))
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except StepError as e:
        print(f"error: step {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
