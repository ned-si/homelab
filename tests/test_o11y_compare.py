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
    (tmp_path / render.QUERIES).write_text((REPO / render.QUERIES).read_text())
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
    assert kust["generatorOptions"] == {"disableNameSuffixHash": True, "labels": {"grafana_dashboard": "1"}}
    assert kust["configMapGenerator"] == [{"name": "grafana-dashboard-o11y-compare-a", "files": ["o11y-compare-a.json"]}]
    app = yaml.safe_load((REPO / "clusters/homelab/platform/o11y-compare.yaml").read_text())
    assert "deploy/platform/o11y-compare/grafana" in [s.get("path") for s in app["spec"]["sources"]]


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
    assert kust["configMapGenerator"] == [{"name": "o11y-bench", "files": ["bench.py", "queries.json"]}]
    loki = load("values-loki.yaml")["singleBinary"]["affinity"]
    assert pod["affinity"] == loki
    assert "o11y-compare/o11y-bench" in (REPO / "ci" / "non-backup-cronjobs.txt").read_text().split()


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

    def __call__(self, argv, stdin):
        self.calls.append((argv, stdin))
        args = [a for a in argv if not a.startswith("--request-timeout")]
        if args[:2] == ["get", "--raw"]:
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
            return self.vector(RATE * secs)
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
        for exporter in ("otlp_http/signoz", "otlp_http/loki", "otlp_http/tempo", "otlp_http/prom"):
            values = []
            for t in range(start, end + 1, 3600):
                hour = measure.iso(datetime.fromtimestamp(t - 3600, timezone.utc))
                if "send_failed" in q:
                    values.append([t, "5" if hour in self.bad_hours.get(exporter, []) else "0"])
                else:
                    values.append([t, str(RATE * 3600)])
            result.append({"metric": {"exporter": exporter}, "values": values})
        return 0, json.dumps({"status": "success", "data": {"resultType": "matrix", "result": result}})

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


def test_disk_in_b_marks_the_grafana_stores_invalid_after_29_days(world, monkeypatch):
    world.fault = "fr-light@2027-01-06T09:00:00Z/2027-01-06T15:00:00Z"
    monkeypatch.setenv("O11Y_MEASURE_NOW", "2027-01-08T12:00:00Z")
    assert _b(world, "--check", go_live_b="2027-01-05T09:30:00Z") == 0
    assert _b(world, "--disk", "--window", "2027-01-05T10:00:00Z/2027-01-08T10:00:00Z",
              "--baseline", _baseline(world), go_live_b="2027-01-05T09:30:00Z") == 0
    lines = json.loads((world.out / "disk.json").read_text())["lines"]
    assert "29 days" in lines["loki"]["invalid"] and "29 days" in lines["tempo"]["invalid"]
    assert "signoz_logs" not in lines and "signoz_metrics" not in lines and "signoz_span_metrics" in lines
    assert lines["honeycomb"]["bytes"] is None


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
