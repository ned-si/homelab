"""platform/o11y-compare: the comparison's stores and collector (spec observability-stack-choice, Testability)."""
from __future__ import annotations

import contextlib
import http.server
import importlib.util
import json
import random
import socket
import subprocess
import threading
import urllib.error
import urllib.parse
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
