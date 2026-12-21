"""Recreate, one at a time, the pods whose iSCSI mount died with the NAS.

A NAS outage longer than the iSCSI replacement_timeout shuts XFS down on
every volume with writes in flight; the session logs back in, the mount
stays dead, and a replacement pod on the same node reuses it (2026-12-13).
One run every 5 minutes: once the NAS has answered for NAS_SETTLE, a pod
whose container fails to stat its iSCSI mount with an I/O error, or whose
mount the node's Talos API lists with one, is deleted with its node
cordoned, so the replacement stages the volume afresh.
Runbook: docs/runbooks/iscsi-autorecover.md. `DRY_RUN=1` only reads.
"""
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

KUBE = os.environ.get("KUBE_API", "https://kubernetes.default.svc")
SA_DIR = os.environ.get("SA_DIR", "/var/run/secrets/kubernetes.io/serviceaccount")
PUSHGATEWAY = os.environ.get("PUSHGATEWAY", "http://pushgateway.backup-verify.svc:9091")
# Pods may not reach the NAS (95-nas-egress.yaml); the blackbox exporter may.
BLACKBOX = os.environ.get("BLACKBOX", "http://blackbox-exporter.monitoring.svc:9115")
NAS = os.environ.get("NAS", "192.168.1.228:3260")
TALOSCONFIG = os.environ.get("TALOSCONFIG", "/var/run/secrets/talos.dev/config")
STATE_NAMESPACE = os.environ.get("STATE_NAMESPACE", "system-upgrade")
STATE_NAME = "iscsi-autorecover-state"

ISCSI_DRIVER = "org.democratic-csi.iscsi"
KUBELET_PODS = "/var/lib/kubelet/pods"
CORDON_ANNOTATION = "homelab.lilalala.com/iscsi-autorecover-cordon"
# The sessions log back in within seconds of the NAS; 5 minutes up rides
# out a NAS that reboots twice.
NAS_SETTLE = 300
# A run starts no recreate after 10 minutes, so the last one ends within
# the CronJob's activeDeadlineSeconds (1500 s).
RUN_LIMIT = 600
# Cordoned until the replacement is placed elsewhere or the old pod's
# volumes left the node; a replacement was Ready within 2 minutes in the
# 2026-12-13 recovery, the slowest CNPG instance within 6.
MOVE_WAIT, READY_WAIT, POLL = 180, 600, 5
# Each workload needed one recreate in the incident; a third the same day is
# not a dead mount. 60 covers every iSCSI volume (41) once.
MAX_PER_WORKLOAD, MAX_TOTAL, WINDOW = 2, 60, 86400
KEEP_SECONDS = 2 * 86400
# A dead mount answers at once; a slow answer is not proof either way.
PROBE_TIMEOUT, PROBE_THREADS, REPROBE_GAP = 20, 4, 10
TIMEOUT = 5
# A transient read error gets RETRY_GETS more tries, 2, 4 then 8 s apart:
# a single retry did not ride out an API read timeout (#2595).
RETRY_GETS, RETRY_GAP = 3, 2
RETRYABLE = re.compile(r"HTTP (429|5\d\d)$|timed out")
EIO = "input/output error"
# The container runtime's message when a mount is dead (keycloak-db-1, 2026-12-13).
DEAD_STAT = re.compile(r'failed to stat "[^"]*/pods/(?P<uid>[0-9a-f-]+)/volumes/kubernetes\.io~csi/'
                       r'(?P<pv>[^/"]+)/mount": .*input/output error')
OWNERS = {"ReplicaSet", "StatefulSet", "Cluster"}
BLOCK_REASONS = ("nas-down", "nas-settling", "node-not-ready", "node-cordoned")


class Error(Exception):
    pass


# ---------------------------------------------------------------- pure logic

def node_view(node):
    """name, InternalIP, Ready, cordoned, cordoned by this job."""
    meta, spec, status = node.get("metadata") or {}, node.get("spec") or {}, node.get("status") or {}
    ready = [c for c in status.get("conditions") or [] if c.get("type") == "Ready"]
    ip = [a.get("address") for a in status.get("addresses") or [] if a.get("type") == "InternalIP"]
    if not ip:
        raise Error(f"node {meta.get('name')}: no InternalIP")
    return {
        "name": meta.get("name"),
        "ip": ip[0],
        "ready": bool(ready) and ready[0].get("status") == "True",
        "cordoned": bool(spec.get("unschedulable")),
        "ours": CORDON_ANNOTATION in (meta.get("annotations") or {}),
    }


def iscsi_claims(pvs):
    """(namespace, claim) -> (PV name, volume handle) for every bound iSCSI PV."""
    out = {}
    for pv in pvs:
        spec = pv.get("spec") or {}
        csi, ref = spec.get("csi") or {}, spec.get("claimRef") or {}
        if csi.get("driver") == ISCSI_DRIVER and ref.get("name"):
            out[(ref.get("namespace"), ref["name"])] = ((pv.get("metadata") or {}).get("name"),
                                                        csi.get("volumeHandle"))
    return out


def owner_of(pod):
    """(kind, name, uid) of the pod's controller, or None."""
    for ref in (pod.get("metadata") or {}).get("ownerReferences") or []:
        if ref.get("controller"):
            return ref.get("kind"), ref.get("name"), ref.get("uid")
    return None


def workload_of(pod):
    """The name the budget counts: a ReplicaSet's Deployment, else the owner."""
    owner = owner_of(pod)
    if not owner:
        return (pod.get("metadata") or {}).get("name")
    kind, name, _ = owner
    pth = ((pod.get("metadata") or {}).get("labels") or {}).get("pod-template-hash")
    if kind == "ReplicaSet" and pth and name.endswith("-" + pth):
        return name[:-len(pth) - 1]
    return name


def pod_mounts(pod, claims):
    """[(PV name, volume handle)] of the pod's iSCSI volumes."""
    ns = (pod.get("metadata") or {}).get("namespace")
    out = []
    for v in (pod.get("spec") or {}).get("volumes") or []:
        claim = (v.get("persistentVolumeClaim") or {}).get("claimName")
        if claim and (ns, claim) in claims:
            out.append(claims[(ns, claim)])
    return out


def dead_from_status(pod, iscsi_pvs):
    """The iSCSI PVs a container of the pod fails to stat with an I/O error."""
    uid = (pod.get("metadata") or {}).get("uid")
    status = pod.get("status") or {}
    dead = set()
    for c in (status.get("initContainerStatuses") or []) + (status.get("containerStatuses") or []):
        waiting = (c.get("state") or {}).get("waiting") or {}
        if waiting.get("reason") != "CreateContainerError":
            continue
        for m in DEAD_STAT.finditer(waiting.get("message") or ""):
            if m.group("uid") == uid and m.group("pv") in iscsi_pvs:
                dead.add(m.group("pv"))
    return dead


def mount_path(uid, pv):
    return f"{KUBELET_PODS}/{uid}/volumes/kubernetes.io~csi/{pv}/mount"


def probe_result(output, rc, timed_out=False):
    """dead: the node lists the mount with an I/O error; ok: it lists it, or
    there is no mount yet; unknown: anything else (timeout, API error)."""
    if timed_out:
        return "unknown"
    if EIO in output:
        return "dead"
    if rc == 0 or "no such file or directory" in output:
        return "ok"
    return "unknown"


def priority(item):
    """Keycloak first (every login), then monitoring (alerting), then the
    databases, then the rest by namespace and name."""
    if item["namespace"] == "keycloak":
        rank = 0
    elif item["namespace"] == "monitoring":
        rank = 1
    elif item["owner"] and item["owner"][0] == "Cluster":
        rank = 2
    else:
        rank = 3
    return rank, item["namespace"], item["pod"]


def recent(recreates, now, workload=None):
    return [r for r in recreates if now - r.get("at", 0) < WINDOW
            and (workload is None or r.get("workload") == workload)]


def decide(nodes, nas, state, dead, now):
    """What to do this run. `nas`: the NAS port answers. `state`:
    {"nas_up_since", "recreates"}. `dead`: items with namespace, pod,
    workload, owner, node. Returns blockers (reason, text), the own cordons
    to lift, the ordered actions, the gave-up items, the skipped items and
    the new nas_up_since."""
    since = state.get("nas_up_since") if nas else None
    if nas and since is None:
        since = now
    out = {"blockers": [], "uncordon": [n["name"] for n in nodes if n["ours"]],
           "actions": [], "gave_up": [], "skipped": [], "nas_up_since": since}
    if not nas:
        out["blockers"].append(("nas-down", f"NAS {NAS} does not answer"))
    elif now - since < NAS_SETTLE:
        out["blockers"].append(("nas-settling", f"NAS up for {now - since:.0f} s, acting at {NAS_SETTLE} s"))
    not_ready = [n["name"] for n in nodes if not n["ready"]]
    if not_ready:
        out["blockers"].append(("node-not-ready", f"nodes NotReady: {', '.join(not_ready)}"))
    cordoned = [n["name"] for n in nodes if n["cordoned"] and not n["ours"]]
    if cordoned:
        out["blockers"].append(("node-cordoned", f"nodes cordoned: {', '.join(cordoned)} (maintenance)"))
    if out["blockers"]:
        return out

    recreates = state.get("recreates") or []
    total = len(recent(recreates, now))
    planned = {}
    for item in sorted(dead, key=priority):
        owner = item["owner"]
        if owner and owner[0] == "Job":
            out["skipped"].append((item, "a Job's pod: the Job retries or fails"))
            continue
        if not owner or owner[0] not in OWNERS:
            out["gave_up"].append((item, "no-controller"))
            continue
        key = f"{item['namespace']}/{item['workload']}"
        if len(recent(recreates, now, key)) + planned.get(key, 0) >= MAX_PER_WORKLOAD or total >= MAX_TOTAL:
            out["gave_up"].append((item, "budget"))
            continue
        planned[key] = planned.get(key, 0) + 1
        total += 1
        out["actions"].append(item)
    return out


def metrics_text(now, nas, result, checked, dead, unknown, recreates):
    lines = [
        "# TYPE iscsi_autorecover_last_run_timestamp_seconds gauge",
        f"iscsi_autorecover_last_run_timestamp_seconds {now:.0f}",
        "# TYPE iscsi_autorecover_nas_up gauge", f"iscsi_autorecover_nas_up {int(nas)}",
        "# TYPE iscsi_autorecover_mounts_checked gauge", f"iscsi_autorecover_mounts_checked {checked}",
        "# TYPE iscsi_autorecover_mounts_unknown gauge", f"iscsi_autorecover_mounts_unknown {unknown}",
    ]
    # No figure while the NAS is down: every mount is, and HomelabNASDown pages.
    if nas:
        lines += ["# TYPE iscsi_autorecover_mounts_dead gauge", f"iscsi_autorecover_mounts_dead {dead}"]
    active = {reason for reason, _ in result["blockers"]}
    lines.append("# TYPE iscsi_autorecover_blocked gauge")
    lines += [f'iscsi_autorecover_blocked{{reason="{r}"}} {int(r in active)}' for r in BLOCK_REASONS]
    lines.append("# TYPE iscsi_autorecover_gave_up gauge")
    for item, reason in result["gave_up"]:
        lines.append(f'iscsi_autorecover_gave_up{{namespace="{item["namespace"]}",workload="{item["workload"]}",'
                     f'reason="{reason}"}} 1')
    lines += ["# TYPE iscsi_autorecover_recreates_24h gauge",
              f"iscsi_autorecover_recreates_24h {len(recent(recreates, now))}"]
    return "\n".join(lines) + "\n"


def event_text(item, result, when):
    """The Homelab / Automation timeline event of a recreate."""
    return ("# TYPE automation_event_timestamp_seconds gauge\n"
            f'automation_event_timestamp_seconds{{source="iscsi-autorecover",kind="pod-recreate",'
            f'app="{item["namespace"]}/{item["workload"]}",'
            f'what="{item["namespace"]}/{item["pod"]} recreated: iSCSI mount dead on {item["node"]}",'
            f'result="{result}",url="/d/homelab-nodes"}} {when:.0f}\n')


# ---------------------------------------------------------------------- I/O

def http_json(url, method="GET", body=None, token=True, raw=False, ctype="application/json"):
    headers = {"Accept": "application/json"}
    token_file = os.path.join(SA_DIR, "token")
    if token and os.path.exists(token_file):
        with open(token_file) as f:
            headers["Authorization"] = f"Bearer {f.read().strip()}"
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), ctype
    ctx = None
    if url.startswith("https://"):
        ctx = ssl.create_default_context(cafile=os.path.join(SA_DIR, "ca.crt"))
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        raise Error(f"{method} {url.split('?')[0]}: HTTP {e.code}")
    except OSError as e:
        raise Error(f"{method} {url.split('?')[0]}: {e}")
    return text if raw else json.loads(text)


def kube(path, method="GET", body=None, ctype="application/json"):
    for attempt in range(RETRY_GETS + 1):
        try:
            return http_json(KUBE + path, method, body, ctype=ctype)
        except Error as e:
            if method != "GET" or attempt == RETRY_GETS or not RETRYABLE.search(str(e)):
                raise
            time.sleep(RETRY_GAP * 2 ** attempt)


def nas_up():
    try:
        text = http_json(f"{BLACKBOX}/probe?module=tcp_connect&target={NAS}", token=False, raw=True)
    except Error as e:
        print(f"WARNING NAS probe: {e}", flush=True)
        return False
    return re.search(r"^probe_success 1$", text, re.M) is not None


def talos_ls(ip, path):
    try:
        p = subprocess.run(["talosctl", "-n", ip, "ls", path], capture_output=True, text=True,
                           timeout=PROBE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return probe_result("", 1, timed_out=True)
    except OSError as e:
        print(f"WARNING talosctl: {e}", flush=True)
        return "unknown"
    return probe_result(p.stdout + p.stderr, p.returncode)


def probe(pairs):
    """[(ip, path)] -> [result], PROBE_THREADS at a time."""
    if not pairs:
        return []
    if not os.path.exists(TALOSCONFIG):
        print(f"WARNING no Talos credentials at {TALOSCONFIG}: mount probe off", flush=True)
        return ["unknown"] * len(pairs)
    with ThreadPoolExecutor(PROBE_THREADS) as pool:
        return list(pool.map(lambda p: talos_ls(*p), pairs))


def read_state(dry):
    try:
        cm = kube(f"/api/v1/namespaces/{STATE_NAMESPACE}/configmaps/{STATE_NAME}")
    except Error as e:
        # Argo CD creates it; a dry run before the first sync reads none.
        if not (dry and "HTTP 404" in str(e)):
            raise
        print(f"dry run: no ConfigMap {STATE_NAME} yet", flush=True)
        return {}, {"nas_up_since": None, "recreates": []}
    try:
        state = json.loads((cm.get("data") or {}).get("state", "{}"))
    except ValueError:
        raise Error(f"ConfigMap {STATE_NAME}: state is not JSON")
    if not isinstance(state, dict):
        raise Error(f"ConfigMap {STATE_NAME}: state is not an object")
    since = state.get("nas_up_since")
    recreates = [r for r in state.get("recreates") or []
                 if isinstance(r, dict) and isinstance(r.get("at"), (int, float))]
    return cm, {"nas_up_since": since if isinstance(since, (int, float)) else None, "recreates": recreates}


def write_state(cm, state, now):
    """Optimistic: the PUT carries the resourceVersion read, so a concurrent
    writer makes it fail (HTTP 409) and this run stops before acting."""
    keep = dict(state, recreates=[r for r in state["recreates"] if now - r["at"] < KEEP_SECONDS])
    meta = {k: v for k, v in (cm.get("metadata") or {}).items() if k != "managedFields"}
    cm = dict(cm, metadata=meta, data={"state": json.dumps(keep, sort_keys=True)})
    return kube(f"/api/v1/namespaces/{STATE_NAMESPACE}/configmaps/{STATE_NAME}", "PUT", cm)


def push(method, group, text):
    if not PUSHGATEWAY:
        return True
    req = urllib.request.Request(f"{PUSHGATEWAY}/metrics/job/{group}", data=text.encode(), method=method,
                                 headers={"Content-Type": "text/plain; version=0.0.4"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            if 200 <= r.status < 300:
                return True
            why = f"HTTP {r.status}"
    except OSError as e:
        why = str(e)
    print(f"WARNING push {group}: {why}", flush=True)
    return False


def set_cordon(node, pod=None):
    """Cordon with the annotation naming the pod, or lift both."""
    if pod:
        body = {"metadata": {"annotations": {CORDON_ANNOTATION: pod}}, "spec": {"unschedulable": True}}
    else:
        body = {"metadata": {"annotations": {CORDON_ANNOTATION: None}}, "spec": {"unschedulable": None}}
    kube(f"/api/v1/nodes/{node}", "PATCH", body, ctype="application/merge-patch+json")


def siblings(item):
    """Pods of the item's controller other than the one being recreated."""
    pods = kube(f"/api/v1/namespaces/{item['namespace']}/pods").get("items") or []
    return [p for p in pods if (owner_of(p) or (None, None, None))[2] == item["owner"][2]
            and (p.get("metadata") or {}).get("uid") != item["uid"]]


def ready(pod):
    return any(c.get("type") == "Ready" and c.get("status") == "True"
               for c in (pod.get("status") or {}).get("conditions") or [])


def moved(item):
    """The replacement is placed on another node, or the old pod is gone and
    its volumes have left its node (a replacement pinned to it stages anew)."""
    if any((p.get("spec") or {}).get("nodeName") not in (None, item["node"]) for p in siblings(item)):
        return True
    try:
        kube(f"/api/v1/namespaces/{item['namespace']}/pods/{item['pod']}")
        return False
    except Error as e:
        if "HTTP 404" not in str(e):
            raise
    in_use = (kube(f"/api/v1/nodes/{item['node']}").get("status") or {}).get("volumesInUse") or []
    return not any(v.endswith("^" + h) for v in in_use for h in item["handles"])


def recreate(item):
    """Cordon, delete with the pod's UID as precondition, uncordon once
    moved (MOVE_WAIT at most, and always), wait READY_WAIT for a Ready
    replacement. Returns ok, gone (already replaced) or not-ready."""
    set_cordon(item["node"], item["pod"])
    try:
        try:
            kube(f"/api/v1/namespaces/{item['namespace']}/pods/{item['pod']}", "DELETE",
                 {"kind": "DeleteOptions", "apiVersion": "v1", "preconditions": {"uid": item["uid"]}})
        except Error as e:
            if "HTTP 404" in str(e) or "HTTP 409" in str(e):
                return "gone"
            raise
        print(f"  deleted {item['namespace']}/{item['pod']}", flush=True)
        deadline = time.time() + MOVE_WAIT
        while time.time() < deadline and not moved(item):
            time.sleep(POLL)
    finally:
        set_cordon(item["node"])
        print(f"  {item['node']} uncordoned", flush=True)
    deadline = time.time() + READY_WAIT
    while time.time() < deadline:
        if any(ready(p) for p in siblings(item)):
            return "ok"
        time.sleep(POLL)
    return "not-ready"


def gather():
    """Nodes, the NAS, and every scheduled pod with its iSCSI mounts and
    which of them are dead. Returns nodes, nas, items, checked, unknown."""
    nodes = [node_view(n) for n in kube("/api/v1/nodes").get("items") or []]
    nas = nas_up()
    claims = iscsi_claims(kube("/api/v1/persistentvolumes").get("items") or [])
    ips = {n["name"]: n["ip"] for n in nodes}
    pods = []
    for p in kube("/api/v1/pods").get("items") or []:
        meta, spec = p.get("metadata") or {}, p.get("spec") or {}
        if (meta.get("deletionTimestamp") or spec.get("nodeName") not in ips
                or (p.get("status") or {}).get("phase") not in ("Pending", "Running")):
            continue
        mounts = pod_mounts(p, claims)
        if mounts:
            pods.append((p, mounts))
    checked = sum(len(m) for _, m in pods)
    if not nas:
        return nodes, nas, [], checked, 0

    dead, todo = {}, []
    for p, mounts in pods:
        uid = p["metadata"]["uid"]
        dead[uid] = dead_from_status(p, {pv for pv, _ in mounts})
        todo += [(p, pv) for pv, _ in mounts if pv not in dead[uid]]
    results = probe([(ips[p["spec"]["nodeName"]], mount_path(p["metadata"]["uid"], pv)) for p, pv in todo])
    again = [(p, pv) for (p, pv), r in zip(todo, results) if r == "dead"]
    if again:
        # Once more: a mount being set up or torn down can fail one listing.
        time.sleep(REPROBE_GAP)
        for (p, pv), r in zip(again, probe([(ips[p["spec"]["nodeName"]], mount_path(p["metadata"]["uid"], pv))
                                            for p, pv in again])):
            if r == "dead":
                dead[p["metadata"]["uid"]].add(pv)
    unknown = sum(1 for r in results if r == "unknown")

    items = []
    for p, mounts in pods:
        meta = p["metadata"]
        if dead[meta["uid"]]:
            items.append({"namespace": meta["namespace"], "pod": meta["name"], "uid": meta["uid"],
                          "node": p["spec"]["nodeName"], "owner": owner_of(p), "workload": workload_of(p),
                          "pvs": sorted(dead[meta["uid"]]), "handles": [h for _, h in mounts]})
    return nodes, nas, items, checked, unknown


def main():
    dry = os.environ.get("DRY_RUN", "0")
    if dry not in ("0", "1"):
        print("ERROR DRY_RUN must be 0 or 1")
        return 2
    dry = dry == "1"
    start = time.time()
    try:
        cm, state = read_state(dry)
        nodes, nas, items, checked, unknown = gather()
    except Error as e:
        print(f"ERROR {e}", flush=True)
        return 1
    now = time.time()
    result = decide(nodes, nas, state, items, now)
    dead_count = sum(len(i["pvs"]) for i in items)

    print(f"NAS {NAS} {'up' if nas else 'DOWN'}; nodes "
          + ", ".join(f"{n['name']} {'Ready' if n['ready'] else 'NotReady'}"
                      f"{' cordoned' + (' (ours)' if n['ours'] else '') if n['cordoned'] else ''}" for n in nodes),
          flush=True)
    print(f"mounts checked {checked}, dead {dead_count if nas else 'not probed'}, unknown {unknown}; "
          f"recreates 24 h {len(recent(state['recreates'], now))}/{MAX_TOTAL}", flush=True)
    for i in items:
        print(f"dead: {i['namespace']}/{i['pod']} on {i['node']} ({', '.join(i['pvs'])})", flush=True)
    for _, text in result["blockers"]:
        print(f"blocked: {text}", flush=True)
    for i, why in result["skipped"]:
        print(f"skipped: {i['namespace']}/{i['pod']}: {why}", flush=True)
    for i, reason in result["gave_up"]:
        print(f"gave up: {i['namespace']}/{i['pod']}: {reason}", flush=True)
    print("decision: " + (", ".join(f"recreate {i['namespace']}/{i['pod']}" for i in result["actions"])
                          or "nothing to do"), flush=True)
    if dry:
        for name in result["uncordon"]:
            print(f"dry run: would uncordon {name}", flush=True)
        return 0

    code, events = 0, []
    try:
        if result["nas_up_since"] != state["nas_up_since"]:
            state["nas_up_since"] = result["nas_up_since"]
            cm = write_state(cm, state, now)
        for name in result["uncordon"]:
            set_cordon(name)
            print(f"{name}: own cordon from an earlier run lifted", flush=True)
        for item in result["actions"]:
            if time.time() - start > RUN_LIMIT:
                print(f"run limit reached: {item['namespace']}/{item['pod']} waits for the next run", flush=True)
                break
            views = [node_view(n) for n in kube("/api/v1/nodes").get("items") or []]
            if any(not v["ready"] or v["cordoned"] for v in views):
                print("a node is NotReady or cordoned: stopping", flush=True)
                break
            record = {"workload": f"{item['namespace']}/{item['workload']}", "pod": item["pod"],
                      "node": item["node"], "at": time.time()}
            state["recreates"].append(record)
            cm = write_state(cm, state, time.time())
            print(f"recreating {item['namespace']}/{item['pod']} on {item['node']}", flush=True)
            outcome = recreate(item)
            print(f"  {outcome}", flush=True)
            if outcome == "gone":
                # Already replaced: not a recreate, the budget gets it back.
                state["recreates"].remove(record)
            else:
                record["result"] = outcome
                events.append((item, "ok" if outcome == "ok" else "failed", record["at"]))
            cm = write_state(cm, state, time.time())
    except Error as e:
        print(f"ERROR {e}", flush=True)
        code = 1

    for item, res, when in events:
        if not push("PUT", f"iscsi-autorecover-event/namespace/{item['namespace']}/workload/{item['workload']}",
                    event_text(item, res, when)):
            code = 1
    text = metrics_text(now, nas, result, checked, dead_count, unknown, state["recreates"])
    if not push("PUT", "iscsi-autorecover", text):
        code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
