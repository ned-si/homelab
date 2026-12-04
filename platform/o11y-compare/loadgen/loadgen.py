"""Synthetic requests to homelab-dashboard-web for the stack comparison.

One request every LOADGEN_INTERVAL_S seconds to LOADGEN_TARGET, marked with
X-Homelab-Synthetic: o11y-loadgen, the path, theme cookie and method drawn
from random.Random(LOADGEN_SEED). Never retries; one JSON line a minute.
/healthz on 8080 answers 503 once the loop is stuck, for the kubelet.
Spec: .kiro/specs/observability-stack-choice/design.md#load-generator.
"""
from __future__ import annotations

import http.server
import json
import os
import random
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HEADER = "X-Homelab-Synthetic"
HEADER_VALUE = "o11y-loadgen"
DEFAULT_INTERVAL_S = 5
DEFAULT_SEED = 801
TIMEOUT_S = 5
REPORT_EVERY_S = 60
HEALTH_PORT = 8080

# (value, share in percent); design "Load generator".
PATHS = [("/", 50), ("/fr/", 25), ("/snapshot.json", 15), ("/theme.css", 5), ("/does-not-exist", 5)]
THEMES = [(None, 40), ("light", 30), ("dark", 30)]
METHODS = [("GET", 90), ("HEAD", 10)]


class ConfigError(ValueError):
    """A LOADGEN_* value out of its rule."""

    def __init__(self, variable: str, reason: str):
        super().__init__(reason)
        self.variable = variable


def log(level: str, msg: str, **fields) -> None:
    print(json.dumps({"level": level, "msg": msg, **fields}, sort_keys=True), flush=True)


def _int(env: dict, name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(name, "not an integer") from None


def parse_config(env: dict) -> dict:
    """The validated configuration; ConfigError on a bad value."""
    target = env.get("LOADGEN_TARGET", "")
    u = urllib.parse.urlsplit(target)
    if u.scheme != "http" or not u.netloc:
        raise ConfigError("LOADGEN_TARGET", "not an absolute http URL")
    interval = _int(env, "LOADGEN_INTERVAL_S", DEFAULT_INTERVAL_S)
    if not 1 <= interval <= 60:
        raise ConfigError("LOADGEN_INTERVAL_S", "not between 1 and 60")
    seed = _int(env, "LOADGEN_SEED", DEFAULT_SEED)
    return {"target": target.rstrip("/"), "interval": interval, "seed": seed}


def _draw(rng: random.Random, choices: list) -> object:
    values, weights = zip(*choices)
    return rng.choices(values, weights=weights)[0]


def pick(rng: random.Random) -> tuple:
    """(method, path, theme) of the next request; theme None sends no cookie."""
    return _draw(rng, METHODS), _draw(rng, PATHS), _draw(rng, THEMES)


def send(target: str, method: str, path: str, theme) -> str:
    """One request; the status code, or 'connection' when none came back."""
    req = urllib.request.Request(target + path, method=method, headers={HEADER: HEADER_VALUE})
    if theme:
        req.add_header("Cookie", f"theme={theme}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            resp.read()
            return str(resp.status)
    except urllib.error.HTTPError as e:
        return str(e.code)
    except (urllib.error.URLError, OSError):
        return "connection"


class Heartbeat:
    """When the loop last finished a request, for the kubelet's probes."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.at = clock()

    def beat(self) -> None:
        self.at = self.clock()

    def alive(self, interval: int) -> bool:
        # A request can take TIMEOUT_S on top of the interval.
        return self.clock() - self.at <= 3 * (interval + TIMEOUT_S)


def serve_health(heartbeat: Heartbeat, interval: int, port: int = HEALTH_PORT):
    """GET /healthz: 200 while the loop runs, 503 once it is stuck."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            ok = self.path == "/healthz" and heartbeat.alive(interval)
            self.send_response(200 if ok else 503 if self.path == "/healthz" else 404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def run(cfg: dict, count=None, sleep=time.sleep, clock=time.monotonic, heartbeat=None) -> None:
    """Send count requests (forever when None), one per interval."""
    rng = random.Random(cfg["seed"])
    requests, errors = 0, {}
    next_at = report_at = clock()
    report_at += REPORT_EVERY_S
    sent = 0
    while count is None or sent < count:
        status = send(cfg["target"], *pick(rng))
        sent += 1
        requests += 1
        if heartbeat:
            heartbeat.beat()
        if not status.startswith(("2", "3")):
            errors[status] = errors.get(status, 0) + 1
        if clock() >= report_at:
            log("INFO", "requests sent", requests=requests, errors=errors)
            requests, errors = 0, {}
            report_at += REPORT_EVERY_S
        next_at += cfg["interval"]
        sleep(max(0.0, next_at - clock()))


def main(env=None, count=None, port=HEALTH_PORT) -> int:
    try:
        cfg = parse_config(os.environ if env is None else env)
    except ConfigError as e:
        log("ERROR", "bad configuration", variable=e.variable, reason=str(e))
        return 2
    log("INFO", "started", target=cfg["target"], interval_s=cfg["interval"], seed=cfg["seed"])
    heartbeat = Heartbeat()
    httpd = serve_health(heartbeat, cfg["interval"], port)
    try:
        run(cfg, count=count, heartbeat=heartbeat)
    finally:
        httpd.shutdown()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
