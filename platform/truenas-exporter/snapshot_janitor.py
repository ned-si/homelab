"""nas-snapshot-janitor: destroys the pre-change ZFS snapshots on the NAS once
they are older than MAX_AGE_HOURS, and only while every backup is fresh.
Policy: docs/backups.md, "Pre-change snapshots"; why: docs/decisions.md.

A managed snapshot is named `pre-<topic>-<yyyymmdd>` (NAME_RULE). Its age
comes from the ZFS `creation` property, never from the date in the name. The
janitor never touches: anything outside SNAPSHOT_ROOT (always in pool
`homelab`), a name outside the rule, TrueNAS's own `update--*` snapshots, a
snapshot with a hold or a clone, a dataset or a zvol. The only write is a
non-recursive DELETE of one `<dataset>@<name>`.

Before any delete, Prometheus `slo:backup_fresh` must have a `restic` and a
`cnpg` series and every series at 1; otherwise nothing is deleted. Each run
pushes its figures to the Pushgateway, and a run that destroyed something
pushes an automation event.

Standard library only. JSON log lines on stdout, snapshot names and figures
only.

Environment:
  TRUENAS_URL     base URL, e.g. https://192.168.1.228
  TRUENAS_CONFIG  democratic-csi driver config file; its httpConnection.apiKey
                  is the API key
  TRUENAS_CA      PEM file of the CA that signed the NAS certificate
  SNAPSHOT_ROOT   dataset whose snapshots are managed (default `homelab`)
  MAX_AGE_HOURS   age limit, a positive number of hours (default 336, 14 days)
  PROM_URL        Prometheus base URL
  PUSHGATEWAY     Pushgateway base URL

Exit: 0 done, nothing to do, or blocked by stale backups; 1 bad environment
(before any call), an API error, a Prometheus error, an unexpected answer, a
refused delete or a failed push.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# One DELETE of a large snapshot can take a while on a busy pool.
TIMEOUT = 30
PROM_TIMEOUT = 10
NAME_RULE = re.compile(r"^pre-[a-z0-9]+(-[a-z0-9]+)*-[0-9]{8}$")
ROOT_RULE = re.compile(r"^homelab(/[A-Za-z0-9._-]+)*$")
CLASSES = ("fresh", "expired", "held", "cloned", "unmanaged")
FRESH_QUERY = "slo:backup_fresh"
GIB = 1024 ** 3


def log(level: str, msg: str, **fields) -> None:
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "level": level, "msg": msg}
    rec.update(fields)
    print(json.dumps(rec, sort_keys=True), flush=True)


def read_api_key(path: str) -> str:
    """The apiKey value of the driver config, without a YAML parser."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            m = re.match(r"^\s*apiKey:\s*(\S+)\s*$", line)
            if m:
                return m.group(1).strip("'\"")
    raise ValueError(f"no apiKey in {path}")


def parse_root(value: str) -> str:
    if not ROOT_RULE.match(value or ""):
        raise ValueError(f"SNAPSHOT_ROOT must be pool homelab or a dataset in it: {value!r}")
    return value


def parse_max_age(value: str) -> float:
    """MAX_AGE_HOURS in seconds."""
    try:
        hours = float(value)
    except (TypeError, ValueError) as e:
        raise ValueError(f"MAX_AGE_HOURS is not a number: {value!r}") from e
    if not hours > 0 or hours == float("inf"):
        raise ValueError(f"MAX_AGE_HOURS must be positive: {value!r}")
    return hours * 3600


def prop(snap: dict, key: str, field: str = "value") -> str:
    try:
        value = snap["properties"][key][field]
    except (KeyError, TypeError) as e:
        raise ValueError(f"{snap.get('name')!r} has no {key}") from e
    if value is None or value == "":
        raise ValueError(f"{snap.get('name')!r} has no {key}")
    return str(value)


def in_root(dataset: str, root: str) -> bool:
    return dataset == root or dataset.startswith(root + "/")


def classify(snapshots: list, root: str, now: float, max_age: float):
    """The delete candidates (deepest dataset first, then name) and the count
    per class. Snapshots outside `root` and `update--*` ones are not counted.
    `fresh`: managed and within the limit; past the limit: `held` (a hold),
    `cloned` (a clone), `expired` (a candidate) or `unmanaged` (outside the
    name rule). An age equal to the limit is fresh."""
    counts = dict.fromkeys(CLASSES, 0)
    candidates = []
    for s in snapshots:
        name = s.get("name") or ""
        dataset, sep, snap_name = name.partition("@")
        if not sep or not dataset or not snap_name:
            raise ValueError(f"not a snapshot name: {name!r}")
        if s.get("dataset") != dataset:
            raise ValueError(f"{name!r} has dataset {s.get('dataset')!r}")
        if not in_root(dataset, root) or snap_name.startswith("update--"):
            continue
        age = now - int(prop(s, "creation", "rawvalue"))
        managed = bool(NAME_RULE.match(snap_name))
        if age <= max_age:
            if managed:
                counts["fresh"] += 1
            continue
        if not managed:
            counts["unmanaged"] += 1
        elif int(prop(s, "userrefs")) > 0:
            counts["held"] += 1
        elif int(prop(s, "numclones")) > 0:
            counts["cloned"] += 1
        else:
            counts["expired"] += 1
            candidates.append(s)
    candidates.sort(key=lambda s: (-s["dataset"].count("/"), s["name"]))
    return candidates, counts


def gate(answer) -> tuple[bool, list[str]]:
    """(fresh, stale series) from the Prometheus answer to slo:backup_fresh.
    Fresh needs a restic and a cnpg series and every series at 1. Raises on a
    malformed answer."""
    if not isinstance(answer, dict) or answer.get("status") != "success":
        raise ValueError("prometheus query failed")
    data = answer.get("data") or {}
    if data.get("resultType") != "vector" or not isinstance(data.get("result"), list):
        raise ValueError("prometheus answer is not a vector")
    kinds, stale = set(), []
    for series in data["result"]:
        metric, value = series["metric"], float(series["value"][1])
        kinds.add(metric.get("kind", ""))
        if value != 1:
            stale.append("/".join(metric.get(k, "") for k in ("kind", "namespace", "target")))
    stale += [f"no {k} series" for k in ("restic", "cnpg") if k not in kinds]
    return not stale, stale


def iso(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def metrics_text(now: float, counts: dict, deleted: int, deleted_bytes: int, blocked: bool) -> str:
    lines = [
        "# TYPE nas_snapshot_janitor_last_run_timestamp_seconds gauge",
        f"nas_snapshot_janitor_last_run_timestamp_seconds {now:.0f}",
        "# TYPE nas_snapshot_janitor_snapshots gauge",
    ]
    lines += [f'nas_snapshot_janitor_snapshots{{class="{c}"}} {counts[c]}' for c in CLASSES]
    lines += [
        "# TYPE nas_snapshot_janitor_deleted gauge", f"nas_snapshot_janitor_deleted {deleted}",
        "# TYPE nas_snapshot_janitor_deleted_bytes gauge", f"nas_snapshot_janitor_deleted_bytes {deleted_bytes}",
        "# TYPE nas_snapshot_janitor_blocked gauge", f"nas_snapshot_janitor_blocked {int(blocked)}",
    ]
    return "\n".join(lines) + "\n"


def event_text(names: list[str], deleted_bytes: int, result: str, when: float) -> str:
    """The Homelab / Automation timeline event of a run that destroyed something."""
    what = f"{len(names)} expired snapshots destroyed: {', '.join(names[:3])}"
    if len(names) > 3:
        what += f" +{len(names) - 3}"
    what += f", {deleted_bytes / GIB:.1f} GiB"
    return ("# TYPE automation_event_timestamp_seconds gauge\n"
            f'automation_event_timestamp_seconds{{source="nas-snapshot-janitor",kind="snapshot-expiry",app="nas",'
            f'what="{label(what)}",result="{result}",url="/d/homelab-storage"}} {when:.0f}\n')


class Api:
    def __init__(self, url: str, config: str, cafile: str | None = None) -> None:
        self.url, self.config = url.rstrip("/"), config
        # Verified against the NAS's own CA (TRUENAS_CA), as in the exporter.
        self.ctx = ssl.create_default_context(cafile=cafile)

    def __call__(self, method: str, path: str, body=None):
        req = urllib.request.Request(
            f"{self.url}/api/v2.0/{path}",
            data=None if body is None else json.dumps(body).encode(),
            method=method,
            headers={"Authorization": f"Bearer {read_api_key(self.config)}",
                     "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=self.ctx) as r:
            return json.load(r)


def prom_query(base: str, query: str):
    url = f"{base.rstrip('/')}/api/v1/query?{urllib.parse.urlencode({'query': query})}"
    with urllib.request.urlopen(url, timeout=PROM_TIMEOUT) as r:
        return json.load(r)


def push_metrics(base: str, group: str, text: str) -> None:
    """PUT replaces the group, so a figure from an earlier run never lingers."""
    req = urllib.request.Request(f"{base.rstrip('/')}/metrics/job/{group}", data=text.encode(), method="PUT",
                                 headers={"Content-Type": "text/plain; version=0.0.4"})
    with urllib.request.urlopen(req, timeout=PROM_TIMEOUT) as r:
        if not 200 <= r.status < 300:
            raise OSError(f"HTTP {r.status}")


def destroy(api, candidates: list) -> tuple[list[str], int, bool]:
    """Destroys the candidates in order; stops at the first answer other than
    `true`. Returns the names destroyed, their `used` bytes and whether all
    went through."""
    names, freed = [], 0
    for s in candidates:
        name, used = s["name"], int(prop(s, "used", "rawvalue"))
        log("info", "destroy", snapshot=name, guid=prop(s, "guid"), createtxg=str(s.get("createtxg", "")),
            creation=iso(int(prop(s, "creation", "rawvalue"))), used=used)
        path = f"pool/snapshot/id/{urllib.parse.quote(name, safe='')}"
        try:
            answer = api("DELETE", path, {"recursive": False, "defer": False})
        except urllib.error.HTTPError as e:
            log("error", "api key rejected" if e.code == 401 else "delete refused", snapshot=name, status=e.code)
            return names, freed, False
        except Exception as e:  # noqa: BLE001 -- logged, the run exits 1
            log("error", "delete refused", snapshot=name, error=type(e).__name__, detail=str(e)[:200])
            return names, freed, False
        if answer is not True:
            log("error", "delete refused", snapshot=name, answer=str(answer)[:200])
            return names, freed, False
        names.append(name)
        freed += used
    return names, freed, True


def run(env: dict, api, query=prom_query, push=push_metrics, now: float | None = None) -> int:
    try:
        root = parse_root(env.get("SNAPSHOT_ROOT", "homelab"))
        max_age = parse_max_age(env.get("MAX_AGE_HOURS", "336"))
    except ValueError as e:
        log("error", "bad environment", detail=str(e))
        return 1
    prom = env.get("PROM_URL", "http://kube-prometheus-stack-prometheus.monitoring.svc:9090")
    gateway = env.get("PUSHGATEWAY", "http://pushgateway.backup-verify.svc:9091")
    now = time.time() if now is None else now
    pool = root.split("/")[0]
    path = f"pool/snapshot?pool={pool}&limit=0"
    try:
        snapshots = api("GET", path)
        if not isinstance(snapshots, list):
            raise ValueError("snapshot list is not a list")
        candidates, counts = classify(snapshots, root, now, max_age)
    except urllib.error.HTTPError as e:
        log("error", "api key rejected" if e.code == 401 else "api call failed", path=path, status=e.code)
        return 1
    except ValueError as e:
        log("error", "unexpected answer", path=path, detail=str(e)[:200])
        return 1
    except Exception as e:  # noqa: BLE001 -- the Job fails, KubeJobFailed shows it
        log("error", "api call failed", path=path, error=type(e).__name__, detail=str(e)[:200])
        return 1

    code, blocked, names, freed = 0, False, [], 0
    if candidates:
        try:
            fresh, stale = gate(query(prom, FRESH_QUERY))
        except Exception as e:  # noqa: BLE001 -- no answer, no delete
            log("error", "prometheus query failed", error=type(e).__name__, detail=str(e)[:200])
            fresh, stale, code = False, [], 1
        if code == 0 and not fresh:
            # The stale backup pages on its own (BackupNotFresh, CNPGBaseBackupTooOld).
            log("warning", "backups not fresh, nothing deleted", stale=stale)
            blocked = True
        if fresh:
            names, freed, ok = destroy(api, candidates)
            if not ok:
                code = 1
            counts["expired"] -= len(names)

    try:
        if names:
            push(gateway, "nas-snapshot-janitor-event", event_text(names, freed, "ok" if code == 0 else "failed", now))
        push(gateway, "nas-snapshot-janitor", metrics_text(now, counts, len(names), freed, blocked))
    except Exception as e:  # noqa: BLE001 -- the alerts read these figures
        log("error", "push failed", error=type(e).__name__, detail=str(e)[:200])
        code = 1
    log("info" if code == 0 else "error", "done", root=root, deleted=len(names), deleted_bytes=freed,
        blocked=blocked, **counts)
    return code


def main() -> int:
    env = dict(os.environ)
    return run(env, Api(env.get("TRUENAS_URL", ""), env.get("TRUENAS_CONFIG", ""), env.get("TRUENAS_CA") or None))


if __name__ == "__main__":
    sys.exit(main())
