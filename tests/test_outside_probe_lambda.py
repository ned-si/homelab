"""bootstrap/outside-probe/lambda/outside_probe.py: the round, the ping, the logs."""
from __future__ import annotations

import importlib.util
import io
import json
import socket
import ssl
import threading
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "bootstrap" / "outside-probe" / "lambda" / "outside_probe.py"
PING_URL = "https://hc-ping.com/00000000-fake-ping-url"
TARGETS = [f"https://app{i}.example.org/health" for i in range(12)]


def load():
    spec = importlib.util.spec_from_file_location("outside_probe", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def fake_fetch(failing: dict):
    """Each URL in failing raises its exception or returns its status; the others 200."""
    def fetch(url):
        how = failing.get(url, 200)
        if isinstance(how, Exception):
            raise how
        return how
    return fetch


class Recorder:
    def __init__(self):
        self.pings, self.lines = [], []

    def ping(self, down, body):
        self.pings.append((down, body))

    def log(self, level, msg, **kw):
        self.lines.append((level, msg, kw))


@pytest.mark.parametrize("n_failed,state", [(5, "up"), (6, "down"), (12, "down"), (0, "up")])
def test_down_at_half_or_more(n_failed, state):
    mod = load()
    rec = Recorder()
    failing = {u: 500 for u in TARGETS[:n_failed]}
    out = mod.run_round(TARGETS, fake_fetch(failing), rec.ping, rec.log, "3")
    assert out == {"round": state, "failed": n_failed, "targets": 12}
    assert rec.pings == [(state == "down", f"{state} {n_failed}/12 lag 3s")]
    level, msg, kw = rec.lines[0]
    assert (level, msg) == ("info", "round")
    assert kw["failed_hosts"] == [f"app{i}.example.org" for i in range(n_failed)]


@pytest.mark.parametrize("failure", [
    404, 500, 302, 199,
    ssl.SSLCertVerificationError("certificate verify failed"),
    TimeoutError("timed out"),
    socket.timeout("timed out"),
    urllib.error.URLError("no route"),
    urllib.error.HTTPError("https://x", 302, "Found", {}, None),
])
def test_each_failure_fails_one_name(failure):
    mod = load()
    rec = Recorder()
    out = mod.run_round(TARGETS, fake_fetch({TARGETS[0]: failure}), rec.ping, rec.log)
    assert out["failed"] == 1 and out["round"] == "up"
    assert rec.pings == [(False, "up 1/12 lag ?s")]


class Redirecting(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
        else:
            self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


def test_no_redirect_turns_a_302_into_an_error():
    mod = load()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Redirecting)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        opener = urllib.request.build_opener(mod.NoRedirect())
        base = f"http://127.0.0.1:{srv.server_port}"
        with opener.open(f"{base}/ok", timeout=5) as r:
            assert r.status == 200
        with pytest.raises(urllib.error.HTTPError) as e:
            opener.open(f"{base}/redirect", timeout=5)
        assert e.value.code == 302
    finally:
        srv.shutdown()


class FakeOpener:
    def __init__(self, fail_times=0):
        self.fail_times, self.requests = fail_times, []

    def open(self, req, timeout):
        self.requests.append((req.full_url, req.get_method(), req.data, timeout))
        if len(self.requests) <= self.fail_times:
            raise urllib.error.URLError("unreachable")
        return io.BytesIO(b"OK")


def test_ping_up_and_fail_urls():
    mod = load()
    op = FakeOpener()
    ping = mod.make_ping(PING_URL, opener=op, sleep=lambda s: None)
    ping(False, "up 0/12 lag 3s")
    ping(True, "down 7/12 lag 3s")
    assert [r[:3] for r in op.requests] == [
        (PING_URL, "POST", b"up 0/12 lag 3s"),
        (PING_URL + "/fail", "POST", b"down 7/12 lag 3s"),
    ]
    assert all(r[3] == 10 for r in op.requests)


def test_ping_retries_three_times_then_raises():
    mod = load()
    pauses = []
    op = FakeOpener(fail_times=5)
    ping = mod.make_ping(PING_URL, opener=op, sleep=pauses.append)
    with pytest.raises(urllib.error.URLError):
        ping(False, "up 0/12 lag 3s")
    assert len(op.requests) == 3 and pauses == [2, 2]
    op = FakeOpener(fail_times=2)
    mod.make_ping(PING_URL, opener=op, sleep=lambda s: None)(False, "up")
    assert len(op.requests) == 3


def test_empty_ping_url_probes_nothing(monkeypatch, capsys):
    mod = load()
    monkeypatch.setenv("PING_URL", "")
    mod.fetch = lambda url: pytest.fail("probed without a ping URL")
    assert mod.handler({}, None) == {"round": None}
    rec = json.loads(capsys.readouterr().out.strip())
    assert rec["level"] == "warning"


def test_failed_ping_is_logged_without_the_url(monkeypatch, capsys):
    mod = load()
    monkeypatch.setenv("PING_URL", PING_URL)
    mod.fetch = lambda url: 200
    monkeypatch.setattr(mod.time, "sleep", lambda s: None)

    def refuse(self, req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, f"not found {req.full_url}", {}, None)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", refuse)
    scheduled = (datetime.now(timezone.utc) - timedelta(seconds=4)).isoformat()
    assert mod.handler({"scheduled": scheduled}, None) == {"round": None}
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.strip().splitlines()]
    assert lines[0]["msg"] == "round" and lines[0]["round"] == "up"
    assert lines[0]["lag"] in ("4", "5")
    assert lines[-1] == {"level": "warning", "msg": "ping failed, round not recorded", "error": "HTTPError"}
    assert "hc-ping" not in out and "fake-ping-url" not in out


def test_handler_round_with_real_targets(monkeypatch, capsys):
    mod = load()
    monkeypatch.setenv("PING_URL", PING_URL)
    seen = []
    mod.fetch = lambda url: seen.append(url) or 200
    sent = []
    monkeypatch.setattr(mod, "make_ping", lambda url: (lambda down, body: sent.append((url, down, body))))
    out = mod.handler({"scheduled": "not a time"}, None)
    assert out == {"round": "up", "failed": 0, "targets": 12}
    assert sorted(seen) == sorted(mod.load_targets())
    assert sent == [(PING_URL, False, "up 0/12 lag ?s")]
    assert PING_URL not in capsys.readouterr().out


@pytest.mark.parametrize("doc", ['{"a": 1}', "[]", '["http://plain.example.org/"]', "[1]", json.dumps(["https://x"] * 51)])
def test_invalid_targets_record_no_round(tmp_path, doc):
    mod = load()
    p = tmp_path / "targets.json"
    p.write_text(doc)
    with pytest.raises(ValueError):
        mod.load_targets(p)


def test_lag():
    mod = load()
    assert mod.lag_of({}) == "?"
    assert mod.lag_of({"scheduled": "2026-12-07T12:00:00"}) == "?"
    now = datetime.now(timezone.utc)
    assert mod.lag_of({"scheduled": (now - timedelta(seconds=30)).isoformat()}) in ("30", "31")
