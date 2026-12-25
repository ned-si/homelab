"""Unit tests for platform/node-autorecover/autorecover.py: the guards, the
budget, the state and the run's sequence. No cluster, no BMC: HTTP goes to a
local server, the BMC is a fake."""
from __future__ import annotations

import calendar
import importlib.util
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("autorecover", REPO / "platform" / "node-autorecover" / "autorecover.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)

NOW = 1_800_000_000.0
SLOTS = {"homelab-cp-1": 1, "homelab-cp-2": 2, "homelab-cp-3": 3, "homelab-w-1": 4}
IPS = {"homelab-cp-1": "192.168.1.247", "homelab-cp-2": "192.168.1.238",
       "homelab-cp-3": "192.168.1.239", "homelab-w-1": "192.168.1.240"}


def view(name, ready=True, since=NOW - 86400, cordoned=False):
    return {"name": name, "ip": IPS[name], "ready": ready, "since": since, "cordoned": cordoned,
            "control_plane": name.startswith("homelab-cp")}


def world(**down):
    """Views, reach and power with the named nodes NotReady and unreachable
    for that many seconds."""
    views = [view(n, ready=n not in down, since=NOW - down.get(n, 86400)) for n in SLOTS]
    reach = {n: n not in down for n in SLOTS}
    power = {n: True for n in SLOTS}
    return views, reach, power


def checks(**over):
    c = {"router": True, "bmc": True, "busy": [], "silenced": set(),
         "etcd": {"homelab-cp-1": True, "homelab-cp-2": True, "homelab-cp-3": True}}
    c.update(over)
    return c


def run(views, reach, power, c=None, cycles=()):
    return ar.decide(views, reach, power, c or checks(), list(cycles), NOW)


# ------------------------------------------------------------------ parsing

def test_parse_slots():
    assert ar.parse_slots("a=1, b=4") == {"a": 1, "b": 4}
    for bad in ("a=5", "a", "=1", "a=x"):
        with pytest.raises(ar.Error):
            ar.parse_slots(bad)


def test_node_view():
    node = {"metadata": {"name": "homelab-cp-1", "labels": {ar.CONTROL_PLANE: ""}},
            "spec": {"unschedulable": True},
            "status": {"conditions": [{"type": "Ready", "status": "Unknown",
                                       "lastTransitionTime": "2026-12-11T17:35:00Z"}],
                       "addresses": [{"type": "Hostname", "address": "homelab-cp-1"},
                                     {"type": "InternalIP", "address": "192.168.1.247"}]}}
    v = ar.node_view(node)
    since = calendar.timegm((2026, 12, 11, 17, 35, 0, 0, 0, 0))
    assert v == {"name": "homelab-cp-1", "ip": "192.168.1.247", "ready": False, "since": since,
                 "cordoned": True, "control_plane": True}
    with pytest.raises(ar.Error):
        ar.node_view({"metadata": {"name": "x"}, "status": {}})


def test_tuppr_busy():
    items = [{"kind": "TalosUpgrade", "metadata": {"name": "cluster"}, "status": {"phase": "Completed"}},
             {"kind": "KubernetesUpgrade", "metadata": {"name": "kubernetes"}, "status": {"phase": "Pending"}}]
    assert ar.tuppr_busy(items) == []
    items.append({"kind": "TalosUpgrade", "metadata": {"name": "next"}, "status": {"phase": "Rebooting"}})
    items.append({"kind": "TalosUpgrade", "metadata": {"name": "new"}})
    assert ar.tuppr_busy(items) == ["TalosUpgrade/next: Rebooting", "TalosUpgrade/new: None"]
    # Waiting on its health checks or a window, tuppr reboots nothing; Failed stays busy.
    waiting = [{"kind": "TalosUpgrade", "metadata": {"name": n}, "status": {"phase": n}}
               for n in ("HealthChecking", "MaintenanceWindow", "Failed")]
    assert ar.tuppr_busy(waiting) == ["TalosUpgrade/Failed: Failed"]


def silence(matchers, state="active"):
    return {"status": {"state": state}, "matchers": matchers}


def test_silenced_by_the_maintenance_targets():
    node = silence([{"name": "node", "value": "homelab-w-1", "isRegex": False, "isEqual": True},
                    {"name": "alertname", "value": "CanaryTokenTouched", "isRegex": False, "isEqual": False}])
    cluster = silence([{"name": "alertname", "value": "Watchdog|CanaryTokenTouched", "isRegex": True,
                        "isEqual": False}])
    namespace = silence([{"name": "namespace", "value": "keycloak", "isRegex": False, "isEqual": True}])
    assert ar.silenced([node], "homelab-w-1")
    assert not ar.silenced([node], "homelab-cp-1")
    assert ar.silenced([cluster], "homelab-cp-1")
    assert not ar.silenced([namespace], "homelab-w-1")
    assert not ar.silenced([silence(node["matchers"], "expired")], "homelab-w-1")
    assert ar.silenced([silence([{"name": "node", "value": "homelab-.*", "isRegex": True}])], "homelab-w-1")


def test_parse_power():
    body = {"response": [{"result": [{"node1": "1", "node2": "1", "node3": "0", "node4": 1}]}]}
    assert ar.parse_power(body) == {1: True, 2: True, 3: False, 4: True}
    for bad in ({}, {"response": []}, {"response": [{"result": "ok"}]}):
        with pytest.raises(ar.Error):
            ar.parse_power(bad)


# ------------------------------------------------------------------ decide

def test_all_healthy_does_nothing():
    r = run(*world())
    assert r["action"] is None and r["why"] == "all nodes healthy"
    assert all(n == {"state": "ok", "handling": 0, "gave_up": ""} for n in r["nodes"].values())


def test_worker_down_ten_minutes_is_cycled():
    r = run(*world(**{"homelab-w-1": 610}))
    assert r["action"] == ("cycle", "homelab-w-1")
    assert r["nodes"]["homelab-w-1"]["handling"] == 1


def test_down_under_ten_minutes_waits_but_handles():
    r = run(*world(**{"homelab-w-1": 300}))
    assert r["action"] is None
    assert r["nodes"]["homelab-w-1"]["handling"] == 1
    assert "acting at 600 s" in r["why"]


def test_notready_but_answering_is_left_alone():
    views, reach, power = world(**{"homelab-w-1": 900})
    reach["homelab-w-1"] = True
    r = run(views, reach, power)
    assert r["action"] is None and r["nodes"]["homelab-w-1"]["handling"] == 0
    assert "not a NIC freeze" in r["nodes"]["homelab-w-1"]["state"]


def test_ready_but_unreachable_is_reported():
    views, reach, power = world()
    reach["homelab-w-1"] = False
    r = run(views, reach, power)
    assert r["action"] is None
    assert r["nodes"]["homelab-w-1"]["state"] == "Ready but unreachable from here"


@pytest.mark.parametrize("over, words", [
    ({"router": False}, "router"),
    ({"bmc": False}, "BMC does not answer"),
    ({"busy": ["TalosUpgrade/cluster: Rebooting"]}, "tuppr"),
    ({"silenced": {"homelab-w-1"}}, "silenced"),
])
def test_guards_block(over, words):
    r = run(*world(**{"homelab-w-1": 900}), checks(**over))
    assert r["action"] is None and words in r["why"]
    assert r["nodes"]["homelab-w-1"]["handling"] == 0


def test_several_nodes_down_is_not_a_nic():
    r = run(*world(**{"homelab-w-1": 900, "homelab-cp-2": 900}))
    assert r["action"] is None and "2 nodes unreachable" in r["why"]


def test_cordoned_or_powered_off_is_maintenance():
    views, reach, power = world(**{"homelab-w-1": 900})
    views[3]["cordoned"] = True
    assert "cordoned" in run(views, reach, power)["why"]
    views, reach, power = world(**{"homelab-w-1": 900})
    power["homelab-w-1"] = False
    assert "not powered on" in run(views, reach, power)["why"]


def test_control_plane_needs_quorum_without_it():
    down = world(**{"homelab-cp-2": 900})
    assert run(*down)["action"] == ("cycle", "homelab-cp-2")
    etcd = {"homelab-cp-1": True, "homelab-cp-2": False, "homelab-cp-3": False}
    r = run(*down, checks(etcd=etcd))
    assert r["action"] is None and "quorum" in r["why"]


def test_budget_spent_gives_up():
    cycles = [{"node": "homelab-w-1", "at": NOW - 80000, "phase": "on", "recovered_at": NOW - 79800},
              {"node": "homelab-w-1", "at": NOW - 40000, "phase": "on", "recovered_at": NOW - 39800}]
    r = run(*world(**{"homelab-w-1": 900}), cycles=cycles)
    assert r["action"] is None
    assert r["nodes"]["homelab-w-1"]["gave_up"] == "budget"
    old = [dict(c, at=NOW - 90000) for c in cycles]
    assert run(*world(**{"homelab-w-1": 900}), cycles=old)["action"] == ("cycle", "homelab-w-1")


def test_open_cycle_waits_then_gives_up():
    cycle = {"node": "homelab-w-1", "at": NOW - 180, "phase": "on"}
    r = run(*world(**{"homelab-w-1": 900}), cycles=[cycle])
    assert r["action"] is None
    assert r["nodes"]["homelab-w-1"]["handling"] == 1 and "waiting" in r["nodes"]["homelab-w-1"]["state"]
    late = dict(cycle, at=NOW - 700)
    r = run(*world(**{"homelab-w-1": 900}), cycles=[late])
    assert r["nodes"]["homelab-w-1"]["gave_up"] == "not-recovered"
    assert r["nodes"]["homelab-w-1"]["handling"] == 0


def test_open_cycle_blocks_another_node_until_back():
    views, reach, power = world(**{"homelab-cp-1": 900})
    cycle = {"node": "homelab-w-1", "at": NOW - 100, "phase": "on"}
    r = run(views, reach, power, cycles=[cycle])
    assert r["action"] == ("cycle", "homelab-cp-1")
    assert r["nodes"]["homelab-w-1"]["state"] == "back after power-cycle"
    # w-1 not back yet, but answering: still the one being handled.
    views[3]["ready"] = False
    r = run(views, reach, power, cycles=[cycle])
    assert r["action"] is None and "waiting for homelab-w-1" in r["why"]


def test_unconfirmed_power_on_comes_first():
    cycle = {"node": "homelab-w-1", "at": NOW - 60, "phase": "off"}
    r = run(*world(**{"homelab-w-1": 900}), cycles=[cycle])
    assert r["action"] == ("power-on", "homelab-w-1") and r["nodes"]["homelab-w-1"]["handling"] == 1
    r = run(*world(**{"homelab-w-1": 900}), checks(bmc=False), cycles=[dict(cycle, at=NOW - 900)])
    assert r["action"] is None and r["nodes"]["homelab-w-1"]["gave_up"] == "power-on-failed"


def test_metrics_and_event_text():
    r = run(*world(**{"homelab-w-1": 900}), cycles=[
        {"node": "homelab-w-1", "at": NOW - 80000, "phase": "on", "recovered_at": NOW - 79000},
        {"node": "homelab-w-1", "at": NOW - 40000, "phase": "on", "recovered_at": NOW - 39000}])
    views, reach, _ = world(**{"homelab-w-1": 900})
    reach["homelab-cp-3"] = False
    c = checks(etcd={"homelab-cp-1": True, "homelab-cp-2": False, "homelab-cp-3": True})
    text = ar.metrics_text(NOW, c, r, [{"node": "homelab-w-1", "at": NOW - 40000}], SLOTS, views, reach)
    assert 'node_autorecover_ready{node="homelab-w-1"} 0' in text
    assert 'node_autorecover_ready{node="homelab-cp-3"} 1' in text
    assert 'node_autorecover_reachable{node="homelab-cp-3"} 0' in text
    assert 'node_autorecover_reachable{node="homelab-cp-1"} 1' in text
    assert 'node_autorecover_etcd_ok{node="homelab-cp-2"} 0' in text
    assert 'node_autorecover_etcd_ok{node="homelab-w-1"}' not in text
    assert f"node_autorecover_last_run_timestamp_seconds {NOW:.0f}" in text
    assert 'node_autorecover_gave_up{node="homelab-w-1",reason="budget"} 1' in text
    assert 'node_autorecover_gave_up{node="homelab-cp-1"} 0' in text
    assert 'node_autorecover_cycles{node="homelab-w-1"} 1' in text
    assert 'node_autorecover_power_cycle_timestamp_seconds{node="homelab-cp-1"} 0' in text
    ev = ar.event_text("homelab-w-1", "ok", NOW)
    assert 'source="node-autorecover",kind="power-cycle",app="homelab-w-1"' in ev and ev.endswith(f"{NOW:.0f}\n")


# ------------------------------------------------------------------ I/O

class Api(BaseHTTPRequestHandler):
    routes: dict = {}
    seen: list = []

    def handle_one(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        Api.seen.append((self.command, self.path, body))
        status, answer = Api.routes.get((self.command, self.path.split("?")[0]), (404, "{}"))
        self.send_response(status)
        self.end_headers()
        self.wfile.write(answer.encode())

    do_GET = do_PUT = do_POST = handle_one

    def log_message(self, *args):
        pass


@pytest.fixture()
def api(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Api)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    Api.routes, Api.seen = {}, []
    monkeypatch.setattr(ar, "KUBE", url)
    monkeypatch.setattr(ar, "PUSHGATEWAY", url)
    monkeypatch.setattr(ar, "SA_DIR", "/nonexistent")
    yield url
    server.shutdown()


STATE_PATH = "/api/v1/namespaces/system-upgrade/configmaps/node-autorecover-state"


def test_state_read_write(api):
    with pytest.raises(ar.Error, match="HTTP 404"):
        ar.read_state(False)
    assert ar.read_state(True) == ({}, [])
    cycles = [{"node": "homelab-w-1", "at": NOW - 100}, "junk", {"node": "x"}]
    Api.routes[("GET", STATE_PATH)] = (200, json.dumps({"metadata": {"resourceVersion": "7"},
                                                        "data": {"cycles": json.dumps(cycles)}}))
    cm, got = ar.read_state(False)
    assert got == [cycles[0]]
    Api.routes[("PUT", STATE_PATH)] = (200, "{}")
    old = {"node": "homelab-w-1", "at": NOW - 8 * 86400, "recovered_at": NOW - 8 * 86400}
    ar.write_state(cm, [old, cycles[0]], NOW)
    method, _, body = Api.seen[-1]
    sent = json.loads(body)
    assert method == "PUT" and sent["metadata"]["resourceVersion"] == "7"
    assert json.loads(sent["data"]["cycles"]) == [cycles[0]]
    Api.routes[("GET", STATE_PATH)] = (200, json.dumps({"data": {"cycles": "{"}}))
    with pytest.raises(ar.Error, match="not JSON"):
        ar.read_state(False)


def test_kube_retries_a_get_once(monkeypatch):
    calls = []
    def fake(url, method="GET", body=None, **kw):
        calls.append(method)
        if len(calls) == 1 or "always" in url:
            raise ar.Error(f"{method} {url}: HTTP 429")
        if "missing" in url:
            raise ar.Error(f"{method} {url}: HTTP 404")
        return {"ok": True}
    monkeypatch.setattr(ar, "http_json", fake)
    monkeypatch.setattr(ar, "RETRY_GAP", 0)
    assert ar.kube("/x") == {"ok": True} and calls == ["GET", "GET"]
    calls[:] = ["first"]
    with pytest.raises(ar.Error, match="HTTP 429"):
        ar.kube("/always")
    assert len(calls) == 3
    calls[:] = ["first"]
    with pytest.raises(ar.Error, match="HTTP 404"):
        ar.kube("/missing")
    assert len(calls) == 2
    calls.clear()
    with pytest.raises(ar.Error, match="HTTP 429"):
        ar.kube("/x", "PUT", {})
    assert calls == ["PUT"]
    calls[:] = ["first"]
    def slow(url, method="GET", body=None, **kw):
        calls.append(method)
        if len(calls) == 2:
            raise ar.Error(f"{method} {url}: The read operation timed out")
        return {"ok": True}
    monkeypatch.setattr(ar, "http_json", slow)
    assert ar.kube("/y") == {"ok": True} and len(calls) == 3
    calls.clear()
    def dns(url, method="GET", body=None, **kw):
        calls.append(method)
        if len(calls) == 1:
            raise ar.Error(f"{method} {url}: <urlopen error [Errno -3] Try again>")
        return {"ok": True}
    monkeypatch.setattr(ar, "http_json", dns)
    assert ar.kube("/z") == {"ok": True} and calls == ["GET", "GET"]
def test_push_and_etcd(api, monkeypatch):
    Api.routes[("POST", "/metrics/job/node-autorecover")] = (200, "")
    assert ar.push("POST", "node-autorecover", "x 1\n")
    assert not ar.push("POST", "other", "x 1\n")
    Api.routes[("GET", "/readyz/etcd")] = (200, "ok")
    monkeypatch.setenv("APISERVER_URLS", f"homelab-cp-1={api},homelab-cp-2={api}/broken")
    got = ar.etcd_reads([view("homelab-cp-1"), view("homelab-cp-2"), view("homelab-w-1")])
    assert got == {"homelab-cp-1": True, "homelab-cp-2": False}


def test_push_retries_a_timeout_once(monkeypatch, capsys):
    class Ok:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    answers = []

    def urlopen(req, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    timeout = ar.urllib.error.URLError("timed out")
    monkeypatch.setattr(ar, "PUSHGATEWAY", "http://pushgateway")
    monkeypatch.setattr(ar, "RETRY_GAP", 0)
    monkeypatch.setattr(ar.urllib.request, "urlopen", urlopen)
    answers[:] = [timeout, Ok()]
    assert ar.push("POST", "node-autorecover", "x 1\n") and answers == []
    answers[:] = [timeout, timeout, Ok()]
    assert not ar.push("PUT", "node-autorecover-event/node/homelab-w-1", "x 1\n") and len(answers) == 1
    answers[:] = [ar.urllib.error.URLError("[Errno 111] Connection refused"), Ok()]
    assert not ar.push("POST", "node-autorecover", "x 1\n") and len(answers) == 1
    out = capsys.readouterr().out
    assert "WARNING push node-autorecover-event/node/homelab-w-1: <urlopen error timed out>" in out
    assert "WARNING push node-autorecover: <urlopen error [Errno 111] Connection refused>" in out


def test_etcd_reads_retry_a_timeout_once(monkeypatch):
    calls = []

    def fake(url, raw=False, **kw):
        calls.append(url.split("//")[1].split(":")[0])
        if "238" in url or ("247" in url and len(calls) == 1):
            raise ar.Error(f"GET {url}: <urlopen error timed out>")
        if "239" in url:
            raise ar.Error(f"GET {url}: <urlopen error [Errno 111] Connection refused>")
        return "ok\n"

    monkeypatch.setattr(ar, "http_json", fake)
    monkeypatch.setattr(ar, "RETRY_GAP", 0)
    monkeypatch.delenv("APISERVER_URLS", raising=False)
    got = ar.etcd_reads([view(n) for n in SLOTS])
    assert got == {"homelab-cp-1": True, "homelab-cp-2": False, "homelab-cp-3": False}
    assert calls == ["192.168.1.247"] * 2 + ["192.168.1.238"] * 2 + ["192.168.1.239"]


def test_probe(monkeypatch):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port, dead = listener.getsockname()[1], closed.getsockname()[1]
    closed.close()
    monkeypatch.setattr(ar, "PROBE_PORTS", (dead, port))
    monkeypatch.setattr(ar, "PROBE_GAP", 0)
    up = dict(view("homelab-w-1"), ip="127.0.0.1")
    assert ar.probe([up]) == {"homelab-w-1": True}
    monkeypatch.setattr(ar, "PROBE_PORTS", (dead,))
    assert ar.probe([up]) == {"homelab-w-1": False}
    listener.close()


class FakeBMC:
    def __init__(self, on=True, off_fails=False, status_fails=False):
        self.calls, self.on, self.off_fails, self.status_fails = [], on, off_fails, status_fails

    def set_power(self, slot, on):
        self.calls.append((slot, on))
        if not on and self.off_fails:
            raise ar.Error("BMC /api/bmc: timed out")

    def power(self):
        if self.status_fails:
            raise ar.Error("BMC /api/bmc: timed out")
        return {4: self.on}


def fake_run(monkeypatch, views, reach, power, c=None, cycles=(), bmc=None):
    """main() with gather, the state and the pushes replaced; returns what it did."""
    did = {"writes": [], "pushes": [], "bmc": bmc or FakeBMC()}
    monkeypatch.setattr(ar, "BMC_FINGERPRINT", "a" * 64)
    monkeypatch.setattr(ar, "read_state", lambda dry: ({"metadata": {}}, [dict(x) for x in cycles]))
    monkeypatch.setattr(ar, "gather", lambda slots: (views, reach, power, c or checks(), did["bmc"]))
    monkeypatch.setattr(ar, "write_state", lambda cm, cy, now: did["writes"].append(json.loads(json.dumps(cy))) or cm)
    monkeypatch.setattr(ar, "push", lambda m, g, t: did["pushes"].append((m, g, t)) or True)
    monkeypatch.setattr(ar.time, "sleep", lambda s: None)
    monkeypatch.setattr(ar.time, "time", lambda: NOW)
    return did


def test_main_power_cycles(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}))
    assert ar.main() == 0
    assert did["bmc"].calls == [(4, False), (4, True)]
    assert did["writes"][0][-1]["phase"] == "off" and did["writes"][-1][-1]["phase"] == "on"
    groups = [g for _, g, _ in did["pushes"]]
    assert groups == ["node-autorecover-event/node/homelab-w-1", "node-autorecover"]
    assert 'result="pending"' in did["pushes"][0][2]
    assert "powered on" in capsys.readouterr().out


def test_main_power_on_unconfirmed(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}), bmc=FakeBMC(on=False))
    assert ar.main() == 1
    assert did["bmc"].calls == [(4, False)] + [(4, True)] * 3
    assert did["writes"][-1][-1]["phase"] == "off"


def test_main_power_off_refused_is_not_a_cycle(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}), bmc=FakeBMC(off_fails=True))
    assert ar.main() == 1
    assert did["bmc"].calls == [(4, False)]
    assert did["writes"][0][-1]["phase"] == "off" and did["writes"][-1] == []
    assert [g for _, g, _ in did["pushes"]] == ["node-autorecover"]
    assert 'node_autorecover_handling{node="homelab-w-1"} 0' in did["pushes"][0][2]


def test_main_state_write_fails_releases_hold(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}))

    def fail(cm, cy, now):
        raise ar.Error("PUT configmaps/node-autorecover-state: HTTP 403")

    monkeypatch.setattr(ar, "write_state", fail)
    assert ar.main() == 1
    assert did["bmc"].calls == []
    assert 'node_autorecover_handling{node="homelab-w-1"} 0' in did["pushes"][-1][2]


def test_main_power_on_unconfirmed_keeps_hold(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}), bmc=FakeBMC(on=False))
    assert ar.main() == 1
    assert 'node_autorecover_handling{node="homelab-w-1"} 1' in did["pushes"][-1][2]


def test_main_power_off_unconfirmed_powers_on(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    bmc = FakeBMC(off_fails=True, status_fails=True)
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}), bmc=bmc)
    assert ar.main() == 1
    assert bmc.calls == [(4, False)] + [(4, True)] * 3
    assert did["writes"][-1][-1]["phase"] == "off"


def test_main_power_off_error_with_slot_off_goes_on(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}), bmc=FakeBMC(on=False, off_fails=True))
    assert ar.main() == 1
    assert did["bmc"].calls == [(4, False)] + [(4, True)] * 3
    assert 'result="pending"' in did["pushes"][0][2]


def test_main_marks_recovery(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    cycles = [{"node": "homelab-w-1", "at": NOW - 200, "phase": "on"}]
    did = fake_run(monkeypatch, *world(), cycles=cycles)
    assert ar.main() == 0
    assert did["writes"][0][0]["recovered_at"] == NOW
    assert 'result="ok"' in did["pushes"][0][2] and did["bmc"].calls == []


def test_main_dry_run_only_reads(monkeypatch, capsys):
    monkeypatch.setenv("DRY_RUN", "1")
    did = fake_run(monkeypatch, *world(**{"homelab-w-1": 900}))
    assert ar.main() == 0
    assert did["bmc"].calls == [] and did["writes"] == [] and did["pushes"] == []
    assert "dry run: would cycle homelab-w-1" in capsys.readouterr().out


def test_main_refuses_bad_settings(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "yes")
    monkeypatch.setattr(ar, "BMC_FINGERPRINT", "a" * 64)
    assert ar.main() == 2
    monkeypatch.setenv("DRY_RUN", "1")
    monkeypatch.setattr(ar, "BMC_FINGERPRINT", "")
    assert ar.main() == 2


def test_main_stops_on_api_error(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "0")
    monkeypatch.setattr(ar, "BMC_FINGERPRINT", "a" * 64)

    def broken(dry):
        raise ar.Error("GET /api/v1/nodes: HTTP 403")
    monkeypatch.setattr(ar, "read_state", broken)
    assert ar.main() == 1


def test_bmc_login(monkeypatch):
    bmc = ar.BMC()
    sent = []
    monkeypatch.setattr(bmc, "call", lambda m, p, b=None: sent.append((m, p, b)) or {"id": "t0k"})
    monkeypatch.setenv("BMC_USERNAME", "u")
    monkeypatch.setenv("BMC_PASSWORD", "p")
    bmc.login()
    assert bmc.token == "t0k" and sent == [("POST", "/api/bmc/authenticate", {"username": "u", "password": "p"})]
    monkeypatch.setattr(bmc, "call", lambda m, p, b=None: {"response": [{"result": [{"node4": "0"}]}]})
    assert bmc.power() == {4: False}
    bmc.set_power(4, True)
    monkeypatch.delenv("BMC_USERNAME")
    monkeypatch.setattr(ar, "BMC_DIR", "/nonexistent")
    with pytest.raises(ar.Error, match="no login"):
        ar.BMC().login()
