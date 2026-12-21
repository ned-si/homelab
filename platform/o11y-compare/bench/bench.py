"""o11y-bench: query time of the experiment's queries on Grafana and SigNoz.

Runs as a Job created from the suspended CronJob o11y-compare/o11y-bench by
scripts/o11y-compare-measure.py --bench. The query file's `experiment` names
the contenders: a (queries.json), Grafana and SigNoz; b (queries-b.json),
Grafana only, as Honeycomb's query API is not on its free plan. For each
entry: one warm-up run per contender, then ROUNDS rounds that alternate the
contender order, GAP_S apart. Every run of a query uses the same absolute [start, end):
end = W1, start = W1 - range, clipped to W0.

Output on stdout, one JSON object per line: one per run (query, contender,
round, warmup, ms, status, bytes, rows), one summary per query and contender
(first_ms is the warm-up run; p50_ms, p95_ms and max_ms are nearest-rank over
the successful measured runs; errors over all runs; failed when more than
FAIL_ABOVE runs fail), then one final line with cache: off.

Configuration (environment): BENCH_WINDOW (or --window) "<W0>/<W1>" in RFC
3339; BENCH_QUERIES (/app/queries.json); BENCH_SECRETS (/secrets, files
grafana-token and signoz-api-key, only those of the contenders are read);
BENCH_GRAFANA_URL, BENCH_SIGNOZ_URL.
Exit 2 on a bad window, a bad queries.json (before any request), an empty
token, or a 401/403 (naming the Secret key).

Stdlib only. Design: .kiro/specs/observability-stack-choice/design.md,
"How query time is measured".
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Callable

CONTENDERS = ("grafana", "signoz")
EXPERIMENTS = {"a": CONTENDERS, "b": ("grafana",)}
RANGES = {"1h": 3600, "24h": 86400, "72h": 259200}
ROUNDS = 20
GAP_S = 2.0
TIMEOUT_S = 60
FAIL_ABOVE = 2
KEYS = {"grafana": "grafana-token", "signoz": "signoz-api-key"}
DEFAULTS = {
    "BENCH_QUERIES": "/app/queries.json",
    "BENCH_SECRETS": "/secrets",
    "BENCH_GRAFANA_URL": "http://kube-prometheus-stack-grafana.monitoring.svc",
    "BENCH_SIGNOZ_URL": "http://signoz.signoz.svc:8080",
}
# T5's trace: the first collect.cycle trace at or after W0, from Tempo's own
# search API through Grafana's data source proxy (documented JSON shape).
TRACE_SEARCH = '{resource.service.name="homelab-dashboard-collector" && name="collect.cycle"}'
TRACE_DATASOURCE = "o11y-tempo"


class ConfigError(Exception):
    """A bad input: exit 2 before or instead of the rounds."""


class AuthError(Exception):
    """A 401 or 403: exit 2 naming the Secret key."""


def log(**fields) -> None:
    print(json.dumps(fields, sort_keys=True), flush=True)


def parse_time(text: str) -> datetime:
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if t.tzinfo is None:
        raise ValueError("no time zone")
    return t.astimezone(timezone.utc)


def parse_window(text: str | None) -> tuple[datetime, datetime]:
    if not text or "/" not in text:
        raise ConfigError("window: set BENCH_WINDOW or --window to <W0>/<W1> (RFC 3339)")
    a, b = text.split("/", 1)
    try:
        w0, w1 = parse_time(a), parse_time(b)
    except ValueError as e:
        raise ConfigError(f"window: {text!r} is not two RFC 3339 times ({e})") from None
    if w1 <= w0:
        raise ConfigError(f"window: {text!r} ends before it starts")
    return w0, w1


def read_token(secrets: str, key: str) -> str:
    try:
        with open(os.path.join(secrets, key)) as f:
            token = f.read().strip()
    except OSError:
        token = ""
    if not token:
        raise ConfigError(f"Secret o11y-bench key {key} is empty or missing")
    return token


def validate(doc) -> list[str]:
    if not isinstance(doc, dict) or not isinstance(doc.get("queries"), list) or not doc["queries"]:
        return ["queries.json: no queries list"]
    contenders = EXPERIMENTS.get(doc.get("experiment"))
    if contenders is None:
        return [f"queries.json: experiment {doc.get('experiment')!r} is not one of {sorted(EXPERIMENTS)}"]
    errors, seen = [], set()
    for i, q in enumerate(doc["queries"]):
        qid = q.get("id") if isinstance(q, dict) else None
        where = f"queries[{i}] {qid or '?'}"
        if not qid:
            errors.append(f"{where}: no id")
        elif qid in seen:
            errors.append(f"{where}: duplicate id")
        seen.add(qid)
        if not isinstance(q, dict):
            continue
        if q.get("range") not in RANGES:
            errors.append(f"{where}: range {q.get('range')!r} is not one of {sorted(RANGES)}")
        g = q.get("grafana")
        if not isinstance(g, dict) or not g.get("datasource_uid") or not g.get("targets"):
            errors.append(f"{where}: missing grafana body")
        s = q.get("signoz")
        if "signoz" not in contenders:
            if s is not None:
                errors.append(f"{where}: signoz body in experiment {doc['experiment']}")
        elif not isinstance(s, dict) or not (s.get("compositeQuery") or {}).get("queries"):
            errors.append(f"{where}: missing signoz body")
        elif s.get("noCache") is not True:
            errors.append(f"{where}: signoz body without noCache: true")
    return errors


def interval(q: dict, w0: datetime, w1: datetime) -> tuple[int, int]:
    """[start, end) in ms: end = W1, start = W1 - range, clipped to W0."""
    end = int(w1.timestamp() * 1000)
    start = max(end - RANGES[q["range"]] * 1000, int(w0.timestamp() * 1000))
    return start, end


def _fill(obj, placeholder: str | None, trace_id: str | None):
    if not placeholder or trace_id is None:
        return obj
    return json.loads(json.dumps(obj).replace(placeholder, trace_id))


def grafana_body(q: dict, start: int, end: int, placeholder=None, trace_id=None) -> dict:
    g = q["grafana"]
    ds = {"uid": g["datasource_uid"]}
    extra = {}
    if q.get("step_s"):
        extra = {"intervalMs": q["step_s"] * 1000,
                 "maxDataPoints": max(1, (end - start) // (q["step_s"] * 1000))}
    targets = [{"refId": chr(ord("A") + j), "datasource": ds, **extra, **t}
               for j, t in enumerate(_fill(g["targets"], placeholder, trace_id))]
    return {"queries": targets, "from": str(start), "to": str(end)}


def signoz_body(q: dict, start: int, end: int, placeholder=None, trace_id=None) -> dict:
    return {**_fill(q["signoz"], placeholder, trace_id), "start": start, "end": end}


def grafana_rows(doc: dict, request_type: str) -> tuple[int, str | None]:
    """Series (time_series, scalar) or rows (raw) of the first target; an error message if any."""
    results = doc.get("results") if isinstance(doc, dict) else None
    if not isinstance(results, dict) or not results:
        return 0, "no results"
    for ref, r in sorted(results.items()):
        if r.get("error") or int(r.get("status") or 200) >= 400:
            return 0, f"{ref}: {r.get('error') or r.get('status')}"
    counts = []
    for _, r in sorted(results.items()):
        frames = r.get("frames") or []
        lengths = [len(((f.get("data") or {}).get("values") or [[]])[0] or []) for f in frames]
        counts.append(sum(lengths) if request_type == "raw" else sum(1 for n in lengths if n))
    return counts[0], None


def signoz_rows(doc: dict) -> tuple[int, str | None]:
    if not isinstance(doc, dict) or doc.get("status") != "success":
        err = doc.get("error") if isinstance(doc, dict) else None
        return 0, str((err or {}).get("message") if isinstance(err, dict) else err or "status not success")
    results = ((doc.get("data") or {}).get("data") or {}).get("results")
    if not isinstance(results, list):
        return 0, "no results"
    n = 0
    for r in results:
        if "aggregations" in r:
            n += max([len(b.get("series") or []) for b in r.get("aggregations") or []] or [0])
        elif "rows" in r:
            n += len(r.get("rows") or [])
        else:
            n += len(r.get("data") or [])
    return n, None


def post(url: str, body: dict, headers: dict, timeout: float = TIMEOUT_S) -> tuple[int | str, bytes, float]:
    """One POST: (status or 'timeout'/'error', body, wall ms from send to body read)."""
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in headers.items():
        req.add_header(k, v)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            status: int | str = resp.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except TimeoutError:
        raw, status = b"", "timeout"
    except (urllib.error.URLError, OSError) as e:
        raw, status = str(getattr(e, "reason", e)).encode(), "timeout" if "timed out" in str(e) else "error"
    return status, raw, (time.perf_counter() - t0) * 1000


def contenders(doc: dict) -> tuple[str, ...]:
    return EXPERIMENTS[doc["experiment"]]


def request_type(q: dict) -> str:
    """A's entries carry it in the SigNoz body, B's on the entry."""
    return (q.get("signoz") or {}).get("requestType") or q.get("request_type", "time_series")


class Bench:
    def __init__(self, env: dict, tokens: dict, out: Callable = log, sleep: Callable = time.sleep,
                 rounds: int | None = None, gap_s: float | None = None, contenders: tuple[str, ...] = CONTENDERS):
        self.grafana = env["BENCH_GRAFANA_URL"].rstrip("/")
        self.signoz = env["BENCH_SIGNOZ_URL"].rstrip("/")
        self.tokens = tokens
        self.contenders = contenders
        self.out, self.sleep = out, sleep
        self.rounds = ROUNDS if rounds is None else rounds
        self.gap_s = GAP_S if gap_s is None else gap_s

    def _headers(self, contender: str) -> dict:
        if contender == "grafana":
            return {"Authorization": f"Bearer {self.tokens['grafana']}"}
        return {"SIGNOZ-API-KEY": self.tokens["signoz"]}

    def call(self, contender: str, q: dict, start: int, end: int, placeholder=None, trace_id=None) -> dict:
        if contender == "grafana":
            url, body = self.grafana + "/api/ds/query", grafana_body(q, start, end, placeholder, trace_id)
        else:
            url, body = self.signoz + "/api/v5/query_range", signoz_body(q, start, end, placeholder, trace_id)
        status, raw, ms = post(url, body, self._headers(contender))
        if status in (401, 403):
            raise AuthError(f"{contender} answered {status}: check Secret o11y-bench key {KEYS[contender]}")
        run = {"ms": round(ms, 1), "status": status, "bytes": len(raw), "rows": 0, "error": None}
        if status != 200:
            run["error"] = raw[:200].decode(errors="replace") or str(status)
            return run
        try:
            doc = json.loads(raw)
        except ValueError:
            run["error"] = "no JSON body"
            return run
        kind = request_type(q)
        run["rows"], run["error"] = grafana_rows(doc, kind) if contender == "grafana" else signoz_rows(doc)
        return run

    def trace_id(self, w0: datetime, w1: datetime) -> str:
        """Trace ID of the first collect.cycle trace starting at or after W0."""
        start = int(w0.timestamp())
        end = min(start + 3600, int(w1.timestamp()))
        query = urllib.parse.urlencode({"q": TRACE_SEARCH, "start": start, "end": end, "limit": 100, "spss": 1})
        url = f"{self.grafana}/api/datasources/proxy/uid/{TRACE_DATASOURCE}/api/search?{query}"
        req = urllib.request.Request(url, headers=self._headers("grafana"))
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                doc = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise AuthError(f"grafana answered {e.code}: check Secret o11y-bench key {KEYS['grafana']}") from None
            raise ConfigError(f"T5: trace search answered {e.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise ConfigError(f"T5: trace search failed: {e}") from None
        starts = [(int(t.get("startTimeUnixNano") or 0), t["traceID"]) for t in doc.get("traces") or []
                  if t.get("traceID") and int(t.get("startTimeUnixNano") or 0) >= start * 10**9]
        if not starts:
            raise ConfigError(f"T5: no collect.cycle trace in the hour after {w0.isoformat()}")
        return min(starts)[1]

    def query(self, q: dict, w0: datetime, w1: datetime, placeholder=None, trace_id=None) -> list[dict]:
        start, end = interval(q, w0, w1)
        runs: dict[str, list[dict]] = {c: [] for c in self.contenders}
        order = [(0, list(self.contenders))]
        order += [(r, list(self.contenders) if r % 2 else list(reversed(self.contenders)))
                  for r in range(1, self.rounds + 1)]
        first = True
        for rnd, contenders in order:
            for c in contenders:
                if not first:
                    self.sleep(self.gap_s)
                first = False
                run = self.call(c, q, start, end, placeholder, trace_id)
                run.update(query=q["id"], contender=c, round=rnd, warmup=rnd == 0)
                runs[c].append(run)
                self.out(**run)
        summaries = [summarise(q["id"], c, runs[c], start, end) for c in self.contenders]
        for s in summaries:
            self.out(**s)
        return summaries


def nearest_rank(values: list[float], p: float) -> float | None:
    """The smallest value with at least p% of the values at or below it."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def summarise(qid: str, contender: str, runs: list[dict], start: int, end: int) -> dict:
    measured = [r["ms"] for r in runs if not r["warmup"] and r["error"] is None]
    errors = sum(1 for r in runs if r["error"] is not None)
    ok_rows = [r["rows"] for r in runs if r["error"] is None]
    return {
        "summary": qid, "contender": contender, "start_ms": start, "end_ms": end,
        "first_ms": runs[0]["ms"] if runs else None,
        "p50_ms": nearest_rank(measured, 50), "p95_ms": nearest_rank(measured, 95),
        "max_ms": max(measured) if measured else None,
        "runs": len(runs), "errors": errors, "rows": ok_rows[-1] if ok_rows else None,
        "failed": errors > FAIL_ABOVE,
    }


def main(argv: list[str] | None = None, env: dict | None = None, sleep: Callable = time.sleep,
         out: Callable = log) -> int:
    env = {**DEFAULTS, **(os.environ if env is None else env)}
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--window", default=env.get("BENCH_WINDOW"), help="<W0>/<W1>, RFC 3339")
    args = parser.parse_args(argv)
    try:
        w0, w1 = parse_window(args.window)
        try:
            with open(env["BENCH_QUERIES"]) as f:
                doc = json.load(f)
        except (OSError, ValueError) as e:
            raise ConfigError(f"queries.json: {e}") from None
        errors = validate(doc)
        if errors:
            raise ConfigError("; ".join(errors))
        tokens = {c: read_token(env["BENCH_SECRETS"], KEYS[c]) for c in contenders(doc)}
        bench = Bench(env, tokens, out=out, sleep=sleep, contenders=contenders(doc))
        placeholder = doc.get("trace_id_placeholder")
        out(msg="started", window=f"{w0.isoformat()}/{w1.isoformat()}", queries=len(doc["queries"]),
            rounds=bench.rounds)
        trace_id = None
        if placeholder and any(placeholder in json.dumps(q) for q in doc["queries"]):
            trace_id = bench.trace_id(w0, w1)
        failed = []
        for q in doc["queries"]:
            for s in bench.query(q, w0, w1, placeholder, trace_id):
                if s["failed"]:
                    failed.append(f"{s['summary']}/{s['contender']}")
    except (ConfigError, AuthError) as e:
        out(level="ERROR", msg=str(e))
        return 2
    # No results cache answers a run: every SigNoz body carries noCache
    # (validated above), Loki runs with cache_results false, Prometheus,
    # Tempo and Grafana OSS have none (design, "How query time is measured").
    out(msg="done", cache="off", queries=len(doc["queries"]), failed=failed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
