"""platform/o11y-compare: the comparison's stores and collector (spec observability-stack-choice, Testability)."""
from __future__ import annotations

import http.server
import importlib.util
import json
import random
import threading
import urllib.error
import urllib.request
from collections import Counter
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
              "podMonitorSelector", "probeSelector", "scrapeConfigSelector", "remoteWrite",
              "additionalScrapeConfigs", "additionalAlertManagerConfigs"):
        assert k not in spec, k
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
                assert set(prov) == {"apiVersion", "datasources"}
                for ds in prov["datasources"]:
                    if ds["type"] in ("loki", "prometheus"):
                        assert ds["jsonData"]["manageAlerts"] is False, ds["name"]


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
def test_fanout_sends_each_signal_to_signoz_and_its_store(signal):
    config = load("values-otel-fanout.yaml")["config"]
    pipe = config["service"]["pipelines"][signal]
    assert pipe["receivers"] == ["otlp"]
    assert sorted(pipe["exporters"]) == sorted(["otlp_http/signoz", STORE[signal]])
    # One batch, last, so both exporters get the same batches.
    assert pipe["processors"].count("batch") == 1 and pipe["processors"][-1] == "batch"


def test_fanout_exporters_are_the_four_stores_with_own_queues():
    config = load("values-otel-fanout.yaml")["config"]
    exporters = {k: v for k, v in config["exporters"].items() if v is not None}
    assert set(exporters) == {"otlp_http/signoz", *STORE.values()}
    for name, e in exporters.items():
        assert e["sending_queue"]["enabled"] is True and e["sending_queue"]["queue_size"] == 1000, name
        assert e["retry_on_failure"]["max_elapsed_time"] == "10m", name
        assert "storage" not in e["sending_queue"], name
    assert set(config["service"]["pipelines"]) == set(STORE)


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
