"""The outside probe: one round against the public names, from AWS.

EventBridge Scheduler invokes the handler every 5 minutes. A round GETs every
URL of targets.json with the checks of the in-cluster http_2xx module (a 2xx
status, valid TLS, no redirect, 10 seconds) and is down when half or more
fail. It reports the round to the healthchecks.io check behind PING_URL:
PING_URL on up, PING_URL/fail on down, with the body
"<up|down> <failed>/<total> lag <seconds>s".

The handler never raises: a round that cannot reach the homelab is a
measurement, and the schedule does not retry. Logs are JSON lines on stdout
(CloudWatch Logs); they never hold PING_URL, an exception message or a
response body.

Standard library only (docs/observability.md, Outside probe).
"""
from __future__ import annotations

import json
import os
import ssl
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

TIMEOUT = 10
PING_ATTEMPTS = 3
PING_PAUSE = 2
USER_AGENT = "homelab-outside-probe"
TARGETS = Path(__file__).with_name("targets.json")


def log(level: str, msg: str, **kw) -> None:
    rec = {"level": level, "msg": msg}
    rec.update(kw)
    print(json.dumps(rec), flush=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is a failed probe, as in http_2xx: urllib raises HTTPError on it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch(url: str) -> int:
    """GET url; the status, or an exception on any network, TLS or HTTP error."""
    opener = urllib.request.build_opener(
        NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener.open(req, timeout=TIMEOUT) as r:
        return r.status


def load_targets(path: Path = TARGETS) -> list[str]:
    targets = json.loads(path.read_text())
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 50
            or not all(isinstance(t, str) and t.startswith("https://") for t in targets)):
        raise ValueError("targets.json is not a list of 1 to 50 https:// URLs")
    return targets


def run_round(targets: list[str], fetch, ping, log, lag: str = "?") -> dict:
    """Probe every target at once, ping the result, return it."""
    def ok(url: str) -> bool:
        try:
            return 200 <= fetch(url) <= 299
        except Exception:  # DNS, connect, TLS, timeout, redirect, 4xx, 5xx
            return False

    with ThreadPoolExecutor(max_workers=len(targets)) as pool:
        results = list(pool.map(ok, targets))
    failed = [urllib.parse.urlsplit(t).hostname for t, good in zip(targets, results) if not good]
    down = len(failed) * 2 >= len(targets)
    state = "down" if down else "up"
    result = {"round": state, "failed": len(failed), "targets": len(targets)}
    log("info", "round", failed_hosts=failed, lag=lag, **result)
    ping(down, f"{state} {len(failed)}/{len(targets)} lag {lag}s")
    return result


def make_ping(url: str, opener=None, sleep=None):
    """POST the body to url, or url/fail when down; 3 attempts 2 s apart."""
    opener = opener or urllib.request.build_opener()
    sleep = sleep or time.sleep

    def ping(down: bool, body: str) -> None:
        target = url.rstrip("/") + ("/fail" if down else "")
        for attempt in range(1, PING_ATTEMPTS + 1):
            try:
                req = urllib.request.Request(target, data=body.encode(), method="POST",
                                             headers={"User-Agent": USER_AGENT})
                with opener.open(req, timeout=TIMEOUT):
                    return
            except Exception:
                if attempt == PING_ATTEMPTS:
                    raise
                sleep(PING_PAUSE)
    return ping


def lag_of(event) -> str:
    """Seconds since the scheduled time, or ? when the event has none."""
    try:
        scheduled = datetime.fromisoformat(event["scheduled"])
        if scheduled.tzinfo is None:
            raise ValueError
        return str(max(0, round((datetime.now(timezone.utc) - scheduled).total_seconds())))
    except Exception:
        return "?"


def handler(event, context):
    url = os.environ.get("PING_URL", "").strip()
    if not url:
        log("warning", "PING_URL empty, round not run")
        return {"round": None}
    try:
        targets = load_targets()
    except Exception as e:
        log("error", "targets.json invalid, round not run", error=type(e).__name__)
        return {"round": None}
    try:
        return run_round(targets, fetch, make_ping(url), log, lag_of(event or {}))
    except Exception as e:  # the ping failed after its retries
        log("warning", "ping failed, round not recorded", error=type(e).__name__)
        return {"round": None}
