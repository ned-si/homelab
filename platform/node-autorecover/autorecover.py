"""Power-cycle the one node whose network died, through the Turing Pi 2 BMC.

An RK1 whose rk_gmac NIC freezes keeps its kernel running, so Talos's panic
reboot never fires; a power cycle of its slot brings it back within 3
minutes (2026-12-06, 12-10, 12-11). One run every 2 minutes: a node NotReady
for DOWN_SECONDS that answers neither its Talos API nor its kubelet from
here gets its slot switched off and on, unless a guard in `decide` says no.
Runbook: docs/runbooks/node-autorecover.md. `DRY_RUN=1` only reads.
"""
import calendar
import hashlib
import http.client
import json
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

KUBE = os.environ.get("KUBE_API", "https://kubernetes.default.svc")
SA_DIR = os.environ.get("SA_DIR", "/var/run/secrets/kubernetes.io/serviceaccount")
# Each control plane's own API server, which reads its local etcd member.
APISERVER = os.environ.get("APISERVER_URL", "https://{ip}:6443")
ALERTMANAGER = os.environ.get("ALERTMANAGER", "http://kube-prometheus-stack-alertmanager.monitoring.svc:9093")
PUSHGATEWAY = os.environ.get("PUSHGATEWAY", "http://pushgateway.backup-verify.svc:9091")
BMC_HOST = os.environ.get("BMC_HOST", "192.168.1.194")
BMC_FINGERPRINT = os.environ.get("BMC_FINGERPRINT", "").replace(":", "").lower()
BMC_DIR = os.environ.get("BMC_DIR", "/var/run/secrets/bmc")
ROUTER = os.environ.get("ROUTER", "192.168.1.1:53")
SLOTS = os.environ.get("SLOTS", "homelab-cp-1=1,homelab-cp-2=2,homelab-cp-3=3,homelab-w-1=4")
STATE_NAMESPACE = os.environ.get("STATE_NAMESPACE", "system-upgrade")
STATE_NAME = "node-autorecover-state"

# Planned reboots kept nodes NotReady for 6 minutes at most (tuppr,
# 2026-11-24 and 2026-12-09); a frozen NIC stays down until power-cycled.
DOWN_SECONDS = 600
# A power-cycled node was Ready within 3 minutes each time.
RECOVER_SECONDS = 600
# Each incident needed one cycle; a third the same day is not a NIC freeze.
MAX_CYCLES, CYCLE_WINDOW = 2, 86400
OFF_SECONDS = 10  # docs/runbooks/node-power-cycle.md
KEEP_SECONDS = 7 * 86400
PROBE_PORTS = (50000, 10250)  # apid, kubelet
PROBE_ROUNDS, PROBE_GAP, PROBE_TIMEOUT = 3, 5, 3
# A run stays well under the CronJob's activeDeadlineSeconds (110 s).
TIMEOUT, BMC_TIMEOUT = 5, 10
# An API server answers 429 while it re-initialises a CRD's storage and
# times out under a slow etcd (cp-3, 2026-12-13): a GET gets one more try.
# Errno -3 is EAI_AGAIN, a DNS lookup that timed out (2026-12-24 23:32Z).
# The pushes and the etcd reads get the same try: a busy cp-2 timed out
# both (2026-12-25 14:14Z), failing the run and reading etcd as down.
RETRY_GETS, RETRY_GAP = 1, 2
RETRYABLE = re.compile(r"HTTP (429|5\d\d)$|timed out|\[Errno -3\]")
# tuppr phases in which it touches no node. In HealthChecking it waits for
# every node Ready, so it cannot move on while a frozen node is down.
IDLE_PHASES = ("Completed", "Pending", "HealthChecking", "MaintenanceWindow")
TUPPR = ("talosupgrades", "kubernetesupgrades")
CONTROL_PLANE = "node-role.kubernetes.io/control-plane"


class Error(Exception):
    pass


# ---------------------------------------------------------------- pure logic

def parse_slots(text):
    slots = {}
    for part in text.split(","):
        name, _, slot = part.strip().partition("=")
        if not name or not slot.isdigit() or not 1 <= int(slot) <= 4:
            raise Error(f"SLOTS: bad entry {part!r}")
        slots[name] = int(slot)
    return slots


def parse_time(s):
    return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))


def node_view(node):
    """name, InternalIP, Ready, since (last Ready transition), cordoned, control plane."""
    meta, spec, status = node.get("metadata") or {}, node.get("spec") or {}, node.get("status") or {}
    ready = [c for c in status.get("conditions") or [] if c.get("type") == "Ready"]
    ip = [a.get("address") for a in status.get("addresses") or [] if a.get("type") == "InternalIP"]
    if not ready or not ip:
        raise Error(f"node {meta.get('name')}: no Ready condition or InternalIP")
    return {
        "name": meta.get("name"),
        "ip": ip[0],
        "ready": ready[0].get("status") == "True",
        "since": parse_time(ready[0]["lastTransitionTime"]),
        "cordoned": bool(spec.get("unschedulable")),
        "control_plane": CONTROL_PLANE in (meta.get("labels") or {}),
    }


def tuppr_busy(items):
    """The upgrades in a phase that may reboot a node; no status counts as busy."""
    return [f"{i.get('kind')}/{(i.get('metadata') or {}).get('name')}: {(i.get('status') or {}).get('phase')}"
            for i in items if (i.get("status") or {}).get("phase") not in IDLE_PHASES]


def matcher_ok(m, labels):
    value = labels.get(m.get("name"), "")
    if m.get("isRegex"):
        hit = re.fullmatch(m.get("value", ""), value) is not None
    else:
        hit = value == m.get("value")
    return hit if m.get("isEqual", True) else not hit


def silenced(silences, node):
    """Whether an active silence would mute HomelabNodeDown for the node: the
    `node/<node>` and `cluster` targets of scripts/maintenance-silence.sh."""
    labels = {"alertname": "HomelabNodeDown", "node": node, "severity": "critical", "action": "human"}
    return any((s.get("status") or {}).get("state") == "active"
               and all(matcher_ok(m, labels) for m in s.get("matchers") or [])
               for s in silences)


def parse_power(body):
    """{slot: on} from the BMC's `opt=get&type=power` answer."""
    try:
        result = body["response"][0]["result"][0]
        return {int(k[4:]): str(v) == "1" for k, v in result.items() if re.fullmatch(r"node[1-4]", k)}
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        raise Error("BMC: unexpected power status answer")


def open_cycle(cycles, node):
    """The node's last cycle while it has not been seen Ready since, or None."""
    mine = [c for c in cycles if c.get("node") == node]
    last = max(mine, key=lambda c: c.get("at", 0), default=None)
    return last if last and not last.get("recovered_at") else None


def recent(cycles, node, now):
    return [c for c in cycles if c.get("node") == node and now - c.get("at", 0) < CYCLE_WINDOW]


def decide(views, reach, power, checks, cycles, now):
    """What to do this run. `checks`: router, bmc (bools), busy (list),
    silenced (set of names), etcd (name -> its API server reads etcd).
    Returns {"action": None | ("cycle"|"power-on", node), "why": str,
    "nodes": {name: {"state", "handling", "gave_up"}}}."""
    nodes = {v["name"]: {"state": "ok", "handling": 0, "gave_up": ""} for v in views}
    unreachable = [v["name"] for v in views if not reach.get(v["name"])]
    not_ready = [v["name"] for v in views if not v["ready"]]

    # A power-off whose power-on was not confirmed: switch the slot back on first.
    for c in cycles:
        if c.get("phase") == "off" and c.get("node") in nodes:
            n = nodes[c["node"]]
            n["state"], n["handling"] = "power-on pending", 1
            if now - c["at"] >= RECOVER_SECONDS:
                n["gave_up"], n["handling"] = "power-on-failed", 0
            if checks["bmc"]:
                return {"action": ("power-on", c["node"]), "why": f"{c['node']}: power-on not confirmed", "nodes": nodes}
            return {"action": None, "why": "BMC unreachable: cannot finish the power-on", "nodes": nodes}

    blockers = []
    if not checks["router"]:
        blockers.append("the router does not answer from here")
    if not checks["bmc"]:
        blockers.append("the BMC does not answer from here")
    if len(unreachable) > 1:
        blockers.append(f"{len(unreachable)} nodes unreachable ({', '.join(unreachable)}): switch or power, not one NIC")
    if len(not_ready) > 1:
        blockers.append(f"{len(not_ready)} nodes NotReady ({', '.join(not_ready)})")
    if checks["busy"]:
        blockers.append("tuppr upgrade running: " + "; ".join(checks["busy"]))

    for v in views:
        c = open_cycle(cycles, v["name"])
        if not c:
            continue
        n = nodes[v["name"]]
        if v["ready"]:
            n["state"] = "back after power-cycle"
        elif now - c["at"] < RECOVER_SECONDS:
            n["state"], n["handling"] = f"power-cycled {now - c['at']:.0f} s ago, waiting", 1
            blockers.append(f"waiting for {v['name']} to come back")
        else:
            n["state"], n["gave_up"] = "not back after power-cycle", "not-recovered"
            blockers.append(f"{v['name']} did not come back after its power-cycle")

    action, why = None, "all nodes healthy"
    for v in views:
        name, n = v["name"], nodes[v["name"]]
        if n["state"] != "ok":
            continue
        if v["ready"]:
            if not reach.get(name):
                n["state"] = "Ready but unreachable from here"
            continue
        if reach.get(name):
            n["state"] = "NotReady, answers on the network: not a NIC freeze"
            continue
        down_for = now - v["since"]
        n["state"] = f"NotReady and unreachable for {down_for:.0f} s"
        guards = list(blockers)
        if v["cordoned"]:
            guards.append("cordoned")
        if name in checks["silenced"]:
            guards.append("silenced (maintenance)")
        if power.get(name) is not True:
            guards.append("BMC slot not powered on")
        if v["control_plane"]:
            others = [o for o in views if o["control_plane"] and o["name"] != name]
            if not others or not all(o["ready"] and reach.get(o["name"]) and checks["etcd"].get(o["name"])
                                     for o in others):
                guards.append("etcd would lose quorum without it")
        if guards:
            why = f"{name}: not acting: " + "; ".join(guards)
            continue
        if len(recent(cycles, name, now)) >= MAX_CYCLES:
            n["gave_up"] = "budget"
            why = f"{name}: not acting: {MAX_CYCLES} power-cycles in 24 h already"
            continue
        n["handling"] = 1
        if down_for < DOWN_SECONDS:
            why = f"{name}: down {down_for:.0f} s, acting at {DOWN_SECONDS} s"
            continue
        action, why = ("cycle", name), f"{name}: NotReady and unreachable for {down_for:.0f} s"
    if action is None and blockers and why == "all nodes healthy":
        why = "; ".join(blockers)
    return {"action": action, "why": why, "nodes": nodes}


def metrics_text(now, checks, result, cycles, slots, views, reach):
    lines = [
        "# TYPE node_autorecover_last_run_timestamp_seconds gauge",
        f"node_autorecover_last_run_timestamp_seconds {now:.0f}",
        "# TYPE node_autorecover_bmc_up gauge", f"node_autorecover_bmc_up {int(checks['bmc'])}",
        "# TYPE node_autorecover_router_up gauge", f"node_autorecover_router_up {int(checks['router'])}",
    ]
    # What the run sees, so a probe or etcd path that always fails shows
    # (NodeAutorecoverBlind) instead of silently blocking every cycle.
    for metric in ("ready", "reachable", "etcd_ok"):
        lines.append(f"# TYPE node_autorecover_{metric} gauge")
        for v in sorted(views, key=lambda x: x["name"]):
            if metric == "ready":
                value = v["ready"]
            elif metric == "reachable":
                value = reach.get(v["name"])
            elif v["control_plane"]:
                value = checks["etcd"].get(v["name"])
            else:
                continue
            lines.append(f'node_autorecover_{metric}{{node="{v["name"]}"}} {int(bool(value))}')
    for metric in ("handling", "gave_up", "cycles", "power_cycle_timestamp_seconds"):
        lines.append(f"# TYPE node_autorecover_{metric} gauge")
        for name in sorted(slots):
            n = result["nodes"].get(name, {"handling": 0, "gave_up": ""})
            if metric == "handling":
                lines.append(f'node_autorecover_handling{{node="{name}"}} {n["handling"]}')
            elif metric == "gave_up":
                reason = f',reason="{n["gave_up"]}"' if n["gave_up"] else ""
                lines.append(f'node_autorecover_gave_up{{node="{name}"{reason}}} {int(bool(n["gave_up"]))}')
            elif metric == "cycles":
                lines.append(f'node_autorecover_cycles{{node="{name}"}} {len(recent(cycles, name, now))}')
            else:
                last = max((c["at"] for c in cycles if c.get("node") == name), default=0)
                lines.append(f'node_autorecover_power_cycle_timestamp_seconds{{node="{name}"}} {last:.0f}')
    return "\n".join(lines) + "\n"


def event_text(node, result, when):
    """The Homelab / Automation timeline event of a power-cycle."""
    return ("# TYPE automation_event_timestamp_seconds gauge\n"
            f'automation_event_timestamp_seconds{{source="node-autorecover",kind="power-cycle",app="{node}",'
            f'what="{node} power-cycled: network unreachable",result="{result}",url="/d/homelab-nodes"}} '
            f"{when:.0f}\n")


# ---------------------------------------------------------------------- I/O

def http_json(url, method="GET", body=None, token=True, ctx=None, raw=False):
    headers = {"Accept": "application/json"}
    token_file = os.path.join(SA_DIR, "token")
    if token and os.path.exists(token_file):
        with open(token_file) as f:
            headers["Authorization"] = f"Bearer {f.read().strip()}"
    data = None
    if body is not None:
        data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
    if ctx is None and url.startswith("https://"):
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


def retried(call):
    for attempt in range(RETRY_GETS + 1):
        try:
            return call()
        except Error as e:
            if attempt == RETRY_GETS or not RETRYABLE.search(str(e)):
                raise
            time.sleep(RETRY_GAP)


def kube(path, method="GET", body=None):
    if method != "GET":
        return http_json(KUBE + path, method, body)
    return retried(lambda: http_json(KUBE + path))


def etcd_reads(views):
    """name -> whether that control plane's API server reports its etcd healthy."""
    override = dict(p.split("=", 1) for p in os.environ.get("APISERVER_URLS", "").split(",") if "=" in p)
    out = {}
    for v in views:
        if not v["control_plane"]:
            continue
        base = override.get(v["name"], APISERVER.format(ip=v["ip"]))
        try:
            out[v["name"]] = retried(lambda: http_json(base + "/readyz/etcd", raw=True)).strip() == "ok"
        except Error as e:
            print(f"etcd check {v['name']}: {e}", flush=True)
            out[v["name"]] = False
    return out


def connects(host, port, timeout=PROBE_TIMEOUT):
    try:
        socket.create_connection((host, port), timeout=timeout).close()
        return True
    except OSError:
        return False


def probe(views):
    """name -> answered on apid or the kubelet in any of PROBE_ROUNDS rounds."""
    reach = {v["name"]: False for v in views}
    for i in range(PROBE_ROUNDS):
        if i:
            time.sleep(PROBE_GAP)
        todo = [v for v in views if not reach[v["name"]]]
        # In parallel: a round takes one node's timeouts, not the sum.
        with ThreadPoolExecutor(len(todo)) as pool:
            answers = pool.map(lambda v: any(connects(v["ip"], p) for p in PROBE_PORTS), todo)
            for v, ok in zip(todo, answers):
                reach[v["name"]] = ok
        if all(reach.values()):
            break
    return reach


class BMC:
    """The Turing Pi 2 BMC API (firmware 2.x, as the tpi CLI calls it). Its
    certificate is self-signed and expired, so it is pinned by fingerprint,
    checked before the login is sent."""

    def __init__(self):
        self.token = None

    def call(self, method, path, body=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        conn = http.client.HTTPSConnection(BMC_HOST, 443, timeout=BMC_TIMEOUT, context=ctx)
        try:
            conn.connect()
            if hashlib.sha256(conn.sock.getpeercert(binary_form=True)).hexdigest() != BMC_FINGERPRINT:
                raise Error("BMC: certificate fingerprint differs from BMC_FINGERPRINT")
            headers = {"Accept": "application/json"}
            if self.token:
                headers["Authorization"] = f"Bearer {self.token}"
            data = None
            if body is not None:
                data, headers["Content-Type"] = json.dumps(body).encode(), "application/json"
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            text = r.read().decode(errors="replace")
            if r.status != 200:
                raise Error(f"BMC {path.split('?')[0]}: HTTP {r.status}")
            return json.loads(text)
        except OSError as e:
            raise Error(f"BMC {path.split('?')[0]}: {e}")
        except (ValueError, http.client.HTTPException) as e:
            # Never the message: it could quote the answer, which holds the token.
            raise Error(f"BMC {path.split('?')[0]}: {type(e).__name__}")
        finally:
            conn.close()

    def login(self):
        def read(key):
            env = os.environ.get(f"BMC_{key.upper()}")
            if env:
                return env
            with open(os.path.join(BMC_DIR, key)) as f:
                return f.read().strip()
        try:
            creds = {"username": read("username"), "password": read("password")}
        except OSError:
            raise Error("BMC: no login in BMC_DIR")
        answer = self.call("POST", "/api/bmc/authenticate", creds)
        if not isinstance(answer, dict) or not isinstance(answer.get("id"), str):
            raise Error("BMC: login answer without a token")
        self.token = answer["id"]

    def power(self):
        return parse_power(self.call("GET", "/api/bmc?opt=get&type=power"))

    def set_power(self, slot, on):
        self.call("GET", f"/api/bmc?opt=set&type=power&node{slot}={int(on)}")


def read_state(dry):
    try:
        cm = kube(f"/api/v1/namespaces/{STATE_NAMESPACE}/configmaps/{STATE_NAME}")
    except Error as e:
        # Argo CD creates it; a dry run before the first sync reads none.
        if not (dry and "HTTP 404" in str(e)):
            raise
        print(f"dry run: no ConfigMap {STATE_NAME} yet, no cycles", flush=True)
        return {}, []
    try:
        cycles = json.loads((cm.get("data") or {}).get("cycles", "[]"))
    except ValueError:
        raise Error(f"ConfigMap {STATE_NAME}: cycles is not JSON")
    if not isinstance(cycles, list):
        raise Error(f"ConfigMap {STATE_NAME}: cycles is not a list")
    return cm, [c for c in cycles if isinstance(c, dict) and isinstance(c.get("at"), (int, float))]


def write_state(cm, cycles, now):
    """Optimistic: the PUT carries the resourceVersion read, so a concurrent
    writer makes it fail (HTTP 409) and this run stops before acting."""
    keep = [c for c in cycles if now - c["at"] < KEEP_SECONDS or not c.get("recovered_at")]
    meta = {k: v for k, v in (cm.get("metadata") or {}).items() if k != "managedFields"}
    cm = dict(cm, metadata=meta, data={"cycles": json.dumps(keep, sort_keys=True)})
    return kube(f"/api/v1/namespaces/{STATE_NAMESPACE}/configmaps/{STATE_NAME}", "PUT", cm)


def push(method, group, text):
    if not PUSHGATEWAY:
        return True
    req = urllib.request.Request(f"{PUSHGATEWAY}/metrics/job/{group}", data=text.encode(), method=method,
                                 headers={"Content-Type": "text/plain; version=0.0.4"})
    for attempt in range(RETRY_GETS + 1):
        if attempt:
            time.sleep(RETRY_GAP)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                if 200 <= r.status < 300:
                    return True
                why = f"HTTP {r.status}"
        except OSError as e:
            why = str(e)
        if not RETRYABLE.search(why):
            break
    print(f"WARNING push {group}: {why}", flush=True)
    return False


def slot_on(bmc, slot):
    """Whether the BMC reads the slot as on; False when it cannot tell."""
    try:
        return bmc.power().get(slot) is True
    except Error as e:
        print(f"WARNING power status slot {slot}: {e}", flush=True)
        return False


def power_on(bmc, slot):
    """Switch the slot on and read it back, three tries."""
    for i in range(3):
        if i:
            time.sleep(5)
        try:
            bmc.set_power(slot, True)
            if bmc.power().get(slot):
                return True
        except Error as e:
            print(f"WARNING power-on slot {slot}: {e}", flush=True)
    return False


def gather(slots):
    """Everything `decide` reads, from the cluster, the LAN and the BMC."""
    views = [node_view(n) for n in kube("/api/v1/nodes").get("items") or []]
    missing = set(slots) - {v["name"] for v in views}
    if missing:
        raise Error(f"nodes missing from the API: {', '.join(sorted(missing))}")
    views = [v for v in views if v["name"] in slots]
    busy = []
    for plural in TUPPR:
        busy += tuppr_busy(kube(f"/apis/tuppr.home-operations.com/v1alpha1/{plural}").get("items") or [])
    try:
        silences = http_json(f"{ALERTMANAGER}/api/v2/silences", token=False)
    except Error as e:
        # Alertmanager may be on the dead node: cordon is the switch that needs nothing.
        print(f"WARNING silences unknown: {e}", flush=True)
        silences = []
    host, _, port = ROUTER.rpartition(":")
    checks = {
        "router": connects(host, int(port)),
        "busy": busy,
        "silenced": {v["name"] for v in views if silenced(silences, v["name"])},
        "etcd": etcd_reads(views),
    }
    bmc, power = BMC(), {}
    try:
        bmc.login()
        by_slot = bmc.power()
        power = {name: by_slot.get(slot) for name, slot in slots.items()}
        checks["bmc"] = True
    except Error as e:
        print(f"WARNING {e}", flush=True)
        checks["bmc"] = False
    return views, probe(views), power, checks, bmc


def main():
    dry = os.environ.get("DRY_RUN", "0")
    if dry not in ("0", "1") or not re.fullmatch(r"[0-9a-f]{64}", BMC_FINGERPRINT):
        print("ERROR DRY_RUN must be 0 or 1 and BMC_FINGERPRINT a SHA-256")
        return 2
    dry = dry == "1"
    try:
        slots = parse_slots(SLOTS)
        cm, cycles = read_state(dry)
        views, reach, power, checks, bmc = gather(slots)
    except Error as e:
        print(f"ERROR {e}", flush=True)
        return 1
    now = time.time()
    result = decide(views, reach, power, checks, cycles, now)

    print(f"checks: router {'ok' if checks['router'] else 'DOWN'}, BMC {'ok' if checks['bmc'] else 'DOWN'}, "
          f"tuppr {'busy' if checks['busy'] else 'idle'}, silenced {sorted(checks['silenced']) or 'none'}", flush=True)
    for v in views:
        name, n = v["name"], result["nodes"][v["name"]]
        on = {True: "on", False: "off"}.get(power.get(name), "unknown")
        etcd = f", etcd {'ok' if checks['etcd'].get(name) else 'FAIL'}" if v["control_plane"] else ""
        print(f"{name} slot {slots[name]}: {'Ready' if v['ready'] else 'NotReady'}, "
              f"{'reachable' if reach[name] else 'UNREACHABLE'}, power {on}{etcd}"
              f"{', cordoned' if v['cordoned'] else ''}, cycles 24 h {len(recent(cycles, name, now))}"
              f"/{MAX_CYCLES}: {n['state']}" + (f", gave up: {n['gave_up']}" if n["gave_up"] else ""), flush=True)
    print(f"decision: {result['action'] or 'nothing to do'} ({result['why']})", flush=True)
    if dry:
        if result["action"]:
            print(f"dry run: would {result['action'][0]} {result['action'][1]}", flush=True)
        return 0

    code, events, recorded = 0, [], False
    try:
        changed = False
        for c in cycles:
            v = next((x for x in views if x["name"] == c.get("node")), None)
            if v and v["ready"] and not c.get("recovered_at") and c.get("phase") == "on":
                c["recovered_at"] = now
                events.append((c["node"], "ok", c["at"]))
                changed = True
            elif (v and not c.get("recovered_at") and not c.get("reported")
                  and now - c["at"] >= RECOVER_SECONDS):
                c["reported"] = True
                events.append((c["node"], "failed", c["at"]))
                changed = True
        if changed:
            cm = write_state(cm, cycles, now)

        if result["action"]:
            verb, name = result["action"]
            slot = slots[name]
            if verb == "cycle":
                record = {"node": name, "slot": slot, "at": now, "phase": "off"}
                cycles.append(record)
                cm = write_state(cm, cycles, now)
                recorded = True
                print(f"power-cycling {name} (slot {slot})", flush=True)
                try:
                    bmc.set_power(slot, False)
                except Error as e:
                    if slot_on(bmc, slot):
                        # Never off: not a cycle, the next run may try again.
                        recorded = False
                        cycles.remove(record)
                        cm = write_state(cm, cycles, time.time())
                        raise Error(f"{name} (slot {slot}): power-off failed, slot still on: {e}")
                    print(f"WARNING power-off slot {slot}: {e}; slot not confirmed on, powering it on",
                          flush=True)
                events.append((name, "pending", now))
                time.sleep(OFF_SECONDS)
            else:
                record = next(c for c in cycles if c.get("node") == name and c.get("phase") == "off")
            if power_on(bmc, slot):
                record["phase"] = "on"
                cm = write_state(cm, cycles, time.time())
                print(f"{name} (slot {slot}) powered on", flush=True)
            else:
                print(f"ERROR {name} (slot {slot}): power-on not confirmed; the next run retries", flush=True)
                code = 1
    except Error as e:
        print(f"ERROR {e}", flush=True)
        code = 1
        if result["action"] and result["action"][0] == "cycle" and not recorded:
            # No cycle on record: release the HomelabNodeDown hold so a repeating failure pages.
            result["nodes"][result["action"][1]]["handling"] = 0

    for name, res, when in events:
        if not push("PUT", f"node-autorecover-event/node/{name}", event_text(name, res, when)):
            code = 1
    if not push("POST", "node-autorecover", metrics_text(now, checks, result, cycles, slots, views, reach)):
        code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
