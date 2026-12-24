"""platform/o11y-compare: the comparison's stores and collector (spec observability-stack-choice, Testability)."""
from __future__ import annotations

import contextlib
import http.server
import importlib.util
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent / "platform" / "o11y-compare"
STORE = {"traces": "otlp_http/tempo", "logs": "otlp_http/loki", "metrics": "otlp_http/prom"}


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text())


def docs(name: str) -> list[dict]:
    return [d for d in yaml.safe_load_all((ROOT / name).read_text()) if d]


def keys(node) -> set[str]:
    """Every mapping key anywhere under node."""
    if isinstance(node, dict):
        return set(node) | {k for v in node.values() for k in keys(v)}
    if isinstance(node, list):
        return {k for v in node for k in keys(v)}
    return set()


def test_prometheus_scrapes_evaluates_and_sends_nothing():
    (prom,) = [d for d in docs("resources/prometheus.yaml") if d["kind"] == "Prometheus"]
    spec = prom["spec"]
    for k in ("alerting", "ruleSelector", "ruleNamespaceSelector", "serviceMonitorSelector",
              "podMonitorSelector", "probeSelector", "scrapeConfigNamespaceSelector", "remoteWrite",
              "additionalScrapeConfigs", "additionalAlertManagerConfigs"):
        assert k not in spec, k
    # The one selector matches no object; it only makes the operator manage the config (otlp settings).
    assert spec["scrapeConfigSelector"] == {"matchLabels": {"homelab.lilalala.com/o11y-compare-scrape": "none"}}
    assert spec["enableOTLPReceiver"] is True
    assert spec["enableRemoteWriteReceiver"] is False


def test_no_grafana_alerting_provisioned():
    for f in sorted((ROOT / "resources").glob("*.yaml")):
        for d in docs(f"resources/{f.name}"):
            labels = (d.get("metadata") or {}).get("labels") or {}
            assert "grafana_alert" not in labels, f.name
            if d.get("kind") != "ConfigMap" or labels.get("grafana_datasource") != "1":
                continue
            for body in d["data"].values():
                prov = yaml.safe_load(body)
                assert {"apiVersion", "datasources"} <= set(prov) <= {"apiVersion", "datasources", "deleteDatasources"}
                for ds in prov["datasources"]:
                    if ds["type"] in ("loki", "prometheus"):
                        assert ds["jsonData"]["manageAlerts"] is False, ds["name"]


def test_prometheus_datasources_sort_after_the_main_one():
    # Grafana picks the first Prometheus source by name for a dashboard without a saved one.
    names = []
    for d in docs("resources/grafana-datasources.yaml"):
        for body in (d.get("data") or {}).values():
            names += [ds["name"] for ds in yaml.safe_load(body)["datasources"] if ds["type"] == "prometheus"]
    assert names
    for name in names:
        assert name.casefold() > "prometheus", name


def test_tempo_has_no_generator_and_no_remote_write():
    values = load("values-tempo.yaml")
    assert values["tempo"]["metricsGenerator"]["enabled"] is False
    assert "remote_write" not in keys(values)
    assert "remote_write" not in values["config"] and "metrics_generator" not in values["config"]


def test_loki_answers_nothing_from_a_results_cache():
    values = load("values-loki.yaml")
    assert values["loki"]["query_range"]["cache_results"] is False
    assert values["resultsCache"]["enabled"] is False and values["chunksCache"]["enabled"] is False


@pytest.mark.parametrize("signal", sorted(STORE))
def test_fanout_sends_each_signal_to_its_store_only(signal):
    config = load("values-otel-fanout.yaml")["config"]
    pipe = config["service"]["pipelines"][signal]
    assert pipe["receivers"] == ["otlp"]
    assert pipe["exporters"] == [STORE[signal]]
    assert pipe["processors"] == ["memory_limiter", "batch"]


def test_fanout_exporters_are_the_three_stores_and_honeycomb_with_own_queues():
    config = load("values-otel-fanout.yaml")["config"]
    exporters = {k: v for k, v in config["exporters"].items() if v is not None}
    assert set(exporters) == {*STORE.values(), "otlp_http/honeycomb"}
    for name, e in exporters.items():
        assert e["sending_queue"]["enabled"] is True and e["sending_queue"]["queue_size"] == 1000, name
        assert e["retry_on_failure"]["max_elapsed_time"] == "10m", name
        assert "storage" not in e["sending_queue"], name
    assert set(config["service"]["pipelines"]) == {*STORE, "traces/honeycomb"}


# Requirement 3.4: keys that identify a visitor never reach Honeycomb.
FORBIDDEN = ("client.address", "client.port", "source.address", "network.peer.address", "user_agent.original",
             "url.full", "url.query", "http.request.header.*", "enduser.*", "user.*", "session.id")
KEEP_KEYS = re.compile(r"^keep_keys\((\w+)\.attributes, \[(.*)\]\)$")
STATUS_CLEAR = 'set(span.status.message, "")'


def _allowed() -> dict:
    return json.loads((REPO / "dashboard/internal/telemetry/allowed-keys.json").read_text())


def _merged(base, over):
    """Helm's merge of two value files: maps merge, everything else is replaced."""
    if isinstance(base, dict) and isinstance(over, dict):
        return {**base, **{k: _merged(base.get(k), v) for k, v in over.items()}}
    return over


def _fanout_config() -> dict:
    return _merged(load("values-otel-fanout.yaml"), load("values-otel-fanout-honeycomb.yaml"))["config"]


def forbidden_keys(allowed: dict) -> list[str]:
    every = set(allowed["resource"]) | {k for keys in allowed["spans"].values() for k in keys}
    return sorted(k for k in every
                  if any(k.startswith(f[:-1]) if f.endswith("*") else k == f for f in FORBIDDEN))


def honeycomb_errors(config: dict, allowed: dict) -> list[str]:
    """Every way the Honeycomb pipeline could send a key outside allowed-keys.json."""
    errors = []
    pipe = config["service"]["pipelines"].get("traces/honeycomb") or {}
    if pipe.get("receivers") != ["otlp"] or pipe.get("exporters") != ["otlp_http/honeycomb"]:
        errors.append("traces/honeycomb: not otlp to otlp_http/honeycomb")
    processors = pipe.get("processors") or []
    if processors[-1:] != ["transform/honeycomb"] or processors.count("transform/honeycomb") != 1:
        errors.append(f"traces/honeycomb: transform/honeycomb is not the last processor of {processors}")
    other = [n for n, p in config["service"]["pipelines"].items()
             if n != "traces/honeycomb" and "otlp_http/honeycomb" in p.get("exporters", [])]
    if other:
        errors.append(f"{other}: otlp_http/honeycomb outside traces/honeycomb")
    transform = config["processors"].get("transform/honeycomb") or {}
    if transform.get("error_mode") != "propagate":
        errors.append("transform/honeycomb: error_mode is not propagate")
    groups = transform.get("trace_statements") or []
    if set(transform) != {"error_mode", "trace_statements"} or any(set(g) != {"context", "statements"} for g in groups):
        errors.append("transform/honeycomb: something besides error_mode and the four statement groups")
    resource, span = render.honeycomb_keys(allowed)
    want = {"resource": (set(resource), []), "scope": (set(), []), "span": (set(span), [STATUS_CLEAR]),
            "spanevent": (set(), [])}
    contexts = [g.get("context") for g in groups]
    if sorted(contexts) != sorted(want):
        errors.append(f"transform/honeycomb: contexts {contexts} are not one each of {sorted(want)}")
    for g in groups:
        keys, rest = want.get(g.get("context"), (None, []))
        statements = g.get("statements") or []
        kept = [m for m in map(KEEP_KEYS.match, statements) if m]
        if (len(kept) != 1 or kept[0][1] != g.get("context")
                or set(json.loads(f"[{kept[0][2]}]")) != keys):
            errors.append(f"{g.get('context')}: keep_keys differs from allowed-keys.json")
        if [s for s in statements if not KEEP_KEYS.match(s)] != rest:
            errors.append(f"{g.get('context')}: statements besides keep_keys are not {rest}")
    return errors


def test_honeycomb_gets_only_allow_listed_keys():
    assert forbidden_keys(_allowed()) == []
    assert honeycomb_errors(_fanout_config(), _allowed()) == []


def _drop(items: list, value) -> None:
    items.remove(value)


def _group(config: dict, context: str) -> dict:
    (g,) = [g for g in config["processors"]["transform/honeycomb"]["trace_statements"] if g["context"] == context]
    return g


HONEYCOMB_MUTATIONS = {
    "no transform": lambda c: _drop(c["service"]["pipelines"]["traces/honeycomb"]["processors"],
                                    "transform/honeycomb"),
    "a processor after it": lambda c: c["service"]["pipelines"]["traces/honeycomb"]["processors"].append("batch"),
    "tempo gets the filtered copy": lambda c: c["service"]["pipelines"]["traces"]["exporters"].append(
        "otlp_http/honeycomb"),
    "error_mode ignore": lambda c: c["processors"]["transform/honeycomb"].update(error_mode="ignore"),
    "a group's own error_mode": lambda c: _group(c, "span").update(error_mode="ignore"),
    "no scope statement": lambda c: _group(c, "scope")["statements"].clear(),
    "no status-message statement": lambda c: _drop(_group(c, "span")["statements"], STATUS_CLEAR),
    "no spanevent group": lambda c: _drop(c["processors"]["transform/honeycomb"]["trace_statements"],
                                          _group(c, "spanevent")),
    "a resource key more": lambda c: _group(c, "resource")["statements"].__setitem__(
        0, render._keep_keys("resource", [*render.honeycomb_keys(_allowed())[0], "host.name"])),
    "a span key less": lambda c: _group(c, "span")["statements"].__setitem__(
        0, render._keep_keys("span", render.honeycomb_keys(_allowed())[1][1:])),
    "log statements": lambda c: c["processors"]["transform/honeycomb"].update(log_statements=[]),
}


@pytest.mark.parametrize("mutation", sorted(HONEYCOMB_MUTATIONS))
def test_honeycomb_allow_list_check_fails_on(mutation):
    config = _fanout_config()
    HONEYCOMB_MUTATIONS[mutation](config)
    assert honeycomb_errors(config, _allowed())


@pytest.mark.parametrize("key", ["client.address", "client.port", "source.address", "network.peer.address",
                                 "user_agent.original", "url.full", "url.query", "http.request.header.cookie",
                                 "enduser.id", "user.email", "session.id"])
def test_forbidden_key_in_allowed_keys_fails(key):
    allowed = _allowed()
    allowed["spans"]["http.request"].append(key)
    assert forbidden_keys(allowed) == [key]


def test_honeycomb_exporter_is_eu_with_the_ingest_key():
    values = load("values-otel-fanout.yaml")
    exporter = values["config"]["exporters"]["otlp_http/honeycomb"]
    assert exporter["endpoint"] == "https://api.eu1.honeycomb.io"
    assert exporter["headers"] == {"x-honeycomb-team": "${env:HONEYCOMB_INGEST_KEY}"}
    (env,) = [e for e in values["extraEnvs"] if e["name"] == "HONEYCOMB_INGEST_KEY"]
    assert env["valueFrom"] == {"secretKeyRef": {"name": "honeycomb", "key": "ingest-key"}}


def secret_refs(node) -> list[dict]:
    if isinstance(node, dict):
        return ([node["secretKeyRef"]] if "secretKeyRef" in node else []) + [r for v in node.values() for r in secret_refs(v)]
    if isinstance(node, list):
        return [r for v in node for r in secret_refs(v)]
    return []


def test_fanout_secrets_are_generated():
    # kind cannot boot otel-fanout: without the sealed file and its generator line, the pod
    # would sit in CreateContainerConfigError until the auto-rollback.
    secrets = REPO / "platform" / "secrets"
    generated = {}
    for f in yaml.safe_load((secrets / "secret-generator.yaml").read_text())["files"]:
        for d in yaml.safe_load_all((secrets / f).read_text()):
            if d and d.get("kind") == "Secret":
                meta = d["metadata"]
                generated[(meta.get("namespace"), meta["name"])] = set(d.get("stringData") or {}) | set(d.get("data") or {})
    refs = secret_refs(load("values-otel-fanout.yaml"))
    assert refs
    for ref in refs:
        assert ref["key"] in generated.get(("o11y-compare", ref["name"]), set()), (
            f"Secret o11y-compare/{ref['name']} key {ref['key']}: no file in platform/secrets/secret-generator.yaml produces it")


def test_application_reads_both_fanout_value_files():
    app = yaml.safe_load((REPO / "clusters/homelab/platform/o11y-compare.yaml").read_text())
    (src,) = [s for s in app["spec"]["sources"] if s.get("chart") == "opentelemetry-collector"]
    assert src["helm"]["valueFiles"] == ["$values/platform/o11y-compare/values-otel-fanout.yaml",
                                         "$values/platform/o11y-compare/values-otel-fanout-honeycomb.yaml"]


REPO = ROOT.parent.parent
# Resource keys the dashboard's code sets itself (dashboard/internal/telemetry).
CODE_RESOURCE_KEYS = {"service.name", "service.version", "telemetry.sdk.name",
                      "telemetry.sdk.language", "telemetry.sdk.version"}


@pytest.mark.parametrize("role", ["web", "collector"])
def test_dashboard_resource_attributes_are_the_allow_list(role):
    allowed = json.loads((REPO / "dashboard/internal/telemetry/allowed-keys.json").read_text())["resource"]
    (deploy,) = [d for d in yaml.safe_load_all((REPO / f"apps/homelab-dashboard/{role}.yaml").read_text())
                 if d and d["kind"] == "Deployment"]
    (container,) = deploy["spec"]["template"]["spec"]["containers"]
    env = {e["name"]: e for e in container["env"]}
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"]["value"] == "http://otel-fanout.o11y-compare.svc:4318"
    attrs = dict(kv.split("=", 1) for kv in env["OTEL_RESOURCE_ATTRIBUTES"]["value"].split(","))
    assert set(attrs) | CODE_RESOURCE_KEYS == set(allowed)
    assert not set(attrs) & CODE_RESOURCE_KEYS
    # Every $(VAR) is defined before OTEL_RESOURCE_ATTRIBUTES, or the kubelet
    # leaves it unexpanded.
    names = [e["name"] for e in container["env"]]
    for v in attrs.values():
        if v.startswith("$("):
            assert names.index(v[2:-1]) < names.index("OTEL_RESOURCE_ATTRIBUTES"), v


def _loadgen():
    spec = importlib.util.spec_from_file_location("loadgen", ROOT / "loadgen" / "loadgen.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


loadgen = _loadgen()


def _manifest_env() -> dict:
    (deploy,) = [d for d in docs("loadgen/deployment.yaml") if d["kind"] == "Deployment"]
    (container,) = deploy["spec"]["template"]["spec"]["containers"]
    return {e["name"]: e["value"] for e in container["env"]}


def test_loadgen_mix_follows_the_shares():
    rng = random.Random(int(_manifest_env()["LOADGEN_SEED"]))
    n = 10_000
    draws = [loadgen.pick(rng) for _ in range(n)]
    for i, shares in enumerate((loadgen.METHODS, loadgen.PATHS, loadgen.THEMES)):
        counts = Counter(d[i] for d in draws)
        assert set(counts) == {v for v, _ in shares}
        for value, share in shares:
            assert abs(100 * counts[value] / n - share) <= 2, (value, counts[value])


def test_loadgen_mix_repeats_for_a_seed():
    a, b = random.Random(7), random.Random(7)
    assert [loadgen.pick(a) for _ in range(50)] == [loadgen.pick(b) for _ in range(50)]


@pytest.mark.parametrize("env,variable", [
    ({}, "LOADGEN_TARGET"),
    ({"LOADGEN_TARGET": "/relative"}, "LOADGEN_TARGET"),
    ({"LOADGEN_TARGET": "https://x:8080"}, "LOADGEN_TARGET"),
    ({"LOADGEN_TARGET": "http://x", "LOADGEN_INTERVAL_S": "0"}, "LOADGEN_INTERVAL_S"),
    ({"LOADGEN_TARGET": "http://x", "LOADGEN_INTERVAL_S": "61"}, "LOADGEN_INTERVAL_S"),
    ({"LOADGEN_TARGET": "http://x", "LOADGEN_INTERVAL_S": "abc"}, "LOADGEN_INTERVAL_S"),
    ({"LOADGEN_TARGET": "http://x", "LOADGEN_SEED": "abc"}, "LOADGEN_SEED"),
])
def test_loadgen_bad_configuration_exits_2(env, variable, capsys):
    assert loadgen.main(env) == 2
    (line,) = capsys.readouterr().out.splitlines()
    record = json.loads(line)
    assert record["level"] == "ERROR" and record["variable"] == variable


def test_loadgen_defaults():
    cfg = loadgen.parse_config({"LOADGEN_TARGET": "http://x:8080/"})
    assert cfg == {"target": "http://x:8080", "interval": 5, "seed": loadgen.DEFAULT_SEED}


def test_loadgen_manifest_values_pass_the_rules():
    env = _manifest_env()
    cfg = loadgen.parse_config(env)
    assert cfg["target"] == "http://homelab-dashboard-web.homelab-dashboard.svc:8080"
    assert cfg["interval"] == 5
    assert cfg["seed"] == loadgen.DEFAULT_SEED


@pytest.fixture
def server():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def _answer(self):
            seen.append((self.command, self.path, dict(self.headers)))
            self.send_response(404 if self.path == "/does-not-exist" else 200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_GET = do_HEAD = _answer

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", seen
    httpd.shutdown()
    httpd.server_close()


def test_loadgen_request_carries_header_and_cookie(server):
    url, seen = server
    assert loadgen.send(url, "GET", "/", "dark") == "200"
    assert loadgen.send(url, "HEAD", "/does-not-exist", None) == "404"
    (m1, p1, h1), (m2, p2, h2) = seen
    assert (m1, p1, h1["X-Homelab-Synthetic"], h1["Cookie"]) == ("GET", "/", "o11y-loadgen", "theme=dark")
    assert (m2, p2, h2["X-Homelab-Synthetic"]) == ("HEAD", "/does-not-exist", "o11y-loadgen")
    assert "Cookie" not in h2


def test_loadgen_connection_failure_is_counted():
    assert loadgen.send("http://127.0.0.1:1", "GET", "/", None) == "connection"


def test_loadgen_run_reports_each_minute(server, capsys, monkeypatch):
    url, seen = server
    monkeypatch.setattr(loadgen, "REPORT_EVERY_S", 0)
    ticks = iter(range(100))
    slept = []
    loadgen.run({"target": url, "interval": 5, "seed": 3}, count=20,
                sleep=slept.append, clock=lambda: next(ticks))
    assert len(seen) == 20 and len(slept) == 20
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert sum(r["requests"] for r in records) == 20
    assert sum(r["errors"].get("404", 0) for r in records) == sum(p == "/does-not-exist" for _, p, _ in seen)


def test_loadgen_main_starts(server, capsys):
    url, seen = server
    assert loadgen.main({"LOADGEN_TARGET": url, "LOADGEN_INTERVAL_S": "1"}, count=1, port=0) == 0
    assert json.loads(capsys.readouterr().out.splitlines()[0])["msg"] == "started"
    assert len(seen) == 1


def test_loadgen_health_turns_503_when_the_loop_is_stuck():
    now = [0.0]
    heartbeat = loadgen.Heartbeat(clock=lambda: now[0])
    httpd = loadgen.serve_health(heartbeat, 5, port=0)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def status(path):
        try:
            with urllib.request.urlopen(base + path, timeout=5) as resp:
                return resp.status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert status("/healthz") == 200
        now[0] = 31.0
        assert status("/healthz") == 503
        heartbeat.beat()
        assert status("/healthz") == 200
        assert status("/other") == 404
    finally:
        httpd.shutdown()
        httpd.server_close()


# Experiment A dashboards: queries.json, the render and the SigNoz import.

def _script(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_")[:-3], REPO / "scripts" / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


render = _script("o11y-dashboards-render.py")
importer = _script("o11y-signoz-dashboards.py")


def _queries() -> dict:
    return json.loads((ROOT / "bench" / "queries.json").read_text())


def _entry(doc: dict, qid: str) -> dict:
    (q,) = [q for q in doc["queries"] if q["id"] == qid]
    return q


def test_queries_json_is_valid():
    doc = _queries()
    assert render.validate(doc) == []
    assert [q["id"] for q in doc["queries"]] == list(render.IDS)
    assert len(render.panels(doc)) == 11 and not _entry(doc, "T5")["panel"]


LOG_IDS = [q["id"] for q in _queries()["queries"] if q["signal"] == "logs"]


@pytest.mark.parametrize("qid", list(render.IDS))
def test_every_signoz_body_needs_the_no_cache_flag(qid):
    doc = _queries()
    del _entry(doc, qid)["signoz"]["noCache"]
    assert f"{qid}: signoz.noCache: not true" in render.validate(doc)


@pytest.mark.parametrize("qid", LOG_IDS)
@pytest.mark.parametrize("expression", [
    "severity_text = 'WARN'",
    "severity_text = 'WARN' OR scope_name = 'homelab-dashboard'",
    "scope_name = 'vector' AND body CONTAINS 'push'",
])
def test_every_signoz_logs_body_needs_the_scope_filter(qid, expression):
    doc = _queries()
    _entry(doc, qid)["signoz"]["compositeQuery"]["queries"][0]["spec"]["filter"]["expression"] = expression
    assert any("scope_name = 'homelab-dashboard'" in e for e in render.validate(doc))


def _mutate(path: str, value):
    def apply(doc):
        node = _entry(doc, path.split(".")[0])
        *parents, last = path.split(".")[1:]
        for p in parents:
            node = node[int(p)] if p.isdigit() else node[p]
        if value is KeyError:
            del node[last]
        else:
            node[last] = value
    return apply


@pytest.mark.parametrize("mutate,message", [
    (_mutate("M1.range", "7d"), "M1: range"),
    (_mutate("M1.id", "L1"), "queries: ids"),
    (_mutate("L1.signoz", KeyError), "L1: signoz: no body"),
    (_mutate("T1.grafana", KeyError), "T1: grafana: no body"),
    (_mutate("M2.grafana.datasource_uid", "prometheus"), "M2: grafana.datasource_uid"),
    (_mutate("L2.grafana.targets", []), "L2: grafana.targets"),
    (_mutate("M1.step_s", 30), "M1: step_s"),
    (_mutate("M1.signal", "logs"), "M1: grafana.datasource_uid"),
    (_mutate("T2.signoz.requestType", "trace"), "T2: signoz.requestType"),
    (_mutate("T3.signoz.compositeQuery.queries.0.spec.signal", "logs"), "T3: signoz.spec.signal"),
    (_mutate("T1.panel", "yes"), "T1: panel"),
    (_mutate("L1.title", ""), "L1: title"),
    (_mutate("T2.grafana.targets.0.query", "__TRACE_ID__"), "T2: the trace ID placeholder"),
    (_mutate("T5.panel", True), "T5: the trace ID placeholder"),
])
def test_validation_rejects(mutate, message):
    doc = _queries()
    mutate(doc)
    assert any(e.startswith(message) for e in render.validate(doc)), render.validate(doc)


def test_validation_rejects_an_unknown_experiment():
    assert render.validate({"experiment": "z"})[0].startswith("experiment:")


def test_committed_dashboards_equal_the_render():
    for rel, text in render.render(_queries()).items():
        assert (REPO / rel).read_text() == text, f"{rel}: run scripts/o11y-dashboards-render.py"


def test_render_writes_and_checks(tmp_path, capsys):
    (tmp_path / render.QUERIES).parent.mkdir(parents=True)
    (tmp_path / render.ALLOWED_KEYS).parent.mkdir(parents=True)
    for source in (render.QUERIES, render.QUERIES_B, render.ALLOWED_KEYS):
        (tmp_path / source).write_text((REPO / source).read_text())
    assert render.main(["--check"], root=tmp_path) == 1
    assert render.main([], root=tmp_path) == 0
    assert render.main(["--check"], root=tmp_path) == 0
    (tmp_path / render.SIGNOZ_OUT).write_text("{}\n")
    assert render.main(["--check"], root=tmp_path) == 1
    assert "differs from its render" in capsys.readouterr().err
    doc = _queries()
    del _entry(doc, "L1")["signoz"]["noCache"]
    (tmp_path / render.QUERIES).write_text(json.dumps(doc))
    assert render.main([], root=tmp_path) == 2


def _grafana_board() -> dict:
    return json.loads((REPO / render.GRAFANA_OUT).read_text())


def test_grafana_panels_are_the_queries_in_order():
    board, entries = _grafana_board(), render.panels(_queries())
    assert board["uid"] == "o11y-compare-a" and board["title"] == "O11y compare / homelab-dashboard"
    assert board["time"] == {"from": "now-24h", "to": "now"}
    assert "alert" not in json.dumps(board).lower()
    assert [p["title"] for p in board["panels"]] == [q["title"] for q in entries]
    for p, q in zip(board["panels"], entries):
        assert p["datasource"]["uid"] == q["grafana"]["datasource_uid"]
        targets = [{k: v for k, v in t.items() if k not in ("refId", "datasource")} for t in p["targets"]]
        assert targets == q["grafana"]["targets"], q["id"]
        assert {t["datasource"]["uid"] for t in p["targets"]} == {q["grafana"]["datasource_uid"]}


def test_signoz_panels_are_the_queries_in_order():
    board = json.loads((REPO / render.SIGNOZ_OUT).read_text())
    entries = render.panels(_queries())
    assert board["schemaVersion"] == "v6" and board["name"] == "o11y-compare-a"
    assert board["spec"]["display"]["name"] == "O11y compare / homelab-dashboard"
    (layout,) = board["spec"]["layouts"]
    refs = [i["content"]["$ref"].rsplit("/", 1)[1] for i in layout["spec"]["items"]]
    assert sorted(refs) == sorted(board["spec"]["panels"])
    for ref, q in zip(refs, entries, strict=True):
        panel = board["spec"]["panels"][ref]["spec"]
        assert panel["display"]["name"] == q["title"]
        (query,) = panel["queries"]
        (body,) = q["signoz"]["compositeQuery"]["queries"]
        assert query["kind"] == q["signoz"]["requestType"]
        assert query["spec"]["plugin"]["spec"] == body["spec"], q["id"]


def test_grafana_dashboard_ships_in_monitoring():
    kust = load("grafana/kustomization.yaml")
    assert kust["namespace"] == "monitoring"
    assert kust["generatorOptions"] == {"disableNameSuffixHash": True, "labels": {"grafana_dashboard": "1"},
                                        "annotations": {"grafana_folder": "Experiments"}}
    assert kust["configMapGenerator"] == [{"name": "grafana-dashboard-o11y-compare-a", "files": ["o11y-compare-a.json"]},
                                          {"name": "grafana-dashboard-o11y-compare-slo", "files": ["o11y-compare-slo.json"]}]
    app = yaml.safe_load((REPO / "clusters/homelab/platform/o11y-compare.yaml").read_text())
    assert "deploy/platform/o11y-compare/grafana" in [s.get("path") for s in app["spec"]["sources"]]


# Experiment B: queries-b.json, the Grafana SLO dashboard and the Honeycomb board body.

def _queries_b() -> dict:
    return json.loads((ROOT / "bench" / "queries-b.json").read_text())


SPAN_ALERTS = ("A5", "A6", "A7", "A8")


def test_queries_b_json_is_valid():
    doc = _queries_b()
    assert render.validate(doc) == []
    assert [q["id"] for q in doc["queries"]] == list(render.IDS_B)
    assert [q["id"] for q in render.panels(doc)] == ["S1", "S2", "S3", "S4", "S5", "S6"]
    for q in doc["queries"]:
        assert "signoz" not in q, q["id"]
        assert ("honeycomb" in q) == (q["panel"] or q["id"] in SPAN_ALERTS), q["id"]


def test_slo_queries_follow_the_objectives():
    doc = _queries_b()
    latency = json.dumps(_entry(doc, "S2")["grafana"])
    assert 'le=\\"0.1\\"' in latency and "_count{" in latency
    assert 'code!~\\"5..\\"' in json.dumps(_entry(doc, "S1")["grafana"])
    for qid in ("S3", "S4", "S5"):
        assert all("/ 0.005" in t["expr"] for t in _entry(doc, qid)["grafana"]["targets"]), qid
    fields = {f["alias"]: f["expression"] for f in doc["calculated_fields"]}
    assert fields == {"sli_available": "IF(GTE($http.response.status_code, 500), 0, 1)",
                      "sli_fast": "IF(LTE($duration_ms, 100), 1, 0)"}


def test_alert_entries_are_the_homelab_burn_pairs():
    rules = (REPO / "platform/kube-prometheus-stack/routes/slo.yaml").read_text()
    assert "slo:probe_error:ratio_rate1h > (14.4 * 0.005)" in rules
    assert "slo:probe_error:ratio_rate6h > (6 * 0.005)" in rules
    doc = _queries_b()
    alerts = {q["id"]: q for q in doc["queries"] if q["id"].startswith("A")}
    assert {(tuple(q["alert"]["windows"]), q["alert"]["threshold"]) for q in alerts.values()} == {
        (("1h", "5m"), 0.072), (("6h", "30m"), 0.03)}
    for qid in ("A1", "A2", "A3", "A4"):
        q = alerts[qid]
        (target,) = q["grafana"]["targets"]
        long_w, short_w = q["alert"]["windows"]
        assert q["alert"]["kind"] == "condition" and q["grafana"]["datasource_uid"] == "o11y-prom"
        assert f"[{long_w}]" in target["expr"] and f"[{short_w}]" in target["expr"]
        assert target["expr"].count(f"> {q['alert']['threshold']}") == 2
    for qid in SPAN_ALERTS:
        q = alerts[qid]
        assert q["alert"]["kind"] == "counts" and q["grafana"]["datasource_uid"] == "o11y-tempo"
        assert [t["metricsQueryType"] for t in q["grafana"]["targets"]] == ["range", "range"]


def _bad_fields(doc):
    doc["calculated_fields"][1]["alias"] = "sli_slow"


def _no_expression(doc):
    doc["calculated_fields"][0]["expression"] = ""


@pytest.mark.parametrize("mutate,message", [
    (lambda d: d["queries"].append(dict(d["queries"][0])), "queries: ids"),
    (lambda d: d.update(queries="S1"), "queries: not a list"),
    (lambda d: d.pop("about"), "about: missing"),
    (_bad_fields, "calculated_fields: aliases"),
    (_no_expression, "calculated_fields sli_available: no expression"),
    (_mutate("S1.grafana", KeyError), "S1: grafana: no body"),
    (_mutate("S1.signoz", {"noCache": True}), "S1: signoz: not a contender"),
    (_mutate("S1.honeycomb.dataset", "homelab-dashboard"), "S1: honeycomb.dataset"),
    (_mutate("S1.honeycomb.extra", 1), "S1: honeycomb: not an object"),
    (_mutate("S2.honeycomb.query.time_range", 3600), "S2: honeycomb.query: time_range"),
    (_mutate("S2.honeycomb.query.calculations", []), "S2: honeycomb.query.calculations: not"),
    (_mutate("S2.honeycomb.query.calculations.0.op", "MEDIAN"), "S2: honeycomb.query.calculations: op"),
    (_mutate("S2.honeycomb.query.calculations.0.column", KeyError), "S2: honeycomb.query.calculations: AVG"),
    (_mutate("S1.honeycomb.query.granularity", 10), "S1: honeycomb.query.granularity"),
    (_mutate("S3.honeycomb", KeyError), "S3: honeycomb: no body"),
    (_mutate("S1.step_s", None), "S1: step_s"),
    (_mutate("S1.request_type", "table"), "S1: request_type"),
    (_mutate("S1.alert", {}), "S1: alert: only"),
    (_mutate("H1.range", "7d"), "H1: range"),
    (_mutate("H1.signal", "events"), "H1: signal"),
    (_mutate("H2.title", ""), "H2: title"),
    (_mutate("H3.panel", "no"), "H3: panel"),
    (_mutate("A1.alert", KeyError), "A1: alert: missing"),
    (_mutate("A1.alert.windows", ["5m", "1h"]), "A1: alert.windows"),
    (_mutate("A2.alert.threshold", 1.5), "A2: alert.threshold"),
    (_mutate("A3.alert.kind", "rule"), "A3: alert.kind"),
    (_mutate("A5.grafana.targets", [{"query": "{}", "queryType": "traceql"}]), "A5: alert.kind counts"),
    (_mutate("A6.honeycomb.query.formulas", [{"name": "x", "expression": "$a"}]), "A6: honeycomb.query: a trigger"),
])
def test_validation_b_rejects(mutate, message):
    doc = _queries_b()
    mutate(doc)
    errors = render.validate(doc)
    assert any(e.startswith(message) for e in errors), errors


def test_render_keeps_each_experiment_in_its_files():
    assert set(render.render(_queries())) == {render.GRAFANA_OUT, render.SIGNOZ_OUT}
    assert set(render.render(_queries_b())) == {render.GRAFANA_B_OUT, render.HONEYCOMB_OUT}


def test_committed_b_renders_equal_the_render():
    for rel, text in render.render(_queries_b()).items():
        assert (REPO / rel).read_text() == text, f"{rel}: run scripts/o11y-dashboards-render.py"


def test_committed_honeycomb_values_equal_the_render():
    assert (REPO / render.HONEYCOMB_VALUES_OUT).read_text() == render.render_honeycomb_values(_allowed()), \
        "run scripts/o11y-dashboards-render.py"


def test_honeycomb_values_wrap_long_statements_and_parse_back():
    text = render.render_honeycomb_values(_allowed())
    assert max(len(line) for line in text.splitlines() if not line.startswith("#")) <= render.OTTL_WIDTH
    (span,) = [g for g in yaml.safe_load(text)["config"]["processors"]["transform/honeycomb"]["trace_statements"]
               if g["context"] == "span"]
    assert span["statements"][0] == render._keep_keys("span", render.honeycomb_keys(_allowed())[1])


@pytest.mark.parametrize("allowed", [[], {"resource": "service.name", "spans": {}},
                                     {"resource": ["service.name"], "spans": {"x": ['a", "b']}},
                                     {"resource": ["Service.Name"], "spans": {}}])
def test_allowed_keys_outside_the_key_shape_exit_2(tmp_path, capsys, allowed):
    (tmp_path / render.QUERIES).parent.mkdir(parents=True)
    (tmp_path / render.ALLOWED_KEYS).parent.mkdir(parents=True)
    for source in (render.QUERIES, render.QUERIES_B):
        (tmp_path / source).write_text((REPO / source).read_text())
    (tmp_path / render.ALLOWED_KEYS).write_text(json.dumps(allowed))
    assert render.main([], root=tmp_path) == 2
    assert f"{render.ALLOWED_KEYS}: " in capsys.readouterr().err
    assert not (tmp_path / render.HONEYCOMB_VALUES_OUT).exists()


def test_render_b_errors_exit_2_and_write_nothing(tmp_path, capsys):
    (tmp_path / render.QUERIES).parent.mkdir(parents=True)
    (tmp_path / render.ALLOWED_KEYS).parent.mkdir(parents=True)
    (tmp_path / render.QUERIES).write_text((REPO / render.QUERIES).read_text())
    (tmp_path / render.ALLOWED_KEYS).write_text((REPO / render.ALLOWED_KEYS).read_text())
    doc = _queries_b()
    del _entry(doc, "S1")["grafana"]
    (tmp_path / render.QUERIES_B).write_text(json.dumps(doc))
    assert render.main([], root=tmp_path) == 2
    assert "queries-b.json: S1: grafana: no body" in capsys.readouterr().err
    assert not (tmp_path / render.GRAFANA_OUT).exists() and not (tmp_path / render.GRAFANA_B_OUT).exists()


def test_grafana_slo_panels_are_the_queries_in_order():
    board, entries = json.loads((REPO / render.GRAFANA_B_OUT).read_text()), render.panels(_queries_b())
    assert board["uid"] == "o11y-compare-slo" and board["title"] == "O11y compare / SLO"
    assert "alert" not in json.dumps(board).lower()
    assert [p["title"] for p in board["panels"]] == [q["title"] for q in entries]
    assert [p["type"] for p in board["panels"]] == ["timeseries", "timeseries", "stat", "timeseries",
                                                     "timeseries", "timeseries"]
    for p, q in zip(board["panels"], entries):
        assert p["datasource"]["uid"] == "o11y-prom" and p["description"] == f"queries-b.json {q['id']}"
        targets = [{k: v for k, v in t.items() if k not in ("refId", "datasource")} for t in p["targets"]]
        assert targets == q["grafana"]["targets"], q["id"]


def test_honeycomb_board_has_a_query_per_panel_and_alert_window():
    board = json.loads((REPO / render.HONEYCOMB_OUT).read_text())
    doc = _queries_b()
    assert board["board"] == {"name": "O11y compare / SLO", "description": render.NOTE_B, "type": "flexible",
                              "layout_generation": "auto"}
    assert [(c["dataset"], c["alias"]) for c in board["derived_columns"]] == [
        ("homelab-dashboard-web", "sli_available"), ("homelab-dashboard-web", "sli_fast")]
    keys = [q["key"] for q in board["queries"]]
    windows = [f"{a}-{w}" for a in SPAN_ALERTS for w in _entry(doc, a)["alert"]["windows"]]
    assert keys == ["S1", "S2", "S3", "S4", "S5", "S6"] + windows
    by_key = {q["key"]: q for q in board["queries"]}
    for q in render.panels(doc):
        saved = by_key[q["id"]]
        assert saved["name"] == q["title"] and saved["dataset"] == q["honeycomb"]["dataset"]
        assert saved["query"]["time_range"] == 86400
        added = {"time_range": 86400, **({"granularity": q["step_s"]} if q["request_type"] == "time_series" else {})}
        assert saved["query"] == {**added, **q["honeycomb"]["query"]}, q["id"]
    assert by_key["S1"]["query"]["granularity"] == 300 and by_key["S4"]["query"]["granularity"] == 3600
    assert "granularity" not in by_key["S3"]["query"] and by_key["S3"]["query_style"] == "table"
    a5 = by_key["A5-5m"]
    assert a5["name"] == "A5 Availability fast burn from spans, 5 m window"
    assert a5["query"] == {**_entry(doc, "A5")["honeycomb"]["query"], "time_range": 300}
    assert a5["description"].endswith("true when AVG(sli_available) < 0.928")
    assert by_key["A8-6h"]["query"]["time_range"] == 21600


def test_grafana_slo_dashboard_ships_in_monitoring():
    (cm,) = yaml.safe_load_all((REPO / "deploy/platform/o11y-compare/grafana/"
                                "configmap-grafana-dashboard-o11y-compare-slo.yaml").read_text())
    assert (cm["kind"], cm["metadata"]["namespace"]) == ("ConfigMap", "monitoring")
    assert cm["metadata"]["labels"]["grafana_dashboard"] == "1"
    assert cm["data"] == {"o11y-compare-slo.json": (REPO / render.GRAFANA_B_OUT).read_text()}
    (bench_cm,) = [d for f in (REPO / "deploy/platform/o11y-compare/bench").glob("configmap-o11y-bench-*.yaml")
                   for d in yaml.safe_load_all(f.read_text())]
    assert bench_cm["data"]["queries-b.json"] == (ROOT / "bench" / "queries-b.json").read_text()


class FakeSigNoz:
    """Just enough of SigNoz v0.153's session and v2 dashboard API."""

    def __init__(self, dashboards=(), password="pw", fail_create=False):
        self.dashboards = list(dashboards)
        self.password = password
        self.fail_create = fail_create
        self.writes = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, code, doc):
                raw = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _body(self):
                return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")

            def _authorised(self):
                if self.headers.get("Authorization") == "Bearer tok":
                    return True
                self._send(401, {"status": "error", "error": {"message": "unauthenticated"}})
                return False

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                args = dict(urllib.parse.parse_qsl(url.query))
                if url.path == "/api/v2/sessions/context":
                    return self._send(200, {"data": {"orgs": [{"id": "org-1"}]}})
                if url.path == "/api/v2/dashboards" and self._authorised():
                    lo, n = int(args["offset"]), int(args["limit"])
                    return self._send(200, {"data": {"dashboards": fake.dashboards[lo:lo + n],
                                                     "total": len(fake.dashboards)}})

            def do_POST(self):
                body = self._body()
                if self.path == "/api/v2/sessions/email_password":
                    if body == {"email": "admin@lilalala.com", "password": fake.password, "orgId": "org-1"}:
                        return self._send(200, {"data": {"accessToken": "tok"}})
                    return self._send(401, {"error": {"message": "invalid password"}})
                if self.path == "/api/v2/dashboards" and self._authorised():
                    if fake.fail_create:
                        return self._send(400, {"error": {"message": "spec.panels.m1: invalid"}})
                    fake.writes.append(("POST", self.path, body))
                    return self._send(201, {"data": {"id": "new-1"}})

            def do_PUT(self):
                body = self._body()
                if self._authorised():
                    fake.writes.append(("PUT", self.path, body))
                    return self._send(200, {"data": {"id": self.path.rsplit("/", 1)[1]}})

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_signoz():
    made = []

    def make(**kw):
        made.append(FakeSigNoz(**kw))
        return made[-1]

    yield make
    for f in made:
        f.close()


def _board() -> dict:
    return json.loads((REPO / render.SIGNOZ_OUT).read_text())


def _listed(i, title, **extra):
    return {"id": f"d{i}", "name": f"board-{i}", "spec": {"display": {"name": title}}, **extra}


def _sync(fake, dry_run=False, password="pw"):
    lines = []
    importer.sync(fake.base, lambda: importer.login(fake.base, importer.ADMIN_EMAIL, password),
                  [_board()], dry_run, out=lines.append)
    return lines


def test_import_creates_a_missing_dashboard(fake_signoz):
    fake = fake_signoz(dashboards=[_listed(1, "Other")])
    assert _sync(fake) == ["created 'O11y compare / homelab-dashboard' (new-1)"]
    assert fake.writes == [("POST", "/api/v2/dashboards", _board())]


def test_import_replaces_by_title_past_the_first_page(fake_signoz):
    others = [_listed(i, f"Other {i}") for i in range(250)]
    fake = fake_signoz(dashboards=others + [_listed(999, "O11y compare / homelab-dashboard")])
    assert _sync(fake) == ["replaced 'O11y compare / homelab-dashboard' (d999)"]
    ((method, path, body),) = fake.writes
    board = _board()
    assert (method, path) == ("PUT", "/api/v2/dashboards/d999")
    assert body == {"schemaVersion": "v6", "name": "board-999", "tags": board["tags"], "spec": board["spec"]}


def test_import_dry_run_writes_nothing(fake_signoz):
    fake = fake_signoz()
    assert _sync(fake, dry_run=True) == ["would create 'O11y compare / homelab-dashboard'"]
    fake = fake_signoz(dashboards=[_listed(1, "O11y compare / homelab-dashboard")])
    assert _sync(fake, dry_run=True) == ["would replace 'O11y compare / homelab-dashboard' (d1)"]
    assert fake.writes == []


@pytest.mark.parametrize("kw,listed,step,text", [
    ({}, [], "login", "401: invalid password"),
    ({}, [_listed(1, "O11y compare / homelab-dashboard"), _listed(2, "O11y compare / homelab-dashboard")],
     "list", "2 dashboards titled"),
    ({}, [_listed(1, "O11y compare / homelab-dashboard", locked=True)], "replace", "locked"),
    ({"fail_create": True}, [], "create", "400: spec.panels.m1: invalid"),
])
def test_import_errors_name_the_step(fake_signoz, kw, listed, step, text):
    fake = fake_signoz(dashboards=listed, **kw)
    with pytest.raises(importer.StepError) as e:
        _sync(fake, password="wrong" if step == "login" else "pw")
    assert e.value.step == step and text in e.value.detail
    assert fake.writes == []


def test_import_transport_errors_are_step_errors():
    with pytest.raises(importer.StepError) as e:
        importer.call("http://127.0.0.1:1", "GET", "/api/v2/dashboards", "list", "tok")
    assert e.value.step == "list" and "failed" in e.value.detail


class _Proc:
    def __init__(self, code=None):
        self.returncode = code
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def test_port_forward_waits_for_the_port_and_stops_its_kubectl(monkeypatch):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]
    procs, argv = [], []
    monkeypatch.setattr(importer, "free_port", lambda: port)
    monkeypatch.setattr(importer.subprocess, "Popen",
                        lambda cmd, **kw: argv.append(cmd) or procs.append(_Proc()) or procs[-1])
    try:
        with importer.port_forward() as base:
            assert base == f"http://127.0.0.1:{port}"
    finally:
        listener.close()
    assert argv == [["kubectl", "-n", "signoz", "port-forward", "svc/signoz", f"{port}:8080"]]
    assert procs[0].terminated


def test_port_forward_fails_when_kubectl_exits(monkeypatch):
    proc = _Proc(code=1)
    monkeypatch.setattr(importer.subprocess, "Popen", lambda cmd, **kw: proc)
    with pytest.raises(importer.StepError) as e:
        with importer.port_forward():
            pass
    assert e.value.step == "port-forward" and proc.terminated


def test_admin_password_comes_from_sops_on_stdout(monkeypatch):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="s3cret\n", stderr="")

    monkeypatch.setattr(importer.subprocess, "run", run)
    assert importer.admin_password() == "s3cret"
    (cmd,) = calls
    assert cmd[:2] == ["bash", "-c"] and cmd[-1].endswith("platform/secrets/signoz-sso.sops.yaml")
    monkeypatch.setattr(importer.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no key\n"))
    with pytest.raises(importer.StepError) as e:
        importer.admin_password()
    assert e.value.step == "password" and "no key" in e.value.detail


def test_import_main(fake_signoz, monkeypatch, capsys):
    fake = fake_signoz()

    @contextlib.contextmanager
    def forward():
        yield fake.base

    monkeypatch.setattr(importer, "port_forward", forward)
    monkeypatch.setattr(importer, "admin_password", lambda root: "pw")
    assert importer.main(["--dry-run"]) == 0 and fake.writes == []
    assert importer.main([]) == 0 and len(fake.writes) == 1
    assert "created 'O11y compare / homelab-dashboard'" in capsys.readouterr().out

    def no_password(root):
        raise importer.StepError("password", "cannot read")

    monkeypatch.setattr(importer, "admin_password", no_password)
    assert importer.main([]) == 1
    assert capsys.readouterr().err == "error: password: cannot read\n"


# The Honeycomb board: scripts/o11y-honeycomb-board.py against a local fake of the configuration API.

hcboard = _script("o11y-honeycomb-board.py")
HC_KEY = "cfg-key-not-real"
WEB_DS = "homelab-dashboard-web"


class FakeHoneycomb:
    """Just enough of Honeycomb's /1/auth, derived columns, queries, query annotations and boards."""

    def __init__(self, columns=(), annotations=(), boards=(), fail=None, auth=None):
        self.columns = {c["alias"]: dict(c) for c in columns}
        self.annotations = [dict(a) for a in annotations]
        self.boards = [dict(b) for b in boards]
        self.specs: list[str] = []
        self.fail = fail or {}
        self.auth = auth or {"team": {"slug": "team-1"}, "environment": {"slug": "homelab-o11y"}}
        self.writes = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, code, doc):
                raw = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _route(self, method):
                url = urllib.parse.urlsplit(self.path)
                body = None
                if method in ("POST", "PUT"):
                    body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                if self.headers.get("X-Honeycomb-Team") != HC_KEY:
                    return self._send(401, {"error": "unknown API key - check your credentials"})
                if (method, url.path) in fake.fail:
                    return self._send(*fake.fail[(method, url.path)])
                if method != "GET":
                    fake.writes.append((method, url.path, body))
                parts = url.path.split("/")[2:]
                if parts == ["auth"]:
                    return self._send(200, fake.auth)
                if parts[:1] == ["derived_columns"]:
                    if method == "GET":
                        alias = dict(urllib.parse.parse_qsl(url.query)).get("alias")
                        found = fake.columns.get(alias)
                        return self._send(200, found) if found else self._send(404, {"error": "not found"})
                    return self._send(201 if method == "POST" else 200, {"id": parts[-1] if method == "PUT" else "c-new"})
                if parts[:1] == ["queries"]:
                    spec = json.dumps(body, sort_keys=True)
                    if spec not in fake.specs:
                        fake.specs.append(spec)
                    return self._send(200, {"id": f"q{fake.specs.index(spec)}", **body})
                if parts[:1] == ["query_annotations"]:
                    if method == "GET":
                        return self._send(200, fake.annotations)
                    aid = parts[-1] if method == "PUT" else f"a-new-{len(fake.writes)}"
                    return self._send(200, {"id": aid, **body})
                if parts == ["boards"] and method == "GET":
                    return self._send(200, fake.boards)
                if parts[:1] == ["boards"]:
                    bid = parts[-1] if method == "PUT" else "b-new"
                    return self._send(201, {"id": bid, **body,
                                            "links": {"board_url": f"{hcboard.UI}/team-1/environments/homelab-o11y/board/{bid}"}})
                return self._send(404, {"error": "no route"})

            def do_GET(self):
                self._route("GET")

            def do_POST(self):
                self._route("POST")

            def do_PUT(self):
                self._route("PUT")

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake_honeycomb():
    made = []

    def make(**kw):
        made.append(FakeHoneycomb(**kw))
        return made[-1]

    yield make
    for f in made:
        f.close()


def _hc_board() -> dict:
    return json.loads((REPO / hcboard.BOARD).read_text())


def _hc_sync(fake, dry_run=False, key=HC_KEY):
    return hcboard.sync(hcboard.Honeycomb(key, fake.base), _hc_board(), dry_run)


def test_board_creates_what_is_missing(fake_honeycomb):
    fake = fake_honeycomb(boards=[{"id": "b9", "name": "Other"}])
    result = _hc_sync(fake)
    board = _hc_board()
    n = len(board["queries"])
    writes = [(m, p) for m, p, _ in fake.writes]
    assert writes.count(("POST", f"/1/derived_columns/{WEB_DS}")) == 2
    assert writes.count(("POST", f"/1/queries/{WEB_DS}")) == n
    assert writes.count(("POST", f"/1/query_annotations/{WEB_DS}")) == n
    assert writes[-1] == ("POST", "/1/boards") and not any(m == "PUT" for m, _ in writes)
    (_, _, body) = fake.writes[-1]
    assert {k: v for k, v in body.items() if k != "panels"} == board["board"]
    assert len(body["panels"]) == n and all(p["type"] == "query" for p in body["panels"])
    assert [p["query_panel"]["query_style"] for p in body["panels"]] == [q["query_style"] for q in board["queries"]]
    assert result["board"] == {"name": "O11y compare / SLO", "id": "b-new",
                               "url": f"{hcboard.UI}/team-1/environments/homelab-o11y/board/b-new"}
    assert [q["name"] for q in result["queries"]] == [q["name"] for q in board["queries"]]
    first = result["queries"][0]
    assert first["url"].startswith(f"{hcboard.UI}/team-1/environments/homelab-o11y/datasets/{WEB_DS}?query=")
    spec = urllib.parse.parse_qs(urllib.parse.urlsplit(first["url"]).query)["query"][0]
    assert json.loads(spec) == board["queries"][0]["query"]
    saved = [b for m, p, b in fake.writes if p == f"/1/queries/{WEB_DS}"]
    assert saved == [q["query"] for q in board["queries"]]
    notes = [b for m, p, b in fake.writes if p == f"/1/query_annotations/{WEB_DS}"]
    assert [(a["name"], a["query_id"]) for a in notes] == [(q["name"], f"q{i}") for i, q in enumerate(board["queries"])]
    assert result["actions"][0] == f"created calculated field sli_available on {WEB_DS}"


def test_board_replaces_by_name(fake_honeycomb):
    fake = fake_honeycomb(columns=[{"id": "c1", "alias": "sli_available", "expression": "old"}],
                          annotations=[{"id": "a1", "name": "Availability SLI", "query_id": "old"},
                                       {"id": "a2", "name": "Something else"}],
                          boards=[{"id": "b0", "name": "Other"}, {"id": "b1", "name": "O11y compare / SLO"}])
    result = _hc_sync(fake)
    writes = [(m, p) for m, p, _ in fake.writes]
    assert ("PUT", f"/1/derived_columns/{WEB_DS}/c1") in writes
    assert writes.count(("POST", f"/1/derived_columns/{WEB_DS}")) == 1
    assert ("PUT", f"/1/query_annotations/{WEB_DS}/a1") in writes
    assert writes[-1] == ("PUT", "/1/boards/b1") and ("POST", "/1/boards") not in writes
    put_column = [b for m, p, b in fake.writes if p.endswith("/c1")][0]
    assert put_column == {k: _hc_board()["derived_columns"][0][k] for k in ("alias", "expression", "description")}
    assert result["board"]["id"] == "b1" and "replaced board 'O11y compare / SLO'" in result["actions"]


def test_board_dry_run_writes_nothing(fake_honeycomb):
    fake = fake_honeycomb(columns=[{"id": "c1", "alias": "sli_fast", "expression": "x"}],
                          boards=[{"id": "b1", "name": "O11y compare / SLO"}])
    result = _hc_sync(fake, dry_run=True)
    assert fake.writes == [] and result["dry_run"] is True
    assert all(a.startswith("would ") for a in result["actions"])
    assert f"would update calculated field sli_fast on {WEB_DS}" in result["actions"]
    assert result["actions"][-1] == "would replace board 'O11y compare / SLO'"
    assert result["board"]["url"] == f"{hcboard.UI}/team-1/environments/homelab-o11y/board/b1"
    fake = fake_honeycomb()
    result = _hc_sync(fake, dry_run=True)
    assert fake.writes == [] and result["board"] == {"name": "O11y compare / SLO", "url": None}


@pytest.mark.parametrize("kw,key,step,text", [
    ({}, "wrong", "auth", "401: unknown API key"),
    ({"auth": {"team": {"slug": "team-1"}}}, HC_KEY, "auth", "no team or environment"),
    ({"fail": {("POST", f"/1/derived_columns/{WEB_DS}"): (422, {"error": "bad expression"})}}, HC_KEY,
     "calculated field", "422: bad expression"),
    ({"fail": {("POST", f"/1/queries/{WEB_DS}"): (400, {"error": "granularity"})}}, HC_KEY, "query", "400: granularity"),
    ({"annotations": [{"id": "a1", "name": "Availability SLI"}, {"id": "a2", "name": "Availability SLI"}]}, HC_KEY,
     "annotation", "2 saved queries named"),
    ({"boards": [{"id": "b1", "name": "O11y compare / SLO"}, {"id": "b2", "name": "O11y compare / SLO"}]}, HC_KEY,
     "board", "2 boards named"),
    ({"fail": {("POST", "/1/boards"): (403, {"error": "forbidden"})}}, HC_KEY, "board", "403: forbidden"),
])
def test_board_errors_name_the_step(fake_honeycomb, kw, key, step, text):
    fake = fake_honeycomb(**kw)
    with pytest.raises(hcboard.StepError) as e:
        _hc_sync(fake, key=key)
    assert e.value.step == step and text in e.value.detail
    assert HC_KEY not in str(e.value)


def test_board_transport_and_body_errors_are_step_errors(fake_honeycomb):
    with pytest.raises(hcboard.StepError) as e:
        hcboard.Honeycomb(HC_KEY, "http://127.0.0.1:1").call("GET", "/1/auth", "auth")
    assert e.value.step == "auth" and "failed" in e.value.detail
    fake = fake_honeycomb(fail={("GET", "/1/boards"): (500, "plain")})
    with pytest.raises(hcboard.StepError) as e:
        hcboard.Honeycomb(HC_KEY, fake.base).call("GET", "/1/boards", "board")
    assert "500: plain" in e.value.detail


@pytest.mark.parametrize("edit,text", [
    (lambda d: d["board"].pop("name"), "no board name"),
    (lambda d: d["derived_columns"][0].pop("expression"), "derived_columns need"),
    (lambda d: d.update(queries=[]), "queries need"),
    (lambda d: d["queries"][1].update(name=d["queries"][0]["name"]), "share a name"),
])
def test_board_file_errors(tmp_path, edit, text):
    doc = _hc_board()
    edit(doc)
    (tmp_path / hcboard.BOARD).parent.mkdir(parents=True)
    (tmp_path / hcboard.BOARD).write_text(json.dumps(doc))
    with pytest.raises(hcboard.InputError) as e:
        hcboard.load(tmp_path)
    assert text in str(e.value)
    with pytest.raises(hcboard.InputError):
        hcboard.load(tmp_path / "missing")


def test_config_key_comes_from_sops_on_stdout():
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, stdout=HC_KEY + "\n", stderr="")

    assert hcboard.config_key(run=run) == HC_KEY
    ((cmd, kw),) = calls
    assert cmd[:2] == ["bash", "-c"] and cmd[-1].endswith("platform/secrets/o11y-honeycomb-config.sops.yaml")
    assert 'stringData["config-key"]' in cmd[2] and kw["capture_output"] is True
    assert hcboard.load()["board"]["name"] == "O11y compare / SLO"

    def fails(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="no key\n")

    with pytest.raises(hcboard.StepError) as e:
        hcboard.config_key(run=fails)
    assert e.value.step == "key" and "no key" in e.value.detail

    def missing(cmd, **kw):
        raise OSError("no bash")

    with pytest.raises(hcboard.StepError) as e:
        hcboard.config_key(run=missing)
    assert e.value.step == "key"


def test_board_main(fake_honeycomb, monkeypatch, capsys, tmp_path):
    fake = fake_honeycomb()
    monkeypatch.setattr(hcboard, "config_key", lambda root: HC_KEY)
    assert hcboard.main(["--dry-run"], base=fake.base) == 0 and fake.writes == []
    assert json.loads(capsys.readouterr().out)["dry_run"] is True
    assert hcboard.main([], base=fake.base) == 0 and fake.writes
    out, err = capsys.readouterr()
    assert json.loads(out)["board"]["id"] == "b-new" and HC_KEY not in out + err

    def no_key(root):
        raise hcboard.StepError("key", "cannot read")

    monkeypatch.setattr(hcboard, "config_key", no_key)
    assert hcboard.main([], base=fake.base) == 1
    assert capsys.readouterr().err == "error: key: cannot read\n"
    assert hcboard.main([], root=tmp_path, base=fake.base) == 2
    assert capsys.readouterr().err.startswith("error: input: ")


# Benchmark: platform/o11y-compare/bench/bench.py against a local Grafana and SigNoz.

def _bench():
    spec = importlib.util.spec_from_file_location("o11y_bench", ROOT / "bench" / "bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bench = _bench()
W0, W1 = "2026-12-07T10:00:00Z", "2026-12-07T11:00:00Z"


def _grafana_ok(rows=3):
    frame = {"schema": {}, "data": {"values": [list(range(rows)), list(range(rows))]}}
    return {"results": {"A": {"status": 200, "frames": [frame, frame]}}}


def _signoz_ok(kind="time_series"):
    if kind == "raw":
        result = {"queryName": "A", "rows": [{"timestamp": "t", "data": {}}] * 4}
    elif kind == "scalar":
        result = {"queryName": "A", "columns": [], "data": [[1], [2]]}
    else:
        result = {"queryName": "A", "aggregations": [{"index": 0, "series": [{"values": []}] * 2}]}
    return {"status": "success", "data": {"type": kind, "data": {"results": [result]}}}


class FakeUIs:
    """Grafana's /api/ds/query and data source proxy, SigNoz's /api/v5/query_range."""

    def __init__(self):
        self.requests = []
        self.answers = {"grafana": (200, _grafana_ok()), "signoz": (200, _signoz_ok())}
        self.traces = [{"traceID": "late", "startTimeUnixNano": str(1796637600 * 10**9 + 5)},
                       {"traceID": "first", "startTimeUnixNano": str(1796637600 * 10**9 + 1)},
                       {"traceID": "before", "startTimeUnixNano": str(1796637600 * 10**9 - 1)}]
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, code, doc):
                raw = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                fake.requests.append(("GET", self.path, {k.lower(): v for k, v in self.headers.items()}, None))
                self._send(200, {"traces": fake.traces})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append(("POST", self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                code, doc = fake.answers["grafana" if self.path == "/api/ds/query" else "signoz"]
                self._send(code, doc)

            def log_message(self, *args):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def env(self, tmp_path, queries=None, grafana_token="g-tok", signoz_key="s-key"):
        secrets = tmp_path / "secrets"
        secrets.mkdir(exist_ok=True)
        for name, value in (("grafana-token", grafana_token), ("signoz-api-key", signoz_key)):
            if value is not None:
                (secrets / name).write_text(value + "\n")
        qfile = tmp_path / "queries.json"
        qfile.write_text(json.dumps(queries if queries is not None else _queries()))
        return {"BENCH_QUERIES": str(qfile), "BENCH_SECRETS": str(secrets), "BENCH_WINDOW": f"{W0}/{W1}",
                "BENCH_GRAFANA_URL": self.base, "BENCH_SIGNOZ_URL": self.base}


@pytest.fixture
def uis():
    fake = FakeUIs()
    yield fake
    fake.httpd.shutdown()
    fake.httpd.server_close()


def _run_bench(env, monkeypatch, rounds=2):
    monkeypatch.setattr(bench, "ROUNDS", rounds)
    lines = []
    code = bench.main([], env=env, sleep=lambda s: None, out=lambda **f: lines.append(f))
    return code, lines


def test_bench_validates_the_committed_queries():
    assert bench.validate(_queries()) == []


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["queries"].append(dict(d["queries"][0])), "duplicate id"),
    (lambda d: d["queries"][0].pop("grafana"), "missing grafana body"),
    (lambda d: d["queries"][0].pop("signoz"), "missing signoz body"),
    (lambda d: d["queries"][0].update(range="7d"), "range '7d'"),
    (lambda d: d["queries"][0]["signoz"].update(noCache=False), "noCache"),
    (lambda d: d["queries"][0].pop("id"), "no id"),
    (lambda d: d.update(queries=[]), "no queries list"),
])
def test_bench_bad_queries_exit_2_before_any_request(uis, tmp_path, monkeypatch, mutate, message):
    doc = _queries()
    mutate(doc)
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch)
    assert code == 2 and uis.requests == []
    assert lines[-1]["level"] == "ERROR" and message in lines[-1]["msg"]


@pytest.mark.parametrize("key", ["grafana-token", "signoz-api-key"])
def test_bench_empty_token_exits_2_naming_the_key(uis, tmp_path, monkeypatch, key):
    env = uis.env(tmp_path, **{("grafana_token" if key == "grafana-token" else "signoz_key"): ""})
    code, lines = _run_bench(env, monkeypatch)
    assert code == 2 and key in lines[-1]["msg"] and uis.requests == []


@pytest.mark.parametrize("window", ["", "2026-12-07T10:00:00Z", "a/b", f"{W1}/{W0}", "2026-12-07T10:00:00/" + W1])
def test_bench_bad_window_exits_2(uis, tmp_path, monkeypatch, window):
    env = {**uis.env(tmp_path), "BENCH_WINDOW": window}
    code, lines = _run_bench(env, monkeypatch)
    assert code == 2 and "window" in lines[-1]["msg"]


@pytest.mark.parametrize("contender, key", [("grafana", "grafana-token"), ("signoz", "signoz-api-key")])
def test_bench_401_exits_2_naming_the_secret_key(uis, tmp_path, monkeypatch, contender, key):
    doc = _queries()
    doc["queries"] = [_entry(doc, "M1")]
    uis.answers[contender] = (401, {"message": "unauthorized"})
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch)
    assert code == 2 and key in lines[-1]["msg"]


def test_bench_interleaves_contenders_and_spaces_runs(uis, tmp_path, monkeypatch):
    doc = _queries()
    doc["queries"] = [_entry(doc, "M1")]
    slept = []
    monkeypatch.setattr(bench, "ROUNDS", 4)
    lines = []
    assert bench.main([], env=uis.env(tmp_path, doc), sleep=slept.append, out=lambda **f: lines.append(f)) == 0
    runs = [(r["round"], r["contender"]) for r in lines if "round" in r]
    assert runs == [(0, "grafana"), (0, "signoz"), (1, "grafana"), (1, "signoz"), (2, "signoz"), (2, "grafana"),
                    (3, "grafana"), (3, "signoz"), (4, "signoz"), (4, "grafana")]
    assert slept == [bench.GAP_S] * (len(runs) - 1)
    assert [r["warmup"] for r in lines if "round" in r][:2] == [True, True]
    summaries = [r for r in lines if "summary" in r]
    assert [(s["summary"], s["contender"], s["runs"], s["errors"], s["failed"]) for s in summaries] == [
        ("M1", "grafana", 5, 0, False), ("M1", "signoz", 5, 0, False)]
    assert lines[-1] == {"msg": "done", "cache": "off", "queries": 1, "failed": []}
    posts = [r for r in uis.requests if r[0] == "POST"]
    assert {r[2].get("authorization") for r in posts if r[1] == "/api/ds/query"} == {"Bearer g-tok"}
    assert {r[2].get("signoz-api-key") for r in posts if r[1] == "/api/v5/query_range"} == {"s-key"}
    # The same absolute range for every run: end = W1, 24 h clipped to W0.
    start, end = 1796637600000, 1796641200000
    assert {(r[3]["from"], r[3]["to"]) for r in posts if r[1] == "/api/ds/query"} == {(str(start), str(end))}
    assert {(r[3]["start"], r[3]["end"], r[3]["noCache"]) for r in posts if r[1] != "/api/ds/query"} == {(start, end, True)}


def test_bench_fills_the_trace_id_of_the_first_cycle_at_w0(uis, tmp_path, monkeypatch):
    doc = _queries()
    doc["queries"] = [_entry(doc, "T5")]
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch, rounds=0)
    assert code == 0
    (search,) = [r for r in uis.requests if r[0] == "GET"]
    assert search[1].startswith("/api/datasources/proxy/uid/o11y-tempo/api/search?")
    assert urllib.parse.parse_qs(urllib.parse.urlsplit(search[1]).query)["start"] == ["1796637600"]
    bodies = [r[3] for r in uis.requests if r[0] == "POST"]
    assert bodies[0]["queries"][0]["query"] == "first"
    assert bodies[1]["compositeQuery"]["queries"][0]["spec"]["filter"]["expression"] == "trace_id = 'first'"
    uis.traces = []
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch, rounds=0)
    assert code == 2 and "no collect.cycle trace" in lines[-1]["msg"]


def test_bench_counts_error_bodies_and_fails_a_query_over_two_errors(uis, tmp_path, monkeypatch):
    doc = _queries()
    doc["queries"] = [_entry(doc, "L2")]
    uis.answers["grafana"] = (200, {"results": {"A": {"status": 400, "error": "parse error"}}})
    uis.answers["signoz"] = (200, {"status": "error", "error": {"message": "bad filter"}})
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch, rounds=2)
    assert code == 0
    runs = [r for r in lines if "round" in r]
    assert all(r["status"] == 200 and r["error"] for r in runs)
    assert {r["error"] for r in runs} == {"A: parse error", "bad filter"}
    summaries = [r for r in lines if "summary" in r]
    assert all(s["errors"] == 3 and s["failed"] and s["p50_ms"] is None for s in summaries)
    assert lines[-1]["failed"] == ["L2/grafana", "L2/signoz"]


def test_bench_http_errors_and_bad_json_are_errors(uis, tmp_path, monkeypatch):
    doc = _queries()
    doc["queries"] = [_entry(doc, "L1")]
    uis.answers["grafana"] = (500, {"message": "boom"})
    uis.answers["signoz"] = (200, ["not", "an", "object"])
    code, lines = _run_bench(uis.env(tmp_path, doc), monkeypatch, rounds=0)
    g, s = [r for r in lines if "round" in r]
    assert (g["status"], s["status"]) == (500, 200) and "boom" in g["error"] and s["error"]


def test_bench_percentiles_are_nearest_rank_without_the_warm_up():
    runs = [{"ms": 1000.0, "warmup": True, "error": None, "rows": 1}]
    runs += [{"ms": float(i), "warmup": False, "error": None, "rows": 2} for i in range(20, 0, -1)]
    runs += [{"ms": 5000.0, "warmup": False, "error": "x", "rows": 0}]
    s = bench.summarise("M1", "grafana", runs, 0, 1)
    assert (s["first_ms"], s["p50_ms"], s["p95_ms"], s["max_ms"]) == (1000.0, 10.0, 19.0, 20.0)
    assert (s["errors"], s["failed"], s["rows"], s["runs"]) == (1, False, 2, 22)
    assert bench.nearest_rank([], 50) is None and bench.nearest_rank([7.0], 95) == 7.0


def test_bench_request_bodies():
    doc = _queries()
    t4 = _entry(doc, "T4")
    body = bench.grafana_body(t4, 0, 259200000)
    assert [t["refId"] for t in body["queries"]] == ["A", "B"]
    assert all(t["datasource"] == {"uid": "o11y-tempo"} for t in body["queries"])
    m3 = bench.grafana_body(_entry(doc, "M3"), 0, 259200000)["queries"][0]
    assert (m3["intervalMs"], m3["maxDataPoints"]) == (300000, 864)
    assert "start" not in _entry(doc, "M1")["signoz"]
    w0, w1 = bench.parse_window(f"{W0}/{W1}")
    assert bench.interval(_entry(doc, "M3"), w0, w1) == (1796637600000, 1796641200000)
    w0 = bench.parse_time("2026-12-01T00:00:00Z")
    assert bench.interval(_entry(doc, "M3"), w0, w1) == (1796641200000 - 259200000, 1796641200000)


@pytest.mark.parametrize("doc, kind, expected", [
    (_grafana_ok(3), "time_series", (2, None)),
    (_grafana_ok(3), "raw", (6, None)),
    ({"results": {}}, "raw", (0, "no results")),
])
def test_bench_grafana_rows(doc, kind, expected):
    assert bench.grafana_rows(doc, kind) == expected


@pytest.mark.parametrize("doc, expected", [
    (_signoz_ok("time_series"), (2, None)), (_signoz_ok("raw"), (4, None)), (_signoz_ok("scalar"), (2, None)),
    ({"status": "success", "data": {}}, (0, "no results")), ({"status": "error", "error": "x"}, (0, "x")),
])
def test_bench_signoz_rows(doc, expected):
    assert bench.signoz_rows(doc) == expected


def test_bench_transport_errors_and_timeouts():
    status, raw, ms = bench.post("http://127.0.0.1:1/x", {}, {}, timeout=2)
    assert status == "error" and ms >= 0
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    try:
        status, _, _ = bench.post(f"http://127.0.0.1:{listener.getsockname()[1]}/x", {}, {}, timeout=0.3)
    finally:
        listener.close()
    assert status == "timeout"


def test_bench_manifest():
    (sa, cron) = docs("bench/cronjob.yaml")
    spec = cron["spec"]
    assert (sa["kind"], cron["kind"], spec["suspend"], spec["concurrencyPolicy"]) == (
        "ServiceAccount", "CronJob", True, "Forbid")
    job = spec["jobTemplate"]["spec"]
    pod = job["template"]["spec"]
    (container,) = pod["containers"]
    assert job["activeDeadlineSeconds"] == 3600 and pod["automountServiceAccountToken"] is False
    assert container["command"] == ["python3", "-u", "/app/bench.py"]
    assert container["resources"] == {"requests": {"cpu": "50m", "memory": "64Mi"}, "limits": {"memory": "256Mi"}}
    assert {v["name"]: v for v in pod["volumes"]}["secrets"]["secret"]["secretName"] == "o11y-bench"
    kust = load("bench/kustomization.yaml")
    assert kust["configMapGenerator"] == [{"name": "o11y-bench", "files": ["bench.py", "queries.json", "queries-b.json"]}]
    loki = load("values-loki.yaml")["singleBinary"]["affinity"]
    assert pod["affinity"] == loki
    assert "o11y-compare/o11y-bench" in (REPO / "ci" / "non-backup-cronjobs.txt").read_text().split()


def test_bench_validates_the_committed_queries_b():
    assert bench.validate(_queries_b()) == []


def test_bench_b_runs_grafana_only_with_only_the_grafana_token(uis, tmp_path, monkeypatch):
    doc = _queries_b()
    doc["queries"] = [_entry(doc, "S1"), _entry(doc, "H3")]
    code, lines = _run_bench(uis.env(tmp_path, doc, signoz_key=None), monkeypatch, rounds=2)
    assert code == 0
    assert {r[1] for r in uis.requests} == {"/api/ds/query"}
    runs = [r for r in lines if "round" in r]
    assert {r["contender"] for r in runs} == {"grafana"} and len(runs) == 2 * 3
    assert [(s["summary"], s["contender"], s["rows"]) for s in lines if "summary" in s] == [
        ("S1", "grafana", 2), ("H3", "grafana", 6)]
    s1 = [r[3] for r in uis.requests][0]["queries"][0]
    assert s1["intervalMs"] == 300000 and s1["datasource"] == {"uid": "o11y-prom"}


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d["queries"][0].update(signoz={"noCache": True}), "signoz body in experiment b"),
    (lambda d: d["queries"][0].pop("grafana"), "missing grafana body"),
    (lambda d: d.update(experiment="c"), "experiment 'c'"),
])
def test_bench_b_bad_queries_exit_2(uis, tmp_path, monkeypatch, mutate, message):
    doc = _queries_b()
    mutate(doc)
    code, lines = _run_bench(uis.env(tmp_path, doc, signoz_key=None), monkeypatch)
    assert code == 2 and uis.requests == [] and message in lines[-1]["msg"]


# Measurement: scripts/o11y-compare-measure.py with a fake kubectl and a fake clock.

measure = _script("o11y-compare-measure.py")
GO_LIVE = "2026-12-07T10:20:00Z"
NOW = "2026-12-11T12:30:00Z"
RATE = 0.5


def test_sent_counters_use_the_collector_names():
    # otel-fanout exposes its exporter counters without the _total suffix.
    for kind, name in (("traces", "spans"), ("logs", "log_records"), ("metrics", "metric_points")):
        assert f"otelcol_exporter_sent_{name}{{" in measure.sent_query(kind, "otlp_http/tempo", False, "3600s")
        assert f"otelcol_exporter_send_failed_{name}{{" in measure._hourly_query(kind, True)
        assert "_total" not in measure.sent_query(kind, "otlp_http/tempo", False, "3600s")
FAKE_KUBECTL = f"""#!{sys.executable}
import json, os, sys, urllib.request
body = json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read()}}).encode()
req = urllib.request.Request(os.environ["FAKE_KUBECTL_URL"], data=body, method="POST")
with urllib.request.urlopen(req, timeout=30) as resp:
    doc = json.loads(resp.read())
sys.stdout.write(doc["out"])
sys.stderr.write(doc.get("err", ""))
sys.exit(doc["rc"])
"""


def _ts(text):
    return measure.parse_time(text, "t").timestamp()


def _typed(v):
    if v is None:
        return {}
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    return {"stringValue": v}


class World:
    """The cluster as the fake kubectl sees it: items at RATE per second per contender and signal."""

    def __init__(self):
        self.calls, self.sql = [], []
        self.bad_hours: dict[str, list[str]] = {}
        self.factor = {}
        self.restarts, self.starts = [], []
        self.ch_ratio = 0.5
        self.services = list(measure.SERVICES)
        self.metric_services = list(measure.SERVICES)
        self.fail_sql = None
        self.fault = None
        self.job_status = {"succeeded": 1, "startTime": "2026-12-11T12:30:00Z", "completionTime": "2026-12-11T12:50:00Z"}
        self.bench_log = [{"summary": q, "contender": c, "rows": 3, "errors": 0, "failed": False}
                          for q in ("L3", "L4", "T3", "T4", "T5") for c in ("grafana", "signoz")]
        self.bench_log.append({"msg": "done", "cache": "off", "failed": []})
        self.created = []
        self.honeycomb_from = None
        # Experiment B's query APIs: o11y-compare Prometheus, Tempo instant and per-minute queries, Loki ranges.
        self.sli = {"availability": 0.995, "latency": 0.99}
        self.span_counts = {"all": 1000, "5xx": 5, "slow": 10}
        self.compare = []
        self.population = []
        self.alert_fault = None
        self.prom_true = None
        self.fail_raw = None
        self.sinks = ("signoz_pods", "signoz_talos")

    def __call__(self, argv, stdin):
        self.calls.append((argv, stdin))
        args = [a for a in argv if not a.startswith("--request-timeout")]
        if args[:2] == ["get", "--raw"]:
            if self.fail_raw and self.fail_raw in urllib.parse.unquote_plus(args[2]):
                return 1, ""
            url = urllib.parse.urlsplit(args[2])
            return self.raw(url.path, {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()})
        if "clickhouse-client" in args:
            return self.clickhouse(stdin)
        if "deployment" in args:
            env = [{"name": "DASHBOARD_FAULT", "value": self.fault}] if self.fault else []
            return 0, json.dumps({"spec": {"template": {"spec": {"containers": [{"name": "web", "env": env}]}}}})
        if "--dry-run=client" in args:
            return 0, json.dumps({"kind": "Job", "metadata": {"name": args[4]}, "spec": {"template": {"spec": {
                "containers": [{"name": "bench", "env": [{"name": "BENCH_WINDOW", "value": ""}]}]}}}})
        if args[2:4] == ["create", "-f"]:
            self.created.append(json.loads(stdin))
            return 0, "job.batch/x created\n"
        if args[2:4] == ["get", "job"]:
            return 0, json.dumps({"status": self.job_status})
        if args[2] == "logs":
            return 0, "\n".join(json.dumps(x) for x in self.bench_log) + "\nnot json\n"
        if args[2:4] == ["get", "pods"]:
            return 0, json.dumps({"items": [{"spec": {"nodeName": "homelab-w-1"}}]})
        if args[2:4] == ["get", "pod"]:
            return 0, json.dumps({"spec": {"nodeName": "homelab-w-1"}})
        return 1, ""

    def vector(self, value, metric=None):
        return 0, json.dumps({"status": "success", "data": {"resultType": "vector", "result": [] if value is None else [
            {"metric": metric or {}, "value": [0, str(value)]}]}})

    def raw(self, path, p):
        q = p.get("query") or p.get("q") or ""
        if "prometheus-o11y-compare" in path:
            return self.o11y_prom(path, q, p)
        if path.endswith("/loki/api/v1/query_range"):
            return 0, json.dumps({"data": {"result": [{"stream": {}, "values": [["1", "x"]] * 7}]}})
        if path.endswith("/api/search"):
            return 0, json.dumps({"traces": [{"traceID": "t"}] * 3})
        if path.endswith("/api/metrics/query"):
            return 0, json.dumps({"series": self.tempo_instant(q)})
        if path.endswith("/api/metrics/query_range") and p.get("step") == "60s":
            return self.tempo_minutes(q, int(p["start"]), int(p["end"]))
        if path.endswith("/api/v1/query_range"):
            return self.hourly(q, int(p["start"]), int(p["end"]))
        if path.endswith("/loki/api/v1/query"):
            secs = int(q.split("[")[1].split("s]")[0])
            return self.vector(RATE * secs * self.factor.get("loki", 1))
        if path.endswith("/api/metrics/query_range"):
            a, b = int(p["start"]), int(p["end"])
            value = RATE * (b - a) * self.factor.get("tempo", 1)
            return 0, json.dumps({"series": [{"labels": [], "samples": [
                {"timestampMs": str(a * 1000), "value": 99999}, {"timestampMs": str(b * 1000), "value": value}]}]})
        at = int(p["time"])
        if "increase(otelcol_exporter_" in q:
            secs = int(q.split("[")[-1].split("s]")[0])
            exporter = q.split('exporter="')[1].split('"')[0]
            if "send_failed" in q:
                return self.vector(3600 * len(self.bad_hours.get(exporter, [])))
            if exporter == "otlp_http/honeycomb" and self.honeycomb_from:
                secs = max(0, min(secs, at - _ts(self.honeycomb_from)))
            return self.vector(RATE * secs)
        if "vector_component_sent_events_total" in q:
            sent = dict(zip(("signoz_pods", "signoz_talos"), (7_000_000, 1_400_000) if "[604800s]" in q else (1_100_000, 200_000)))
            return 0, json.dumps({"status": "success", "data": {"result": [
                {"metric": {"component_id": k}, "value": [at, str(sent[k])]} for k in self.sinks]}})
        if "vector_log_events_total" in q:
            return self.vector(700_000 if "[604800s]" in q else 140_000)
        if 'prometheus_tsdb_head_samples_appended_total{job="kube-prometheus-stack-prometheus"}' in q:
            return self.vector(898_000_000)
        if "count({__name__" in q:
            return self.vector(100_000)
        if "kube_pod_container_status_restarts_total" in q:
            return 0, json.dumps({"status": "success", "data": {"result": [
                {"metric": r, "value": [at, "1"]} for r in self.restarts if r["namespace"] in q]}})
        if "last_terminated_reason" in q:
            return self.vector(1, {"reason": "OOMKilled"})
        if "kube_pod_start_time" in q:
            return 0, json.dumps({"status": "success", "data": {"result": [
                {"metric": {"pod": pod}, "value": [at, str(_ts(t))]} for ns_, pod, t in self.starts if ns_ in q]}})
        if "kubelet_volume_stats_capacity_bytes" in q:
            return self.vector(self.ch_ratio)
        if "kubelet_volume_stats_used_bytes" in q:
            return self.vector(at * 2)
        if "prometheus_tsdb_storage_blocks_bytes" in q:
            return self.vector(at * 3)
        if "prometheus_tsdb_" in q:
            return self.vector(7)
        if "node_cpu_seconds_total" in q:
            return self.vector(0.25, {"instance": "10.0.0.4:9100"})
        if "node_uname_info" in q:
            return self.vector(1, {"instance": "10.0.0.4:9100", "nodename": "homelab-w-1"})
        return 1, ""

    def hourly(self, q, start, end):
        result = []
        for exporter in ("otlp_http/signoz", "otlp_http/loki", "otlp_http/tempo", "otlp_http/prom", "otlp_http/honeycomb"):
            values = []
            for t in range(start, end + 1, 3600):
                hour = measure.iso(datetime.fromtimestamp(t - 3600, timezone.utc))
                if "send_failed" in q:
                    values.append([t, "5" if hour in self.bad_hours.get(exporter, []) else "0"])
                elif exporter == "otlp_http/honeycomb" and self.honeycomb_from and t - 3600 < _ts(self.honeycomb_from):
                    values.append([t, "0"])
                else:
                    values.append([t, str(RATE * 3600)])
            result.append({"metric": {"exporter": exporter}, "values": values})
        return 0, json.dumps({"status": "success", "data": {"resultType": "matrix", "result": result}})

    def o11y_prom(self, path, q, p):
        if path.endswith("/api/v1/query_range"):
            t0, t1 = self.prom_true or (0, -1)
            values = [[t, "0.1"] for t in range(int(p["start"]), int(p["end"]) + 1, int(p["step"])) if t0 <= t <= t1]
            return 0, json.dumps({"status": "success", "data": {"result": [{"metric": {}, "values": values}] if values else []}})
        return self.vector(self.sli["latency" if 'le="0.1"' in q else "availability"])

    def tempo_instant(self, q):
        if "compare(" in q:
            return self.compare
        by = re.search(r"by \(span\.([\w.]+)\)", q)
        if by:
            fixed = {k: json.loads(v) for k, v in re.findall(r"&& span\.([\w.]+)=(\"[^\"]*\"|true|false|\d+)", q)}
            bad = "(span.http.response.status_code >= 500 || duration > 100ms)" in q
            groups = {}
            for attrs, is_bad in self.population:
                if (is_bad or not bad) and all(attrs.get(k) == v for k, v in fixed.items()):
                    v = attrs.get(by[1])
                    groups[json.dumps(v)] = groups.get(json.dumps(v), 0) + 1
            return [{"labels": [{"key": f"span.{by[1]}", "value": _typed(json.loads(k))}], "value": n}
                    for k, n in groups.items()]
        kind = "5xx" if ">= 500" in q else "slow" if "duration > 100ms" in q else "all"
        return [{"labels": [], "value": self.span_counts[kind]}]

    def tempo_minutes(self, q, start, end):
        fs, fe = (_ts(t) for t in self.alert_fault)
        bad = 1 if ">= 500" in q else 2 if "duration > 100ms" in q else None
        samples = [{"timestampMs": str(t * 1000), "value": (bad if fs < t <= fe else 0) if bad else 10}
                   for t in range(start + 60, end + 1, 60)]
        return 0, json.dumps({"series": [{"labels": [], "samples": samples}]})

    def clickhouse(self, sql):
        self.sql.append(sql)
        if self.fail_sql and self.fail_sql in sql:
            return 1, ""
        if sql.startswith("SELECT uniqExact") and "FROM o11y_bench." in sql:
            return 0, "8\n"
        if sql.startswith(("SELECT count()", "SELECT uniqExact")):
            times = [_ts(t.replace(" ", "T") + "Z") for t in re.findall(r"toDateTime64\('([^']+)'", sql)]
            nums = [int(n) / 1e9 for n in re.findall(r"timestamp [<>]=? (\d+)", sql)]
            bounds = times or nums
            if not bounds:
                return 0, "123456\n"
            store = "signoz_traces" if "signoz_index_v3" in sql else "signoz_logs"
            return 0, f"{int(RATE * (bounds[1] - bounds[0]) * self.factor.get(store, 1))}\n"
        if sql.startswith("SELECT engine, engine_full"):
            return 0, "ReplicatedMergeTree\tReplicatedMergeTree('/p', '{replica}') ORDER BY x TTL t SETTINGS index_granularity = 8192\n"
        if "FROM system.parts" in sql:
            if "'o11y_bench'" in sql:
                return 0, "1000\t10\n"
            return 0, "500000\t5000\n"
        if "DISTINCT serviceName" in sql:
            return 0, "".join(s + "\n" for s in self.services)
        if "DISTINCT resource_attrs" in sql:
            return 0, "".join(s + "\n" for s in self.metric_services)
        if "getSetting" in sql:
            return 0, "false\tfalse\n"
        return 0, ""


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            rc, out = w(req["argv"], req["stdin"])
            raw = json.dumps({"rc": rc, "out": out, "err": "" if rc == 0 else "fake: no answer\n"}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = bindir / "kubectl"
    fake.write_text(FAKE_KUBECTL)
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_KUBECTL_URL", f"http://127.0.0.1:{httpd.server_address[1]}")
    monkeypatch.setenv("O11Y_MEASURE_NOW", NOW)
    monkeypatch.delenv("O11Y_MEASURE_KUBECTL", raising=False)
    w.out = tmp_path / "out"
    w.out.mkdir()
    yield w
    httpd.shutdown()
    httpd.server_close()


def _measure(world, *args, go_live=GO_LIVE):
    return measure.main([*args, "--go-live-a", go_live, "--out", str(world.out)])


def _check(world):
    assert _measure(world, "--check") == 0
    return json.loads((world.out / "check.json").read_text())


def test_check_splits_periods_on_failed_sends_and_suggests_a_window(world):
    world.bad_hours = {"otlp_http/tempo": ["2026-12-07T14:00:00Z"]}
    world.restarts = [{"namespace": "o11y-compare", "pod": "loki-0", "container": "loki"}]
    world.starts = [("o11y-compare", "tempo-0", "2026-12-09T03:10:00Z"), ("signoz", "signoz-otel-collector-x", "2026-12-01T00:00:00Z")]
    doc = _check(world)
    assert doc["range"] == ["2026-12-07T11:00:00Z", "2026-12-11T12:00:00Z"]
    assert [(p["start"], p["end"], p["complete"]) for p in doc["periods"]] == [
        ("2026-12-07T11:00:00Z", "2026-12-07T14:00:00Z", True),
        ("2026-12-07T15:00:00Z", "2026-12-11T12:00:00Z", True)]
    assert doc["suggested_window"]["window"] == "2026-12-07T15:00:00Z/2026-12-10T15:00:00Z"
    assert {(p["contender"], p["signal"]) for p in doc["pairs"]} == set(measure.PAIRS["a"])
    tempo = [p for p in doc["pairs"] if p["exporter"] == "otlp_http/tempo"][0]
    assert tempo["failed"] == 3600 and tempo["first_point"] == "2026-12-07T11:00:00Z"
    assert tempo["last_point"] == "2026-12-11T12:00:00Z"
    # Restarts are listed, the second period still runs through the tempo-0 recreation.
    assert [(r["pod"], r["kind"], r["reason"]) for r in doc["restarts"]] == [
        ("loki-0", "restart", "OOMKilled"), ("tempo-0", "start", "pod created or recreated")]


def test_check_counts_outside_one_percent_make_a_period_incomplete(world):
    world.factor = {"tempo": 0.98}
    doc = _check(world)
    (period,) = doc["periods"]
    assert period["complete"] is False
    assert [c["agree"] for c in period["counts"] if c["contender"] == "grafana" and c["signal"] == "traces"] == [False]
    assert doc["suggested_window"] is None and doc["complete_at"] == "2026-12-14T12:00:00Z"
    world.factor = {"loki": 1.009}
    assert _check(world)["periods"][0]["complete"] is True


def test_check_before_72_hours_gives_the_hour_it_completes(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2026-12-08T12:30:00Z")
    doc = _check(world)
    assert doc["suggested_window"] is None and doc["complete_at"] == "2026-12-10T11:00:00Z"
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2026-12-07T10:50:00Z")
    doc = _check(world)
    assert doc["periods"] == [] and "less than one whole hour" in doc["note"]


def test_go_live_parsing(world, capsys):
    assert _measure(world, "--check", go_live="yesterday") == 2
    assert "--go-live-a" in capsys.readouterr().err
    assert measure.main(["--check", "--go-live-a", GO_LIVE, "--go-live-b", "2026-12-20", "--out", str(world.out)]) == 2
    assert "--go-live-b" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        measure.main(["--go-live-a", GO_LIVE])


def test_out_is_refused_in_a_tracked_directory(world, tmp_path, capsys):
    assert measure.main(["--check", "--go-live-a", GO_LIVE, "--out", str(REPO / "docs")]) == 2
    assert "not git-ignored" in capsys.readouterr().err
    assert measure.main(["--check", "--go-live-a", GO_LIVE, "--out", str(tmp_path / "missing")]) == 2
    assert measure.main(["--check", "--go-live-a", GO_LIVE]) == 2
    repo = tmp_path / "repo"
    (repo / "results").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / ".gitignore").write_text("results/\n")
    assert measure.main(["--check", "--go-live-a", GO_LIVE, "--out", str(repo / "results")]) == 0
    (repo / ".gitignore").write_text("")
    assert measure.main(["--check", "--go-live-a", GO_LIVE, "--out", str(repo / "results")]) == 2


WINDOW = "2026-12-07T15:00:00Z/2026-12-10T15:00:00Z"


@pytest.mark.parametrize("window, message", [
    ("2026-12-07T15:00:00Z", "<W0>/<W1>"),
    ("2026-12-07T15:30:00Z/2026-12-10T15:30:00Z", "whole hours"),
    ("2026-12-07T15:00:00Z/2026-12-10T14:00:00Z", "shorter than 72 h"),
    ("2026-12-08T12:00:00Z/2026-12-11T12:00:00Z", "at least 1 h ago"),
    ("2026-12-07T10:00:00Z/2026-12-10T10:00:00Z", "not inside a complete period"),
])
def test_window_bounds(world, capsys, window, message):
    _check(world)
    assert _measure(world, "--works", "--window", window) == 2
    assert message in capsys.readouterr().err


def test_min_hours_allows_a_shorter_window_and_stays_bounded(world, capsys):
    _check(world)
    short = "2026-12-07T15:00:00Z/2026-12-08T15:00:00Z"
    assert _measure(world, "--works", "--window", short) == 2
    assert "shorter than 72 h" in capsys.readouterr().err
    assert _measure(world, "--works", "--window", short, "--min-hours", "24") == 0
    assert _measure(world, "--works", "--window", short, "--min-hours", "0") == 2
    assert "--min-hours" in capsys.readouterr().err


def test_signoz_counts_are_distinct_items(world):
    _check(world)
    counts = [sql for sql in world.sql if "signoz_index_v3 WHERE" in sql or "logs_v2 WHERE" in sql]
    assert counts and all(sql.startswith("SELECT uniqExact(") for sql in counts)


def test_window_needs_a_matching_check_json(world, capsys):
    assert _measure(world, "--works", "--window", WINDOW) == 2
    assert "check.json" in capsys.readouterr().err
    _check(world)
    assert _measure(world, "--works", "--window", WINDOW, go_live="2026-12-07T09:00:00Z") == 2
    assert "another experiment" in capsys.readouterr().err


def test_window_at_most_13_days_after_go_live(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2026-12-25T12:00:00Z")
    _check(world)
    assert _measure(world, "--works", "--window", "2026-12-18T00:00:00Z/2026-12-21T00:00:00Z") == 2
    assert "13 days" in capsys.readouterr().err


def _b(world, *args, go_live_b="2026-12-14T10:05:00Z"):
    return measure.main([*args, "--go-live-a", GO_LIVE, "--go-live-b", go_live_b, "--out", str(world.out)])


def test_experiment_b_window_must_contain_the_fault_window(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2026-12-18T12:00:00Z")
    assert _b(world, "--check") == 0
    check = json.loads((world.out / "check.json").read_text())
    assert check["experiment"] == "b" and "complete_at" not in check
    assert {(p["contender"], p["signal"]) for p in check["pairs"]} == set(measure.PAIRS["b"])
    window = "2026-12-14T11:00:00Z/2026-12-17T11:00:00Z"
    assert _b(world, "--works", "--window", window) == 2
    assert "no DASHBOARD_FAULT" in capsys.readouterr().err
    world.fault = "fr-light@2026-12-15T09:00:00Z"
    assert _b(world, "--works", "--window", window) == 2
    assert "not fr-light" in capsys.readouterr().err
    world.fault = "fr-light@2026-12-17T09:00:00Z/2026-12-17T15:00:00Z"
    assert _b(world, "--works", "--window", window) == 2
    assert "fault window 2026-12-17T09:00:00Z/2026-12-17T15:00:00Z" in capsys.readouterr().err
    world.fault = "fr-light@2026-12-15T09:00:00Z/2026-12-15T15:00:00Z"
    assert _b(world, "--works", "--window", window) == 0
    works = json.loads((world.out / "works.json").read_text())
    honeycomb = [r for r in works["items"]["1_every_signal_arrives"]["rows"] if r["contender"] == "honeycomb"]
    assert honeycomb[0]["agree"] is True


def _baseline(world, **extra):
    path = world.out / "baseline.json"
    path.write_text(json.dumps({"signoz_traces": {"bytes": 1800, "rows": 0},
                                "signoz_metrics": {"bytes": 173000, "rows": 10}, **extra}))
    return str(path)


def test_disk_refused_at_the_weekend_at_night_and_at_80_percent(world, monkeypatch, capsys):
    _check(world)
    base = _baseline(world)
    for at, nxt in (("2026-12-12T12:00:00Z", "2026-12-14T08:00:00Z"), ("2026-12-11T19:00:00Z", "2026-12-14T08:00:00Z"),
                    ("2026-12-10T06:59:00Z", "2026-12-10T08:00:00Z")):
        monkeypatch.setenv("O11Y_MEASURE_NOW", at)
        assert _measure(world, "--disk", "--window", WINDOW, "--baseline", base) == 2
        assert f"may start at {nxt}" in capsys.readouterr().err
    monkeypatch.setenv("O11Y_MEASURE_NOW", NOW)
    world.ch_ratio = 0.8
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline", base) == 2
    assert "80.0% used" in capsys.readouterr().err
    assert not any("CREATE" in s or "DROP" in s for s in world.sql)


@pytest.mark.parametrize("content", [None, "not json", '{"signoz_traces": {"bytes": 1}}'])
def test_disk_needs_a_baseline(world, capsys, content):
    _check(world)
    args = ["--disk", "--window", WINDOW]
    if content is not None:
        (world.out / "b.json").write_text(content)
        args += ["--baseline", str(world.out / "b.json")]
    assert _measure(world, *args) == 2
    assert "--baseline" in capsys.readouterr().err


def test_disk_figures(world):
    _check(world)
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline",
                    _baseline(world, signoz_meter={"bytes": 100, "rows": 1})) == 0
    doc = json.loads((world.out / "disk.json").read_text())
    lines = doc["lines"]
    window_s = 72 * 3600
    # Items are distinct spans and records; the rows a retried insert wrote twice are counted apart.
    assert lines["signoz_traces"]["bytes"] == 3000 and lines["signoz_traces"]["items"] == 8
    assert lines["signoz_traces"]["duplicate_rows"] == 2 and lines["signoz_traces"]["bytes_per_item"] == 375
    assert lines["signoz_logs"]["bytes"] == 2000 and lines["signoz_logs"]["items"] == 8
    assert lines["signoz_logs"]["duplicate_rows"] == 2
    assert lines["signoz_metrics"]["items"] == RATE * window_s and lines["signoz_metrics"]["samples_v4_rows"] == 10
    assert lines["signoz_span_metrics"]["samples_v4_rows"] == 10 and "bytes_per_item" not in lines["signoz_span_metrics"]
    full = lines["signoz_traces_full"]
    assert (full["bytes"], full["items_held"]) == (500000 - 1800, 123456) and "invalid" not in full
    assert full["window_bytes"] == pytest.approx((500000 - 1800) / 123456 * 8)
    assert lines["shared"]["signoz_meter"]["growth_bytes"] == 500000 - 100
    assert lines["shared"]["signoz_metadata"]["growth_bytes"] is None
    assert lines["loki"]["bytes"] == 2 * window_s and lines["loki"]["items"] == RATE * window_s
    assert lines["tempo"]["items"] == RATE * window_s
    assert lines["prometheus"]["bytes"] == 3 * window_s and lines["prometheus"]["items"] == RATE * window_s
    assert lines["prometheus"]["wal_bytes"] == 7
    creates = [s for s in world.sql if s.startswith("CREATE TABLE")]
    assert len(creates) == 9
    assert all("ENGINE = MergeTree() SETTINGS index_granularity = 8192" in s and "TTL" not in s for s in creates)
    drops = [i for i, s in enumerate(world.sql) if s == "DROP DATABASE IF EXISTS o11y_bench"]
    made = [i for i, s in enumerate(world.sql) if s.startswith("CREATE")]
    assert len(drops) == 2 and drops[0] < min(made) and drops[1] > max(made)
    inserts = [s for s in world.sql if s.startswith("INSERT")]
    assert any("scope_name = 'homelab-dashboard'" in s for s in inserts)
    assert any(r"metric_name LIKE 'signoz\\_%'" in s and "NOT" not in s.split("WHERE")[1][:5] for s in inserts)


def test_disk_marks_full_footprints_invalid_with_other_sources(world):
    world.services = [*measure.SERVICES, "vector"]
    world.metric_services = [*measure.SERVICES, ""]
    _check(world)
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline", _baseline(world)) == 0
    lines = json.loads((world.out / "disk.json").read_text())["lines"]
    assert lines["signoz_traces_full"]["invalid"] == "other sources: 'vector'"
    assert lines["signoz_metrics_full"]["invalid"] == "other sources: ''"
    assert "invalid" not in lines["signoz_traces"]


def test_disk_drops_o11y_bench_when_a_copy_fails(world):
    _check(world)
    world.fail_sql = "INSERT INTO o11y_bench.logs_v2"
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline", _baseline(world)) == 0
    lines = json.loads((world.out / "disk.json").read_text())["lines"]
    assert "error" in lines["signoz_logs"] and lines["signoz_traces"]["bytes"] == 3000
    assert world.sql[-1].startswith("SELECT") and world.sql.count("DROP DATABASE IF EXISTS o11y_bench") == 2
    world.sql.clear()
    world.fail_sql = "CREATE DATABASE"
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline", _baseline(world)) == 1
    assert world.sql[-1] == "DROP DATABASE IF EXISTS o11y_bench"


def test_disk_in_b_marks_the_grafana_stores_invalid_after_59_days(world, monkeypatch):
    world.fault = "fr-light@2027-02-03T09:00:00Z/2027-02-03T15:00:00Z"
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2027-02-05T12:00:00Z")
    assert _b(world, "--check", go_live_b="2027-02-02T09:30:00Z") == 0
    assert _b(world, "--disk", "--window", "2027-02-02T10:00:00Z/2027-02-05T10:00:00Z",
              go_live_b="2027-02-02T09:30:00Z") == 0
    lines = json.loads((world.out / "disk.json").read_text())["lines"]
    assert "59 days" in lines["loki"]["invalid"] and "60 days (#2488)" in lines["tempo"]["invalid"]
    assert "invalid" in lines["prometheus"] and lines["honeycomb"]["bytes"] is None


def test_scratch_engine():
    full = "ReplicatedReplacingMergeTree('/p', '{replica}', ver) PARTITION BY x ORDER BY y TTL z SETTINGS a = 1, b = 'v'"
    assert measure.scratch_engine("ReplicatedReplacingMergeTree", full) == "ReplacingMergeTree(ver) SETTINGS a = 1, b = 'v'"
    assert measure.scratch_engine("MergeTree", "MergeTree ORDER BY y") == "MergeTree()"


def test_bench_job_runs_on_the_window(world, monkeypatch):
    _check(world)
    monkeypatch.setattr(measure, "POLL_S", 0)
    assert _measure(world, "--bench", "--window", WINDOW) == 0
    doc = json.loads((world.out / "bench.json").read_text())
    (job,) = world.created
    assert job["spec"]["template"]["spec"]["containers"][0]["env"] == [{"name": "BENCH_WINDOW", "value": WINDOW}]
    assert doc["job"] == "o11y-bench-20261211123000" and doc["succeeded"] and doc["cache"] == "off"
    assert doc["node_cpu"] == {"homelab-w-1": 0.25} and doc["bench_node"] == "homelab-w-1"
    assert set(doc["store_nodes"].values()) == {"homelab-w-1"} and len(doc["summaries"]) == 10
    world.job_status = {}
    monkeypatch.setattr(measure, "BENCH_WAIT_S", 0)
    assert _measure(world, "--bench", "--window", WINDOW) == 1


def test_works_answers_the_script_items(world, capsys):
    _check(world)
    assert _measure(world, "--works", "--window", WINDOW) == 0
    items = json.loads((world.out / "works.json").read_text())["items"]
    assert items["1_every_signal_arrives"]["ok"] and items["4_search_and_filter_same_rows"]["ok"] is None
    (world.out / "bench.json").write_text(json.dumps({"summaries": world.bench_log[:-1]}))
    world.restarts = [{"namespace": "signoz", "pod": "chi-signoz-clickhouse-cluster-0-0-0", "container": "clickhouse"}]
    assert _measure(world, "--works", "--window", WINDOW) == 0
    items = json.loads((world.out / "works.json").read_text())["items"]
    assert items["4_search_and_filter_same_rows"]["ok"] and items["5_span_attributes_and_trace_id"]["ok"]
    assert items["6_complete_no_refusal_restarts_listed"]["restarts"][0]["pod"] == "chi-signoz-clickhouse-cluster-0-0-0"
    assert [items[k]["by"] for k in ("2_panels_render", "3_trace_to_logs", "7_operator_check")] == ["operator"] * 3


def test_kubectl_failure_names_the_step(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_KUBECTL", str(world.out / "no-such-kubectl"))
    assert _measure(world, "--check") == 1
    assert "error: step sent logs: kubectl failed" in capsys.readouterr().err


def test_clickhouse_tsv_fields_are_unescaped():
    # engine_full comes back as TSV with quoted paths escaped; the scratch engine needs them plain.
    assert measure.tsv_value(r"MergeTree() SETTINGS v = \'v3\'") == "MergeTree() SETTINGS v = 'v3'"
    assert measure.tsv_value(r"a\tb\\c\nd") == "a\tb\\c\nd"


def test_disk_copies_spans_and_records_in_six_hour_chunks(world):
    _check(world)
    assert _measure(world, "--disk", "--window", WINDOW, "--baseline", _baseline(world)) == 0
    inserts = [sql for sql in world.sql if sql.startswith("INSERT INTO o11y_bench.")]
    for table in ("signoz_index_v3", "signoz_error_index_v2", "logs_v2"):
        assert sum(f"o11y_bench.{table} SELECT" in sql for sql in inserts) == 72 // 6, table
    assert sum("o11y_bench.samples_v4 SELECT" in sql for sql in inserts) == 1


# Experiment B without SigNoz, and its own modes.

B_LIVE = "2026-12-21T17:30:00Z"
B_NOW = "2026-12-24T18:30:00Z"
FAULT_B = ("2026-12-24T10:00:00Z", "2026-12-24T16:00:00Z")
HUNT = "2026-12-24T10:00:00Z/2026-12-24T17:00:00Z"


def _no_signoz(world):
    assert world.sql == [] and not any("clickhouse-client" in argv for argv, _ in world.calls)
    assert not any("signoz" in " ".join(argv) for argv, _ in world.calls)


def test_check_in_b_keeps_honeycomb_apart_from_its_first_hour(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.honeycomb_from = "2026-12-24T09:00:00Z"
    world.bad_hours = {"otlp_http/honeycomb": ["2026-12-24T12:00:00Z"]}
    assert _b(world, "--check", go_live_b=B_LIVE) == 0
    doc = json.loads((world.out / "check.json").read_text())
    assert set(measure.PAIRS["b"]) == {("grafana", "traces"), ("grafana", "logs"), ("grafana", "metrics"),
                                       ("honeycomb", "traces")}
    # The Grafana stack's period runs from B's go-live; Honeycomb neither starts nor splits it.
    assert [(p["start"], p["end"], p["complete"]) for p in doc["periods"]] == [
        ("2026-12-21T18:00:00Z", "2026-12-24T18:00:00Z", True)]
    assert {c["contender"] for c in doc["periods"][0]["counts"]} == {"grafana"}
    assert [(p["start"], p["end"], p["complete"]) for p in doc["honeycomb_periods"]] == [
        ("2026-12-24T09:00:00Z", "2026-12-24T12:00:00Z", True), ("2026-12-24T13:00:00Z", "2026-12-24T18:00:00Z", True)]
    assert {c["contender"] for p in doc["honeycomb_periods"] for c in p["counts"]} == {"honeycomb"}
    honeycomb = [p for p in doc["pairs"] if p["contender"] == "honeycomb"][0]
    assert honeycomb["first_point"] == "2026-12-24T09:00:00Z"
    _no_signoz(world)


def test_check_in_b_before_honeycomb_sends(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.honeycomb_from = "2026-12-30T00:00:00Z"
    assert _b(world, "--check", go_live_b=B_LIVE) == 0
    doc = json.loads((world.out / "check.json").read_text())
    assert doc["periods"][0]["complete"] is True and doc["honeycomb_periods"] == []


def test_disk_in_b_reads_no_clickhouse_and_needs_no_baseline(world, monkeypatch, capsys):
    world.fault = "fr-light@2027-01-27T10:00:00Z/2027-01-27T16:00:00Z"
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2027-01-29T12:00:00Z")
    assert _b(world, "--check", go_live_b="2027-01-26T09:30:00Z") == 0
    window = "2027-01-26T10:00:00Z/2027-01-29T10:00:00Z"
    assert _b(world, "--disk", "--window", window, go_live_b="2027-01-26T09:30:00Z") == 0
    lines = json.loads((world.out / "disk.json").read_text())["lines"]
    assert set(lines) == {"loki", "tempo", "prometheus", "honeycomb"}
    assert not any("invalid" in v for v in lines.values())
    assert lines["honeycomb"]["items"] == RATE * 72 * 3600 and lines["prometheus"]["items"] == RATE * 72 * 3600
    _no_signoz(world)
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2027-01-30T12:00:00Z")
    assert _b(world, "--disk", "--window", window, go_live_b="2027-01-26T09:30:00Z") == 2
    assert "may start at 2027-02-01T08:00:00Z" in capsys.readouterr().err


def test_bench_in_b_runs_queries_b_and_reads_no_clickhouse(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.fault = "fr-light@" + "/".join(FAULT_B)
    monkeypatch.setattr(measure, "POLL_S", 0)
    world.bench_log = [{"summary": "S1", "contender": "grafana", "rows": 2, "errors": 0, "failed": False},
                       {"msg": "done", "cache": "off", "failed": []}]
    assert _b(world, "--check", go_live_b=B_LIVE) == 0
    window = "2026-12-21T18:00:00Z/2026-12-24T17:00:00Z"
    assert _b(world, "--bench", "--window", window, "--min-hours", "71", go_live_b=B_LIVE) == 0
    (job,) = world.created
    assert job["spec"]["template"]["spec"]["containers"][0]["env"] == [
        {"name": "BENCH_WINDOW", "value": window}, {"name": "BENCH_QUERIES", "value": "/app/queries-b.json"}]
    doc = json.loads((world.out / "bench.json").read_text())
    assert doc["cache"] == "off" and "use_query_condition_cache" not in doc
    assert set(doc["store_nodes"]) == {"o11y-compare/loki-0", "o11y-compare/tempo-0", "o11y-compare/prometheus-o11y-compare-0"}
    _no_signoz(world)


def _range(world, mode, *extra, fault=True):
    if fault:
        world.fault = "fr-light@" + "/".join(FAULT_B)
    return measure.main([f"--{mode}", "--range", HUNT, "--go-live-b", B_LIVE, *extra, "--out", str(world.out)])


def _series(kind, key, value, n):
    labels = [{"key": "__meta_type", "value": {"stringValue": f'"{kind}"'}}, {"key": key, "value": _typed(value)}]
    return {"labels": labels, "value": n}


def _compare_naming_the_cause():
    out = []
    for key in ("span.app.lang", "span.app.theme", "span.http.request.method", "resource.k8s.pod.name"):
        out += [_series("selection_total", key, "nil", 10), _series("baseline_total", key, "nil", 160)]
    out += [_series("selection", "span.app.lang", "fr", 10), _series("baseline", "span.app.lang", "fr", 40),
            _series("baseline", "span.app.lang", "en", 120), _series("selection", "span.app.theme", "light", 10),
            _series("baseline", "span.app.theme", "light", 20), _series("selection", "span.http.request.method", "GET", 10),
            _series("baseline", "span.http.request.method", "GET", 160), _series("selection", "resource.k8s.pod.name", "nil", 10)]
    return out


def test_hunt_found_by_compare(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.compare = _compare_naming_the_cause()
    hc = world.out / "hc-hunt.json"
    hc.write_text(json.dumps({"source": "operator", "queries": [{"step": "BubbleUp", "named": ["app.lang=fr"]}], "found": True}))
    assert _range(world, "hunt", "--honeycomb-hunt", str(hc)) == 0
    doc = json.loads((world.out / "hunt.json").read_text())
    g = doc["contenders"]["grafana"]
    assert [r["step"] for r in g["queries"]] == ["H1", "H2", "H3"]
    assert (g["found"], g["found_by"], g["queries_until_found"]) == (True, "compare", 2)
    assert [(r["attribute"], r["value"]) for r in g["queries"][1]["named"]] == [
        ("app.theme", "light"), ("app.lang", "fr"), ("http.request.method", "GET"), ("app.lang", "en")]
    assert g["queries"][1]["named"][0]["difference"] == pytest.approx(1 - 20 / 160)
    assert g["queries"][0]["rows"] == 3 and g["queries"][2]["rows"] == 7
    assert g["ms_until_found"] == pytest.approx(sum(r["ms"] for r in g["queries"][:2]), abs=0.2)
    assert doc["contenders"]["honeycomb"]["source"] == "operator"
    tempo = [urllib.parse.parse_qs(urllib.parse.urlsplit(a[-1]).query) for a, _ in world.calls if "/api/metrics/query?" in a[-1]]
    assert tempo[0]["start"] == [str(int(_ts("2026-12-24T10:00:00Z")))] and "compare(" in tempo[0]["q"][0]


def test_hunt_falls_back_to_the_walk(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    base = {"app.synthetic": True, "app.template": "home", "http.request.method": "GET", "http.route": "/{lang}/"}
    for i in range(200):
        lang, theme = ["fr", "en", "en", "es"][i % 4], "light" if i % 10 < 3 else "dark"
        bad = lang == "fr" and theme == "light"
        world.population.append(({**base, "app.lang": lang, "app.theme": theme,
                                  "http.response.status_code": 500 if bad and i % 3 == 0 else 200}, bad))
    assert _range(world, "hunt") == 0
    g = json.loads((world.out / "hunt.json").read_text())["contenders"]["grafana"]
    steps = [r["step"] for r in g["queries"]]
    assert steps[3:] == ["walk 1 app.lang bad", "walk 1 app.lang all", "walk 2 app.synthetic bad", "walk 2 app.synthetic all",
                         "walk 2 app.template bad", "walk 2 app.template all", "walk 2 app.theme bad", "walk 2 app.theme all"]
    assert (g["found"], g["found_by"], g["queries_until_found"]) == (True, "walk", 11)
    assert g["queries"][4]["named"] == [{"attribute": "app.lang", "value": "fr"}]
    assert 'span.app.lang="fr"' in g["queries"][-1]["query"]
    assert "honeycomb" not in json.loads((world.out / "hunt.json").read_text())["contenders"]


def test_hunt_walk_stops_when_a_pass_fixes_nothing(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.population = [({"app.lang": ["fr", "en"][i % 2]}, i % 4 < 2) for i in range(40)]
    assert _range(world, "hunt") == 0
    g = json.loads((world.out / "hunt.json").read_text())["contenders"]["grafana"]
    assert (g["found"], g["queries_until_found"], g["ms_until_found"]) == (False, None, None)
    assert len(g["queries"]) == 3 + 2 * len(measure.WALK_CANDIDATES)


@pytest.mark.parametrize("args, message", [
    ([], "--range: <H0>/<H1>"),
    (["--range", "2026-12-24T10:30:00Z/2026-12-24T17:00:00Z"], "whole hours"),
    (["--range", "2026-12-24T17:00:00Z/2026-12-24T10:00:00Z"], "H0 < H1"),
    (["--range", "2026-12-24T10:00:00Z/2026-12-24T19:00:00Z"], "H0 < H1 <= now"),
])
def test_range_bounds(world, monkeypatch, capsys, args, message):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    assert measure.main(["--hunt", *args, "--out", str(world.out)]) == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["hunt", "slo", "alerts"])
@pytest.mark.parametrize("rng, go_live_b, message", [
    (HUNT, None, "--go-live-b"),
    ("2026-12-21T17:00:00Z/2026-12-24T17:00:00Z", B_LIVE, "H0 before --go-live-b"),
    ("2026-12-24T11:00:00Z/2026-12-24T17:00:00Z", B_LIVE, "does not contain the fault window"),
    ("2026-12-24T10:00:00Z/2026-12-24T15:00:00Z", B_LIVE, "does not contain the fault window"),
])
def test_range_follows_go_live_b_and_holds_the_fault(world, monkeypatch, capsys, mode, rng, go_live_b, message):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.fault = "fr-light@" + "/".join(FAULT_B)
    flags = ["--go-live-b", go_live_b] if go_live_b else []
    assert measure.main([f"--{mode}", "--range", rng, *flags, "--out", str(world.out)]) == 2
    assert message in capsys.readouterr().err
    assert not any("--raw" in a for a, _ in world.calls)


def test_a_failed_query_is_recorded_and_the_others_run(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.compare = _compare_naming_the_cause()
    world.fail_raw = "/api/search"
    assert _range(world, "hunt") == 1
    g = json.loads((world.out / "hunt.json").read_text())["contenders"]["grafana"]
    assert [r["step"] for r in g["queries"]] == ["H1", "H2", "H3"] and "error" in g["queries"][0]
    assert g["found_by"] == "compare"
    world.fail_raw = 'le="0.1"'
    assert _range(world, "slo") == 1
    doc = json.loads((world.out / "slo.json").read_text())
    assert doc["values"]["grafana_metrics"] == {"availability": 0.995, "latency": None}
    assert [e["step"] for e in doc["errors"]] == ["slo latency metrics"]
    world.fail_raw, world.alert_fault = "duration > 100ms", FAULT_B
    assert _range(world, "alerts") == 1
    rows = {r["id"]: r for r in json.loads((world.out / "alerts.json").read_text())["grafana"]}
    assert [k for k, r in rows.items() if not r["answered"]] == ["A7", "A8"] and "error" in rows["A7"]
    assert rows["A5"]["first_true"] is not None
    assert capsys.readouterr().err.count("error: step") == 4


@pytest.mark.parametrize("mode, flag, content", [
    ("hunt", "--honeycomb-hunt", {"source": "me", "queries": []}),
    ("hunt", "--honeycomb-hunt", {"source": "mcp"}),
    ("alerts", "--honeycomb-alerts", {"source": "mcp", "rows": {}}),
    ("slo", "--honeycomb-sli", {"source": "mcp", "availability": 1.2, "latency": 0.9}),
    ("slo", "--honeycomb-sli", {"availability": 0.9, "latency": 0.9}),
])
def test_honeycomb_files_are_checked(world, monkeypatch, capsys, mode, flag, content):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.fault = "fr-light@" + "/".join(FAULT_B)
    path = world.out / "hc.json"
    path.write_text(json.dumps(content))
    assert _range(world, mode, flag, str(path)) == 2
    assert flag in capsys.readouterr().err


def test_b_modes_refuse_an_out_git_could_commit(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    for mode in ("hunt", "slo", "alerts"):
        assert measure.main([f"--{mode}", "--range", HUNT, "--out", str(REPO / "docs")]) == 2
    assert measure.main(["--events", "--out", str(REPO / "docs")]) == 2
    assert capsys.readouterr().err.count("not git-ignored") == 4 and world.calls == []


def test_slo_agreement(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    hc = world.out / "hc-sli.json"
    hc.write_text(json.dumps({"source": "mcp", "availability": 0.9951, "latency": 0.988}))
    assert _range(world, "slo", "--honeycomb-sli", str(hc)) == 0
    doc = json.loads((world.out / "slo.json").read_text())
    assert doc["values"]["grafana_metrics"] == {"availability": 0.995, "latency": 0.99}
    assert doc["values"]["grafana_spans"] == {"availability": pytest.approx(0.995), "latency": pytest.approx(0.99)}
    agree = {(r["a"], r["b"], r["sli"]): r["agree"] for r in doc["agreement"]}
    assert agree[("grafana_metrics", "grafana_spans", "availability")] is True
    assert agree[("honeycomb", "grafana_metrics", "availability")] is True
    assert agree[("honeycomb", "grafana_spans", "latency")] is False
    diff = {(r["a"], r["b"], r["sli"]): r["difference_points"] for r in doc["agreement"]}
    assert diff[("honeycomb", "grafana_metrics", "latency")] == pytest.approx(0.2)
    prom = [urllib.parse.parse_qs(urllib.parse.urlsplit(a[-1]).query) for a, _ in world.calls if "prometheus-o11y-compare" in a[-1]]
    assert all("[25200s]" in q["query"][0] and "rate(" not in q["query"][0] for q in prom) and len(prom) == 2
    assert prom[0]["time"] == [str(int(_ts("2026-12-24T17:00:00Z")))]


def test_slo_without_spans_or_honeycomb(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.span_counts = {"all": 0, "5xx": 0, "slow": 0}
    assert _range(world, "slo") == 0
    doc = json.loads((world.out / "slo.json").read_text())
    assert doc["values"]["grafana_spans"] == {"availability": None, "latency": None} and "honeycomb" not in doc["values"]
    assert all(r["agree"] is None for r in doc["agreement"])


def test_alerts_first_last_and_minutes_outside_the_fault(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.fault = "fr-light@" + "/".join(FAULT_B)
    world.alert_fault = FAULT_B
    world.prom_true = (_ts("2026-12-24T10:10:00Z"), _ts("2026-12-24T16:20:00Z"))
    hc = world.out / "hc-alerts.json"
    hc.write_text(json.dumps({"source": "operator", "rows": [{"id": "A5", "window": "1h", "below": True}]}))
    assert _range(world, "alerts", "--honeycomb-alerts", str(hc)) == 0
    doc = json.loads((world.out / "alerts.json").read_text())
    rows = {r["id"]: r for r in doc["grafana"]}
    assert list(rows) == [f"A{i}" for i in range(1, 9)] and all(r["answered"] for r in rows.values())
    got = {k: (r["first_true"], r["last_true"], r["minutes_true_inside"], r["minutes_true_outside"]) for k, r in rows.items()}
    # Condition entries: a sample is a true minute; [10:10, 16:20], 16:00 on is outside the fault.
    assert got["A1"] == ("2026-12-24T10:10:00Z", "2026-12-24T16:20:00Z", 350, 21)
    # 1 in 10 spans 5xx in the fault: over 7.2% in 1 h after 44 minutes, in 5 m after 4.
    assert got["A5"] == ("2026-12-24T10:44:00Z", "2026-12-24T16:01:00Z", 316, 2)
    assert got["A6"] == ("2026-12-24T11:49:00Z", "2026-12-24T16:20:00Z", 251, 21)
    assert got["A7"] == ("2026-12-24T10:22:00Z", "2026-12-24T16:03:00Z", 338, 4)
    assert doc["fault_window"] == "/".join(FAULT_B) and doc["honeycomb"]["source"] == "operator"
    ranges = [urllib.parse.parse_qs(urllib.parse.urlsplit(a[-1]).query) for a, _ in world.calls if "query_range" in a[-1]]
    tempo = [r for r in ranges if r.get("step") == ["60s"]]
    assert {r["start"][0] for r in tempo} == {str(int(_ts("2026-12-24T09:00:00Z"))), str(int(_ts("2026-12-24T04:00:00Z")))}
    world.prom_true = None
    assert _range(world, "alerts") == 0
    doc = json.loads((world.out / "alerts.json").read_text())
    assert doc["grafana"][0]["first_true"] is None and doc["honeycomb"] is None


def test_alerts_need_the_live_fault_window(world, monkeypatch, capsys):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    assert _range(world, "alerts", fault=False) == 2
    assert "no DASHBOARD_FAULT" in capsys.readouterr().err


def test_events_scale_and_split(world):
    assert measure.main(["--events", "--out", str(world.out)]) == 0
    doc = json.loads((world.out / "events.json").read_text())
    logs, spans, metrics = doc["logs"], doc["spans"], doc["metrics"]
    assert doc["until"] == "2026-12-11T00:00:00Z" and logs["window_7d"] == "2026-12-04T00:00:00Z/2026-12-11T00:00:00Z"
    assert logs["sent_7d"] == {"signoz_pods": 7_000_000, "signoz_talos": 1_400_000}
    assert logs["month_7d"] == pytest.approx(36_000_000) and logs["month_last_day"] == pytest.approx(39_000_000)
    assert logs["tetragon_month_7d"] == pytest.approx(3_000_000) and logs["tetragon_month_last_day"] == pytest.approx(4_200_000)
    assert spans["month"] == RATE * 86400 * 30 and "only traced service" in spans["note"]
    assert metrics["upper_month"] == 898_000_000 * 30 and metrics["lower_month"] == (898_000_000 - 100_000 * 2880) * 30
    with_t = doc["totals"]["7d"]["with_tetragon"]
    assert with_t["month"] == pytest.approx(36_000_000 + RATE * 86400 * 30) and with_t["over"] is True
    assert doc["totals"]["last_day"]["without_tetragon"]["month"] == pytest.approx(39_000_000 - 4_200_000 + RATE * 86400 * 30)
    times = {urllib.parse.parse_qs(urllib.parse.urlsplit(a[-1]).query)["time"][0] for a, _ in world.calls}
    assert times == {str(int(_ts("2026-12-11T00:00:00Z")))}
    assert doc["missing"] == [] and with_t["partial"] is False


def test_events_marks_a_missing_counter_and_the_totals_partial(world, capsys):
    world.sinks = ("signoz_pods",)
    assert measure.main(["--events", "--out", str(world.out)]) == 0
    doc = json.loads((world.out / "events.json").read_text())
    assert doc["missing"] == [{"line": "logs signoz_talos", "range": "2026-12-04T00:00:00Z/2026-12-11T00:00:00Z"},
                              {"line": "logs signoz_talos", "range": "2026-12-10T00:00:00Z/2026-12-11T00:00:00Z"}]
    assert doc["logs"]["sent_7d"] == {"signoz_pods": 7_000_000, "signoz_talos": 0}
    assert all(t["partial"] for basis in doc["totals"].values() for t in basis.values())
    assert capsys.readouterr().err.count("totals are partial") == 2


def test_events_until(world, capsys):
    assert measure.main(["--events", "--until", "2026-12-08T00:00:00Z", "--out", str(world.out)]) == 0
    doc = json.loads((world.out / "events.json").read_text())
    assert doc["until"] == "2026-12-08T00:00:00Z" and doc["spans"]["day"] == "2026-12-10T00:00:00Z/2026-12-11T00:00:00Z"
    logs_times = {urllib.parse.parse_qs(urllib.parse.urlsplit(a[-1]).query)["time"][0]
                  for a, _ in world.calls if "vector_" in a[-1]}
    assert logs_times == {str(int(_ts("2026-12-08T00:00:00Z")))}
    assert measure.main(["--events", "--until", "2026-12-12T00:00:00Z", "--out", str(world.out)]) == 2
    assert "--until: after now" in capsys.readouterr().err


def test_works_in_b(world, monkeypatch):
    monkeypatch.setenv("O11Y_MEASURE_NOW", B_NOW)
    world.fault = "fr-light@" + "/".join(FAULT_B)
    assert _b(world, "--check", go_live_b=B_LIVE) == 0
    window = "2026-12-21T18:00:00Z/2026-12-24T17:00:00Z"
    assert _b(world, "--works", "--window", window, "--min-hours", "71", go_live_b=B_LIVE) == 0
    items = json.loads((world.out / "works.json").read_text())["items"]
    assert set(items) == {"1_every_signal_arrives", "slo_dashboards", "hunt_found", "alert_queries_answered",
                          "7_operator_check", "note"}
    assert items["1_every_signal_arrives"]["ok"] and items["hunt_found"]["ok"] is None
    assert "bench.json, hunt.json, alerts.json" in items["note"]
    (world.out / "bench.json").write_text(json.dumps({"summaries": [
        {"summary": "S1", "contender": "grafana", "rows": 2, "errors": 0, "failed": False},
        {"summary": "H3", "contender": "grafana", "rows": 6, "errors": 0, "failed": False}]}))
    (world.out / "hunt.json").write_text(json.dumps({"contenders": {"grafana": {"found": True},
                                                                    "honeycomb": {"source": "mcp", "found": False}}}))
    (world.out / "alerts.json").write_text(json.dumps({"grafana": [{"id": "A1", "answered": True}], "honeycomb": None}))
    assert _b(world, "--works", "--window", window, "--min-hours", "71", go_live_b=B_LIVE) == 0
    items = json.loads((world.out / "works.json").read_text())["items"]
    assert [q["id"] for q in items["slo_dashboards"]["panel_queries"]] == ["S1"]
    assert items["hunt_found"] == {"ok": True, "grafana": True, "honeycomb": False}
    assert items["alert_queries_answered"]["ok"] is True and "8, one per window" in items["alert_queries_answered"]["triggers"]
    assert "note" not in items
    _no_signoz(world)
