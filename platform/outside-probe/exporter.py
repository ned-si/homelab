"""outside-probe exporter (stdlib only): the platform as seen from the internet.

An AWS Lambda function probes the public names every 5 minutes and pings the
healthchecks.io check CHECK_SLUG with each round's state
(bootstrap/outside-probe). Every INTERVAL seconds this exporter reads that
check and its flips over LOOKBACK_DAYS with a read-only API key and publishes
the outages of the last WINDOW_DAYS as pairs of series; the recording rules
of homelab.slo.platform turn them into the platform figure (docs/sre.md).

A failed read keeps the last good result and sets outside_probe_source_up 0.
HC_API_KEY empty or PENDING: only outside_probe_source_configured 0 and
outside_probe_source_up 0.

Logs are JSON lines on stdout. They never hold the key, the check's
unique_key, a URL or a response body.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_URL = os.environ.get("API_URL", "https://healthchecks.io/api/v3").rstrip("/")
CHECK_SLUG = os.environ.get("CHECK_SLUG", "homelab-outside")
INTERVAL = int(os.environ.get("INTERVAL", "300"))
PORT = int(os.environ.get("PORT", "9175"))
LOOKBACK_DAYS = int(os.environ.get("LOOKBACK_DAYS", "92"))
WINDOW_DAYS = int(os.environ.get("WINDOW_DAYS", "32"))
TIMEOUT = 20
# More than one flip per 5-minute round over 92 days cannot happen.
MAX_FLIPS = 30000
FUTURE_SLACK = 300
STATUSES = ("new", "up", "grace", "down", "paused")
UNIQUE_KEY = re.compile(r"[0-9a-f]{1,64}")

_lock = threading.Lock()
_metrics = "# no data yet\n"


def log(level: str, msg: str, **kw) -> None:
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level, "msg": msg}
    rec.update(kw)
    print(json.dumps(rec), flush=True)


def api_key() -> str:
    v = os.environ.get("HC_API_KEY", "").strip()
    return "" if not v or v.startswith("PENDING") else v


class ReadError(Exception):
    """A read that failed; carries what may be logged: the step and the HTTP status."""

    def __init__(self, step: str, error: str, status: int | None = None):
        super().__init__(step)
        self.step, self.error, self.status = step, error, status


def http_get(url: str, key: str) -> bytes:
    req = urllib.request.Request(url, headers={"X-Api-Key": key, "User-Agent": "homelab-outside-probe-exporter"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        if r.status != 200:
            raise urllib.error.HTTPError(url, r.status, "unexpected status", r.headers, None)
        return r.read()


def get_json(step: str, url: str, key: str):
    try:
        return json.loads(http_get(url, key))
    except urllib.error.HTTPError as e:
        raise ReadError(step, type(e).__name__, e.code) from None
    except Exception as e:  # network, timeout, invalid JSON: the class is enough
        raise ReadError(step, type(e).__name__) from None


def parse_time(v, now: float) -> float:
    """An ISO 8601 time with an offset, not after now + 5 minutes."""
    if not isinstance(v, str):
        raise ValueError("time is not a string")
    t = datetime.fromisoformat(v)
    if t.tzinfo is None:
        raise ValueError("time without offset")
    ts = t.timestamp()
    if ts > now + FUTURE_SLACK:
        raise ValueError("time in the future")
    return ts


def validate_check(doc, now: float) -> dict:
    if not isinstance(doc, dict) or not isinstance(doc.get("checks"), list) or len(doc["checks"]) != 1:
        raise ValueError("not exactly one check")
    c = doc["checks"][0]
    if not isinstance(c, dict):
        raise ValueError("check is not an object")
    key = c.get("unique_key")
    if not isinstance(key, str) or not UNIQUE_KEY.fullmatch(key):
        raise ValueError("bad unique_key")
    if c.get("status") not in STATUSES:
        raise ValueError("bad status")
    n = c.get("n_pings")
    if not isinstance(n, int) or isinstance(n, bool) or n < 0:
        raise ValueError("bad n_pings")
    last = c.get("last_ping")
    return {"unique_key": key, "status": c["status"],
            "last_ping": None if last is None else parse_time(last, now)}


def validate_flips(doc, now: float) -> list[tuple[float, int]]:
    flips = doc.get("flips") if isinstance(doc, dict) else None
    if not isinstance(flips, list) or len(flips) > MAX_FLIPS:
        raise ValueError("flips is not a list of at most 30000")
    out = []
    for f in flips:
        if not isinstance(f, dict):
            raise ValueError("flip is not an object")
        up = f.get("up")
        if type(up) is not int or up not in (0, 1):
            raise ValueError("bad up")
        out.append((parse_time(f.get("timestamp"), now), up))
    return out


def outages(flips: list[tuple[float, int]], status: str, now: float,
            window_days: int = WINDOW_DAYS) -> list[tuple[int, float, float]]:
    """(unclamped start in whole seconds, clamped start, end) per outage in the window.

    A down flip opens an outage unless one is open; an up flip closes it; a
    leading up flip is the first round, or the end of an outage older than
    the lookback. An outage still open ends now. No flip at all while the
    check is down: one outage over the whole window.
    """
    spans, start = [], None
    for t, up in sorted(flips):
        if up == 0 and start is None:
            start = t
        elif up == 1 and start is not None:
            spans.append((start, t))
            start = None
    if start is not None:
        spans.append((start, now))
    lo = now - window_days * 86400
    if not flips and status == "down":
        spans.append((lo, now))
    return [(int(s), max(s, lo), e) for s, e in spans if e > lo]


class Source:
    def __init__(self, key: str):
        self.key = key
        self.up = False
        self.result: dict | None = None  # the last good read

    def read(self, now: float) -> dict:
        q = urllib.parse.urlencode({"slug": CHECK_SLUG})
        doc = get_json("checks", f"{API_URL}/checks/?{q}", self.key)
        try:
            check = validate_check(doc, now)
        except (ValueError, TypeError) as e:
            raise ReadError("checks", type(e).__name__) from None
        q = urllib.parse.urlencode({"start": int(now - LOOKBACK_DAYS * 86400)})
        doc = get_json("flips", f"{API_URL}/checks/{check['unique_key']}/flips/?{q}", self.key)
        try:
            flips = validate_flips(doc, now)
        except (ValueError, TypeError) as e:
            raise ReadError("flips", type(e).__name__) from None
        return {"read": now, "status": check["status"], "last_ping": check["last_ping"],
                "outages": outages(flips, check["status"], now)}

    def poll(self, now: float) -> None:
        try:
            result = self.read(now)
        except ReadError as e:
            self.up = False
            log("error", "read failed", step=e.step, error=e.error, status=e.status)
            return
        if self.result is None:
            log("info", "first good read", status=result["status"], outages=len(result["outages"]))
        self.result, self.up = result, True

    def text(self) -> str:
        lines = []

        def g(name: str, help_: str, samples: list[tuple[str, float]]) -> None:
            lines.append(f"# HELP {name} {help_}")
            lines.append(f"# TYPE {name} gauge")
            lines.extend(f"{name}{labels} {value}" for labels, value in samples)

        g("outside_probe_source_configured", "1 when a read-only healthchecks.io key is set.",
          [("", 1 if self.key else 0)])
        g("outside_probe_source_up", "1 when the latest read of the check succeeded.", [("", 1 if self.up else 0)])
        r = self.result
        if r is None:
            return "\n".join(lines) + "\n"
        g("outside_probe_last_read_timestamp_seconds", "Time of the latest successful read.", [("", r["read"])])
        if r["status"] in ("up", "grace", "down"):
            g("outside_probe_up", "1 while the check is up or in grace, 0 while it is down.",
              [("", 0 if r["status"] == "down" else 1)])
        if r["last_ping"] is not None:
            g("outside_probe_last_round_timestamp_seconds", "Time of the latest round the check received.",
              [("", r["last_ping"])])
        g("outside_probe_outage_start_timestamp_seconds",
          "Start of an outage, clamped to the window; outage is the unclamped start.",
          [(f'{{outage="{k}"}}', s) for k, s, _ in r["outages"]])
        g("outside_probe_outage_end_timestamp_seconds", "End of an outage; the read time while it lasts.",
          [(f'{{outage="{k}"}}', e) for k, _, e in r["outages"]])
        return "\n".join(lines) + "\n"


def loop(src: Source) -> None:
    global _metrics
    while True:
        started = time.time()
        if src.key:
            src.poll(started)
        with _lock:
            _metrics = src.text()
        time.sleep(max(10, INTERVAL - (time.time() - started)))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            with _lock:
                data = _metrics.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
        elif self.path == "/healthz":
            data = b"ok\n"
            self.send_response(200)
        else:
            data = b"not found\n"
            self.send_response(404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # scrapes are not logged
        pass


if __name__ == "__main__":
    source = Source(api_key())
    log("info", "starting", interval=INTERVAL, port=PORT, configured=bool(source.key))
    threading.Thread(target=loop, args=(source,), daemon=True).start()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
