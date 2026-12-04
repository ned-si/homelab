"""AWS cost and backup-bucket exporter (stdlib only, SigV4 signed by hand).

Every INTERVAL seconds it lists the backup bucket (ListObjectsV2, current
versions only) and sums bytes and objects per prefix (the first PREFIX_DEPTH
path segments, e.g. `immich/library`, `cnpg/immich-db`) and storage class.

Once per UTC day it calls Cost Explorer (about $0.01 per call, two calls):
  GetCostAndUsage   DAILY UnblendedCost per SERVICE, from the first day of last
                    month to today: yesterday, month to date, last month
  GetCostForecast   rest of the current month, for the month-end estimate;
                    while AWS has too little history it refuses, and the
                    estimate is the month-to-date daily average instead

A second thread watches the aws-key canary (spec canary-tokens): every
CANARY_INTERVAL seconds it reads CloudTrail event history (LookupEvents, the
last 60 minutes) in every enabled region for events made by the IAM user
CANARY_USER and publishes their count as aws_canary_key_events. The gauge is
rebuilt on each poll, so a restart neither loses nor repeats a touch.

Credentials: AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (the read-only
homelab-metrics-reader user, bootstrap/aws-backup). A missing key or a
PENDING-* sentinel leaves AWS out with aws_exporter_configured 0 and
aws_canary_configured 0.

Logs are JSON lines on stdout.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INTERVAL = int(os.environ.get("INTERVAL", "21600"))
PORT = int(os.environ.get("PORT", "9173"))
BUCKET = os.environ.get("BUCKET", "ned-si-homelab-backups")
REGION = os.environ.get("REGION", "eu-central-1")
PREFIX_DEPTH = int(os.environ.get("PREFIX_DEPTH", "2"))

CANARY_USER = os.environ.get("CANARY_USER", "")
CANARY_WINDOW = 3600
CANARY_PAGES = 20
# The regions enabled by default, when ListRegions fails.
DEFAULT_REGIONS = (
    "ap-northeast-1", "ap-northeast-2", "ap-northeast-3", "ap-south-1", "ap-southeast-1", "ap-southeast-2",
    "ca-central-1", "eu-central-1", "eu-north-1", "eu-west-1", "eu-west-2", "eu-west-3", "sa-east-1",
    "us-east-1", "us-east-2", "us-west-1", "us-west-2")

_metrics = "# no data yet\n"
_canary_metrics = ""
_lock = threading.Lock()
_cost: dict = {"day": None, "families": {}}


def log(level: str, msg: str, **kw) -> None:
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level, "msg": msg}
    rec.update(kw)
    print(json.dumps(rec), flush=True)


def cred(name: str) -> str:
    v = os.environ.get(name, "").strip()
    return "" if not v or v.startswith("PENDING") else v


def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def sign(method: str, host: str, path: str, query: dict, headers: dict, body: bytes,
         region: str, service: str, now: datetime | None = None) -> dict:
    """Headers for an AWS Signature Version 4 request."""
    now = now or datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = amz_date[:8]
    payload = hashlib.sha256(body).hexdigest()
    h = {k.lower(): v.strip() for k, v in headers.items()}
    h.update({"host": host, "x-amz-date": amz_date, "x-amz-content-sha256": payload})
    q = "&".join(f"{urllib.parse.quote(k, safe='-_.~')}={urllib.parse.quote(str(v), safe='-_.~')}"
                 for k, v in sorted(query.items()))
    names = sorted(h)
    canonical = "\n".join([method, urllib.parse.quote(path, safe="/-_.~"), q,
                           "".join(f"{n}:{h[n]}\n" for n in names), ";".join(names), payload])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    k = _hmac(_hmac(_hmac(_hmac(("AWS4" + os.environ["AWS_SECRET_ACCESS_KEY"]).encode(), day), region), service),
              "aws4_request")
    sig = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    h["authorization"] = (f"AWS4-HMAC-SHA256 Credential={os.environ['AWS_ACCESS_KEY_ID']}/{scope}, "
                          f"SignedHeaders={';'.join(names)}, Signature={sig}")
    return h


def request(method: str, host: str, path: str, query: dict, headers: dict, body: bytes,
            region: str, service: str, timeout: float = 60) -> bytes:
    url = f"https://{host}{path}" + ("?" + urllib.parse.urlencode(sorted(query.items()), quote_via=urllib.parse.quote)
                                     if query else "")
    req = urllib.request.Request(url, data=body or None, method=method,
                                 headers=sign(method, host, path, query, headers, body, region, service))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def ce(target: str, payload: dict) -> dict:
    body = json.dumps(payload).encode()
    out = request("POST", "ce.us-east-1.amazonaws.com", "/", {},
                  {"content-type": "application/x-amz-json-1.1",
                   "x-amz-target": f"AWSInsightsIndexService.{target}"}, body, "us-east-1", "ce")
    return json.loads(out)


def list_bucket() -> list[tuple[str, int, str]]:
    host = f"{BUCKET}.s3.{REGION}.amazonaws.com"
    ns = "{http://s3.amazonaws.com/doc/2006-03-01/}"
    objs, cont = [], None
    while True:
        q = {"list-type": "2", "max-keys": "1000"}
        if cont:
            q["continuation-token"] = cont
        root = ET.fromstring(request("GET", host, "/", q, {}, b"", REGION, "s3"))
        for c in root.iter(f"{ns}Contents"):
            objs.append((c.findtext(f"{ns}Key"), int(c.findtext(f"{ns}Size") or 0),
                         c.findtext(f"{ns}StorageClass") or "STANDARD"))
        if root.findtext(f"{ns}IsTruncated") != "true":
            return objs
        cont = root.findtext(f"{ns}NextContinuationToken")


def esc(v) -> str:
    return str(v).replace("\\", "\\\\").replace("\n", " ").replace('"', '\\"')


class Out:
    """Gauges grouped per metric family, as the text format requires."""

    def __init__(self):
        self.families: dict[str, list[str]] = {}

    def g(self, name: str, help_: str, value: float, **labels) -> None:
        self._add("gauge", name, help_, value, labels)

    def c(self, name: str, help_: str, value: float, **labels) -> None:
        self._add("counter", name, help_, value, labels)

    def _add(self, mtype: str, name: str, help_: str, value: float, labels: dict) -> None:
        fam = self.families.setdefault(name, [f"# HELP {name} {help_}", f"# TYPE {name} {mtype}"])
        lab = ",".join(f'{k}="{esc(v)}"' for k, v in sorted(labels.items()))
        fam.append(f"{name}{{{lab}}} {value}" if lab else f"{name} {value}")

    def text(self) -> str:
        return "\n".join(line for fam in self.families.values() for line in fam) + "\n"


def bucket(o: Out) -> None:
    sizes: dict[tuple[str, str], list[int]] = {}
    for key, size, cls in list_bucket():
        prefix = "/".join(key.split("/")[:-1][:PREFIX_DEPTH]) or "(root)"
        s = sizes.setdefault((prefix, cls), [0, 0])
        s[0] += size
        s[1] += 1
    for (prefix, cls), (b, n) in sorted(sizes.items()):
        o.g("aws_s3_prefix_bytes", "Bytes of current objects per prefix and storage class.", b,
            bucket=BUCKET, prefix=prefix, storage_class=cls)
        o.g("aws_s3_prefix_objects", "Current objects per prefix and storage class.", n,
            bucket=BUCKET, prefix=prefix, storage_class=cls)


def costs(o: Out, today: date) -> None:
    """Cost Explorer figures, cached for the UTC day."""
    if _cost["day"] != today:
        first = today.replace(day=1)
        last_first = (first - timedelta(days=1)).replace(day=1)
        o2 = Out()
        r = ce("GetCostAndUsage", {
            "TimePeriod": {"Start": last_first.isoformat(), "End": today.isoformat()},
            "Granularity": "DAILY", "Metrics": ["UnblendedCost"],
            "GroupBy": [{"Type": "DIMENSION", "Key": "SERVICE"}]})
        yday = (today - timedelta(days=1)).isoformat()
        mtd: dict[str, float] = {}
        prev: dict[str, float] = {}
        yest: dict[str, float] = {}
        for period in r.get("ResultsByTime", []):
            start = period["TimePeriod"]["Start"]
            for g in period.get("Groups", []):
                svc = g["Keys"][0]
                amount = float(g["Metrics"]["UnblendedCost"]["Amount"])
                target = mtd if start >= first.isoformat() else prev
                target[svc] = target.get(svc, 0.0) + amount
                if start == yday:
                    yest[svc] = yest.get(svc, 0.0) + amount
        for name, help_, d in (
                ("aws_cost_yesterday_usd", "Unblended cost of the previous UTC day, per service.", yest),
                ("aws_cost_month_to_date_usd", "Unblended cost of the current month up to yesterday, per service.", mtd),
                ("aws_cost_last_month_usd", "Unblended cost of the previous month, per service.", prev)):
            for svc, v in sorted(d.items()):
                o2.g(name, help_, round(v, 4), service=svc)
        month_end = (first + timedelta(days=32)).replace(day=1)
        spent = sum(mtd.values())
        elapsed = (today - first).days
        # Linear fallback: the month-to-date daily average over the whole month.
        forecast = spent / elapsed * (month_end - today).days if elapsed else 0.0
        method = "linear"
        if today + timedelta(days=1) < month_end:
            # The forecast must start today or later; on the last day of the month there is nothing left.
            try:
                f = ce("GetCostForecast", {"TimePeriod": {"Start": today.isoformat(), "End": month_end.isoformat()},
                                           "Granularity": "MONTHLY", "Metric": "UNBLENDED_COST"})
                forecast = float(f.get("Total", {}).get("Amount", 0))
                method = "cost_explorer"
            except urllib.error.HTTPError as e:
                # DataUnavailableException until the account has enough history.
                log("info", "forecast unavailable, linear estimate", detail=e.read(300).decode(errors="replace"))
        o2.g("aws_cost_month_forecast_usd", "Month to date plus the forecast for the rest of the month.",
             round(spent + forecast, 4), method=method)
        _cost.update(day=today, families=o2.families)
        log("info", "cost explorer read", day=today.isoformat())
    o.families.update(_cost["families"])


def collect(today: date | None = None) -> str:
    o = Out()
    ok = bool(cred("AWS_ACCESS_KEY_ID") and cred("AWS_SECRET_ACCESS_KEY"))
    o.g("aws_exporter_configured", "1 if the exporter has AWS credentials.", 1 if ok else 0)
    if ok:
        for name, fn in (("s3", bucket), ("cost", lambda out: costs(out, today or datetime.now(timezone.utc).date()))):
            try:
                fn(o)
                up = 1
            except Exception as e:  # one source failing keeps the other
                up = 0
                detail = e.read(500).decode(errors="replace") if hasattr(e, "read") else ""
                log("error", "collect failed", source=name, error=f"{type(e).__name__}: {e}", detail=detail)
            o.g("aws_exporter_source_up", "1 if the last read of the source succeeded.", up, source=name)
    o.g("aws_exporter_last_run_timestamp_seconds", "End of the last collection.", round(time.time()))
    return o.text()


IAM_USER = re.compile(r"[A-Za-z0-9+=,.@_-]{1,64}")
LOOKUP_TARGET = "com.amazonaws.cloudtrail.v20131101.CloudTrail_20131101.LookupEvents"
THROTTLE_PAUSE = 2


def canary_interval() -> int:
    raw = os.environ.get("CANARY_INTERVAL", "300")
    try:
        v = int(raw)
    except ValueError:
        v = 0
    if not 60 <= v <= 3600:
        log("warning", "CANARY_INTERVAL is not an integer from 60 to 3600, using 300", value=raw[:20])
        return 300
    return v


def aws_error_code(e: Exception) -> str:
    """A short error code for the poll error counter, never a message."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            t = str(json.loads(e.read(2000) or b"{}").get("__type", ""))
        except (ValueError, AttributeError):
            t = ""
        return (t.rsplit("#", 1)[-1] or f"http_{e.code}")[:64]
    if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
        return "timeout"
    if isinstance(e, urllib.error.URLError):
        return "network"
    return type(e).__name__


class CanaryError(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class CanaryWatch:
    """CloudTrail events made by the decoy IAM user, per enabled region."""

    def __init__(self, user: str):
        self.user = user
        self.configured = False
        if not (cred("AWS_ACCESS_KEY_ID") and cred("AWS_SECRET_ACCESS_KEY")):
            log("error", "canary loop off: no AWS credentials")
        elif not IAM_USER.fullmatch(user):
            log("error", "canary loop off: CANARY_USER is not an IAM user name")
        else:
            self.configured = True
        self.regions: list[str] = list(DEFAULT_REGIONS)
        self.regions_day: date | None = None
        self.events: dict[str, dict[tuple[str, str], int]] = {}
        self.errors: dict[tuple[str, str], int] = {}
        self.last_success = 0.0
        self.polled = 0

    def list_regions(self) -> list[str]:
        names, token = [], None
        while True:
            body = {"RegionOptStatusContains": ["ENABLED", "ENABLED_BY_DEFAULT"], "MaxResults": 50}
            if token:
                body["NextToken"] = token
            r = json.loads(request("POST", "account.us-east-1.amazonaws.com", "/listRegions", {},
                                   {"content-type": "application/json"}, json.dumps(body).encode(),
                                   "us-east-1", "account", timeout=10))
            names += [str(x["RegionName"]) for x in r.get("Regions", [])]
            token = r.get("NextToken")
            if not token:
                return sorted(names)

    def refresh_regions(self, today: date) -> None:
        if self.regions_day == today:
            return
        try:
            got = self.list_regions()
            if not got:
                raise ValueError("no regions")
            self.regions = got
        except Exception as e:  # the default regions cover a denied or failing call
            log("warning", "ListRegions failed, using the default regions", error=aws_error_code(e))
            self.regions = list(DEFAULT_REGIONS)
        self.regions_day = today

    def call(self, region: str, body: dict) -> dict:
        for attempt in (0, 1):
            try:
                return json.loads(request("POST", f"cloudtrail.{region}.amazonaws.com", "/", {},
                                          {"content-type": "application/x-amz-json-1.1",
                                           "x-amz-target": LOOKUP_TARGET},
                                          json.dumps(body).encode(), region, "cloudtrail", timeout=10))
            except Exception as e:
                code = aws_error_code(e)
                if code == "ThrottlingException" and attempt == 0:
                    time.sleep(THROTTLE_PAUSE)
                    continue
                raise CanaryError(code) from e
        raise CanaryError("ThrottlingException")

    def keep(self, event: dict) -> tuple[str, str] | None:
        """(event_name, source_ip) of an event by the decoy user; unparsed errs towards paging."""
        try:
            rec = json.loads(event["CloudTrailEvent"])
            ident = rec.get("userIdentity") or {}
            if ident.get("type") != "IAMUser" or ident.get("userName") != self.user:
                return None
            return str(rec.get("eventName") or "unknown")[:64], str(rec.get("sourceIPAddress") or "unknown")[:64]
        except (KeyError, TypeError, ValueError, AttributeError):
            return "unparsed", "unknown"

    def lookup(self, region: str, start: float) -> dict[tuple[str, str], int]:
        counts: dict[tuple[str, str], int] = {}
        token = None
        for _ in range(CANARY_PAGES):
            body = {"LookupAttributes": [{"AttributeKey": "Username", "AttributeValue": self.user}],
                    "StartTime": int(start), "MaxResults": 50}
            if token:
                body["NextToken"] = token
            r = self.call(region, body)
            for ev in r.get("Events", []):
                key = self.keep(ev)
                if key:
                    counts[key] = counts.get(key, 0) + 1
            token = r.get("NextToken")
            if not token:
                return counts
        log("warning", "canary events: more than 20 pages, counted what was read", region=region)
        return counts

    def poll(self, now: float | None = None) -> None:
        now = now or time.time()
        self.refresh_regions(datetime.fromtimestamp(now, timezone.utc).date())
        ok = True
        for region in self.regions:
            try:
                self.events[region] = self.lookup(region, now - CANARY_WINDOW)
            except CanaryError as e:  # the region keeps its last good result
                ok = False
                self.errors[(region, e.code)] = self.errors.get((region, e.code), 0) + 1
                log("warning", "LookupEvents failed", region=region, code=e.code)
        self.events = {r: c for r, c in self.events.items() if r in self.regions}
        self.polled = len(self.regions)
        if ok:
            self.last_success = now

    def text(self) -> str:
        o = Out()
        o.g("aws_canary_configured", "1 if the aws-key canary loop runs (credentials and CANARY_USER set).",
            1 if self.configured else 0)
        if self.configured:
            o.g("aws_canary_last_success_timestamp_seconds",
                "End of the last canary poll in which every region answered; 0 before the first.",
                round(self.last_success))
            o.g("aws_canary_regions_polled", "Regions the last canary poll read.", self.polled)
            for region, counts in sorted(self.events.items()):
                for (name, ip), n in sorted(counts.items()):
                    o.g("aws_canary_key_events", "CloudTrail events by the decoy IAM user in the last 60 minutes.",
                        n, canary="aws-key", region=region, event_name=name, source_ip=ip)
            for (region, code), n in sorted(self.errors.items()):
                o.c("aws_canary_poll_errors_total", "Failed LookupEvents calls per region and error code.",
                    n, region=region, code=code)
        return o.text()


def canary_loop(watch: CanaryWatch, interval: int) -> None:
    global _canary_metrics
    while True:
        started = time.time()
        if watch.configured:
            try:
                watch.poll(started)
            except Exception as e:  # never stop watching on one bad poll
                log("error", "canary poll failed", error=type(e).__name__)
        with _lock:
            _canary_metrics = watch.text()
        if not watch.configured:
            return
        time.sleep(max(1, interval - (time.time() - started)))


def loop() -> None:
    global _metrics
    while True:
        started = time.time()
        body = collect()
        with _lock:
            _metrics = body
        log("info", "collected", seconds=round(time.time() - started, 2))
        time.sleep(max(60, INTERVAL - (time.time() - started)))


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path == "/metrics":
            with _lock:
                data = (_metrics + _canary_metrics).encode()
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
    log("info", "starting", interval=INTERVAL, port=PORT, bucket=BUCKET,
        configured=bool(cred("AWS_ACCESS_KEY_ID")))
    threading.Thread(target=loop, daemon=True).start()
    threading.Thread(target=canary_loop, args=(CanaryWatch(CANARY_USER), canary_interval()), daemon=True).start()
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
