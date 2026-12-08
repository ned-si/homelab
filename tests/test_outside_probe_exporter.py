"""platform/outside-probe/exporter.py: flips to outages, validation, metrics.

The fixtures have the shape of healthchecks.io API v3 with a fake
unique_key; the flips are the heartbeat check's 2026-12-06 outage.
"""
from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "platform" / "outside-probe" / "exporter.py"
FIX = ROOT / "tests" / "fixtures" / "outside-probe"
KEY = "fake-read-only-key"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc).timestamp()
DAY = 86400


def ts(s: str) -> float:
    return datetime.fromisoformat(s).timestamp()


def load(monkeypatch, key: str = KEY):
    monkeypatch.setenv("HC_API_KEY", key)
    spec = importlib.util.spec_from_file_location("outside_probe_exporter", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def checks(**over) -> dict:
    doc = json.loads((FIX / "checks.json").read_text())
    doc["checks"][0].update(over)
    return doc


def flips() -> dict:
    return json.loads((FIX / "flips.json").read_text())


def serve(mod, check_doc, flips_doc, calls=None):
    def fake(url, key):
        assert key == KEY
        if calls is not None:
            calls.append(url)
        if "/flips/" in url:
            return json.dumps(flips_doc).encode()
        return json.dumps(check_doc).encode()
    mod.http_get = fake


def metrics(text: str) -> dict[str, float]:
    return {line.rsplit(" ", 1)[0]: float(line.rsplit(" ", 1)[1])
            for line in text.splitlines() if line and not line.startswith("#")}


def test_recorded_flips_make_one_outage(monkeypatch):
    mod = load(monkeypatch)
    calls = []
    serve(mod, checks(status="up", n_pings=300, last_ping="2026-12-07T11:55:03+00:00"), flips(), calls)
    src = mod.Source(mod.api_key())
    src.poll(NOW)
    m = metrics(src.text())
    start, end = ts("2026-12-06T21:46:54+00:00"), ts("2026-12-06T22:31:22+00:00")
    k = f'{{outage="{int(start)}"}}'
    assert m["outside_probe_source_configured"] == 1
    assert m["outside_probe_source_up"] == 1
    assert m["outside_probe_up"] == 1
    assert m["outside_probe_last_read_timestamp_seconds"] == NOW
    assert m["outside_probe_last_round_timestamp_seconds"] == ts("2026-12-07T11:55:03+00:00")
    assert m[f"outside_probe_outage_start_timestamp_seconds{k}"] == start
    assert m[f"outside_probe_outage_end_timestamp_seconds{k}"] == end
    assert calls[0].endswith("/checks/?slug=homelab-outside")
    assert f"/checks/0000000000000000000000000000000000000000/flips/?start={int(NOW - 92 * DAY)}" in calls[1]


def test_outages_from_flips(monkeypatch):
    o = load(monkeypatch).outages
    # A leading up flip opens nothing; down, down, up is one outage.
    assert o([(100, 1), (200, 0), (250, 0), (300, 1)], "up", 1000) == [(200, 200, 300)]
    # An ongoing outage ends at the read time.
    assert o([(100, 1), (200, 0)], "down", 1000) == [(200, 200, 1000)]
    # No flip while down: the whole window.
    now = 100 * DAY
    assert o([], "down", now) == [(int(now - 32 * DAY), now - 32 * DAY, now)]
    assert o([], "up", now) == []
    # No start before now - WINDOW_DAYS; an outage over before it is dropped.
    old = [(now - 40 * DAY, 0), (now - 39 * DAY, 1), (now - 35 * DAY, 0), (now - 10 * DAY, 1)]
    assert o(old, "up", now) == [(int(now - 35 * DAY), now - 32 * DAY, now - 10 * DAY)]


@pytest.mark.parametrize("check_over", [
    {"status": "weird"},
    {"unique_key": "../../admin"},
    {"unique_key": "ABCDEF"},
    {"unique_key": "a" * 65},
    {"n_pings": -1},
    {"n_pings": True},
    {"n_pings": "3"},
    {"last_ping": "2026-12-07T11:55:03"},
    {"last_ping": "2026-12-07T13:00:00+00:00"},
    {"last_ping": 1733570000},
])
def test_invalid_check_keeps_the_last_good_read(monkeypatch, capsys, check_over):
    mod = load(monkeypatch)
    src = mod.Source(mod.api_key())
    serve(mod, checks(status="up", last_ping="2026-12-07T11:55:03+00:00"), flips())
    src.poll(NOW)
    good = metrics(src.text())
    serve(mod, checks(**check_over), flips())
    src.poll(NOW + 300)
    m = metrics(src.text())
    assert m.pop("outside_probe_source_up") == 0
    good.pop("outside_probe_source_up")
    assert m == good
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["level"] == "error" and line["step"] == "checks"


@pytest.mark.parametrize("check_doc", [
    {"checks": []},
    {"checks": [checks()["checks"][0], checks()["checks"][0]]},
    {"checks": "x"},
    [],
])
def test_not_exactly_one_check(monkeypatch, check_doc):
    mod = load(monkeypatch)
    src = mod.Source(mod.api_key())
    serve(mod, check_doc, flips())
    src.poll(NOW)
    m = metrics(src.text())
    assert m["outside_probe_source_up"] == 0
    assert "outside_probe_last_read_timestamp_seconds" not in m


@pytest.mark.parametrize("flips_doc", [
    [],
    {"flips": None},
    {"flips": [{"timestamp": "2026-12-06T21:46:56+00:00", "up": 2}]},
    {"flips": [{"timestamp": "2026-12-06T21:46:56+00:00", "up": True}]},
    {"flips": [{"timestamp": "2026-12-06T21:46:56+00:00", "up": "0"}]},
    {"flips": [{"timestamp": "2026-12-06T21:46:56", "up": 0}]},
    {"flips": [{"timestamp": "2026-12-07T12:06:00+00:00", "up": 0}]},
    {"flips": [{"up": 0}]},
    {"flips": ["x"]},
    {"flips": [{"timestamp": "2026-12-06T21:46:56+00:00", "up": 0}] * 30001},
])
def test_invalid_flips(monkeypatch, capsys, flips_doc):
    mod = load(monkeypatch)
    src = mod.Source(mod.api_key())
    serve(mod, checks(status="up"), flips_doc)
    src.poll(NOW)
    assert metrics(src.text())["outside_probe_source_up"] == 0
    line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert line["step"] == "flips"


def test_http_error_is_logged_without_secrets(monkeypatch, capsys):
    mod = load(monkeypatch)

    def refuse(url, key):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, io.BytesIO(b"wrong api key " + KEY.encode()))
    mod.http_get = refuse
    src = mod.Source(mod.api_key())
    src.poll(NOW)
    out = capsys.readouterr().out
    rec = json.loads(out.strip().splitlines()[-1])
    assert rec == {"ts": rec["ts"], "level": "error", "msg": "read failed", "step": "checks",
                   "error": "HTTPError", "status": 401}
    assert KEY not in out and "healthchecks.io" not in out


def test_unique_key_never_logged(monkeypatch, capsys):
    mod = load(monkeypatch)
    serve(mod, checks(status="up"), {"flips": [{"timestamp": "bad", "up": 0}]})
    src = mod.Source(mod.api_key())
    src.poll(NOW)
    out = capsys.readouterr().out
    assert "0" * 40 not in out and KEY not in out


@pytest.mark.parametrize("key", ["", "PENDING", "PENDING-HEALTHCHECKS_READONLY_KEY"])
def test_pending_key_reads_nothing(monkeypatch, key):
    mod = load(monkeypatch, key)
    assert mod.api_key() == ""
    src = mod.Source(mod.api_key())
    assert metrics(src.text()) == {"outside_probe_source_configured": 0, "outside_probe_source_up": 0}


@pytest.mark.parametrize("status,up", [("new", None), ("paused", None), ("up", 1), ("grace", 1), ("down", 0)])
def test_state_by_status(monkeypatch, status, up):
    mod = load(monkeypatch)
    serve(mod, checks(status=status), flips())
    src = mod.Source(mod.api_key())
    src.poll(NOW)
    m = metrics(src.text())
    assert m.get("outside_probe_up") == up
    # A never-pinged check has no round.
    assert "outside_probe_last_round_timestamp_seconds" not in m
