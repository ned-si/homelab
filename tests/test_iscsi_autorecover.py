"""Unit tests for platform/iscsi-autorecover/autorecover.py: the dead-mount
signals, the guards, the budget, the order, the recreate sequence and the
RBAC. No cluster, no Talos: the API calls are fakes."""
from __future__ import annotations
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("iscsi_autorecover",
                                              REPO / "platform" / "iscsi-autorecover" / "autorecover.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)

NOW = 1_800_000_000.0
UID = "86419c0c-5dd3-42ec-871f-671ff21c4b27"
PV = "pvc-7ff5d317-d466-4dbc-a929-bd94523be999"
# keycloak-db-1's event, 2026-12-13 10:52:40Z.
INCIDENT = ('failed to generate container "66609c9f1f391b67c6002ecfcf97a80757507262b47f9f060b614c8038f63ce7" '
            'spec: failed to apply OCI options: failed to stat "/var/lib/kubelet/pods/' + UID +
            '/volumes/kubernetes.io~csi/' + PV + '/mount": stat /var/lib/kubelet/pods/' + UID +
            '/volumes/kubernetes.io~csi/' + PV + '/mount: input/output error')


def node(name, ready=True, cordoned=False, ours=False):
    return {"name": name, "ip": "192.168.1.240", "ready": ready, "cordoned": cordoned, "ours": ours}


NODES = [node("homelab-cp-1"), node("homelab-cp-2"), node("homelab-cp-3"), node("homelab-w-1")]


def item(ns="mealie", pod="mealie-59d49b5544-9km87", owner=("ReplicaSet", "mealie-59d49b5544", "rs-uid"),
         workload="mealie", node_name="homelab-w-1"):
    return {"namespace": ns, "pod": pod, "uid": "u-" + pod, "node": node_name, "owner": owner,
            "workload": workload, "pvs": [PV], "handles": ["h-" + pod]}


def settled():
    return {"nas_up_since": NOW - 600, "recreates": []}


def waiting_pod(message, reason="CreateContainerError", uid=UID):
    return {"metadata": {"uid": uid},
            "status": {"containerStatuses": [{"state": {"waiting": {"reason": reason, "message": message}}}]}}


# ------------------------------------------------------------------ signals

def test_the_incident_message_is_a_dead_mount():
    assert ar.dead_from_status(waiting_pod(INCIDENT), {PV}) == {PV}


def test_other_create_container_errors_are_not():
    assert ar.dead_from_status(waiting_pod('failed to stat "/x": no such file or directory'), {PV}) == set()
    # Another pod's mount, a volume that is not iSCSI, another reason.
    assert ar.dead_from_status(waiting_pod(INCIDENT, uid="other"), {PV}) == set()
    assert ar.dead_from_status(waiting_pod(INCIDENT), {"pvc-other"}) == set()
    assert ar.dead_from_status(waiting_pod(INCIDENT, reason="CrashLoopBackOff"), {PV}) == set()


def test_probe_results():
    assert ar.probe_result("error listing: lstat /var/lib/kubelet/...: input/output error", 1) == "dead"
    assert ar.probe_result("NODE NAME\n192.168.1.240 .\n", 0) == "ok"
    assert ar.probe_result("rpc error: lstat /x: no such file or directory", 1) == "ok"
    assert ar.probe_result("", 1, timed_out=True) == "unknown"
    assert ar.probe_result("rpc error: code = PermissionDenied", 1) == "unknown"
    assert ar.mount_path(UID, PV) == f"/var/lib/kubelet/pods/{UID}/volumes/kubernetes.io~csi/{PV}/mount"


def test_talos_ls_timeout_is_unknown(monkeypatch):
    def slow(*a, **kw):
        raise subprocess.TimeoutExpired("talosctl", 20)
    monkeypatch.setattr(ar.subprocess, "run", slow)
    assert ar.talos_ls("192.168.1.240", "/x") == "unknown"


def test_owner_and_workload():
    pod = {"metadata": {"name": "mealie-59d49b5544-9km87", "labels": {"pod-template-hash": "59d49b5544"},
                        "ownerReferences": [{"kind": "ReplicaSet", "name": "mealie-59d49b5544", "uid": "r",
                                             "controller": True}]}}
    assert ar.owner_of(pod) == ("ReplicaSet", "mealie-59d49b5544", "r")
    assert ar.workload_of(pod) == "mealie"
    cnpg = {"metadata": {"name": "keycloak-db-1", "ownerReferences": [
        {"kind": "Cluster", "name": "keycloak-db", "uid": "c", "controller": True}]}}
    assert ar.workload_of(cnpg) == "keycloak-db"
    assert ar.owner_of({"metadata": {"name": "bare"}}) is None


def test_iscsi_claims_and_mounts():
    pvs = [{"metadata": {"name": PV}, "spec": {"csi": {"driver": ar.ISCSI_DRIVER, "volumeHandle": "h"},
                                               "claimRef": {"namespace": "mealie", "name": "mealie-pvc"}}},
           {"metadata": {"name": "nfs"}, "spec": {"csi": {"driver": "nfs.csi.k8s.io"},
                                                  "claimRef": {"namespace": "theater", "name": "media"}}}]
    claims = ar.iscsi_claims(pvs)
    assert claims == {("mealie", "mealie-pvc"): (PV, "h")}
    pod = {"metadata": {"namespace": "mealie"},
           "spec": {"volumes": [{"persistentVolumeClaim": {"claimName": "mealie-pvc"}}, {"emptyDir": {}}]}}
    assert ar.pod_mounts(pod, claims) == [(PV, "h")]


# ------------------------------------------------------------------ decide

def test_settled_nas_acts():
    r = ar.decide(NODES, True, settled(), [item()], NOW)
    assert r["blockers"] == [] and [i["pod"] for i in r["actions"]] == ["mealie-59d49b5544-9km87"]


def test_nas_down_or_settling_blocks():
    r = ar.decide(NODES, False, settled(), [item()], NOW)
    assert [b for b, _ in r["blockers"]] == ["nas-down"] and r["nas_up_since"] is None and not r["actions"]
    r = ar.decide(NODES, True, {"nas_up_since": None, "recreates": []}, [item()], NOW)
    assert [b for b, _ in r["blockers"]] == ["nas-settling"] and r["nas_up_since"] == NOW
    r = ar.decide(NODES, True, {"nas_up_since": NOW - 299, "recreates": []}, [item()], NOW)
    assert [b for b, _ in r["blockers"]] == ["nas-settling"] and not r["actions"]


def test_not_ready_or_foreign_cordon_blocks():
    r = ar.decide(NODES[:3] + [node("homelab-w-1", ready=False)], True, settled(), [item()], NOW)
    assert [b for b, _ in r["blockers"]] == ["node-not-ready"] and not r["actions"]
    r = ar.decide(NODES[:3] + [node("homelab-w-1", cordoned=True)], True, settled(), [item()], NOW)
    assert [b for b, _ in r["blockers"]] == ["node-cordoned"] and not r["actions"]


def test_own_stale_cordon_is_lifted_and_does_not_block():
    r = ar.decide(NODES[:3] + [node("homelab-w-1", cordoned=True, ours=True)], True, settled(), [item()], NOW)
    assert r["uncordon"] == ["homelab-w-1"] and r["blockers"] == [] and len(r["actions"]) == 1


def test_job_pods_are_skipped_and_bare_pods_give_up():
    job = item(pod="backup-1-x", owner=("Job", "backup-1", "j"), workload="backup-1")
    bare = item(pod="debug", owner=None, workload="debug")
    r = ar.decide(NODES, True, settled(), [job, bare], NOW)
    assert not r["actions"] and [i["pod"] for i, _ in r["skipped"]] == ["backup-1-x"]
    assert [(i["pod"], why) for i, why in r["gave_up"]] == [("debug", "no-controller")]


def test_budget_per_workload_and_in_total():
    two = [{"workload": "mealie/mealie", "at": NOW - 3600}, {"workload": "mealie/mealie", "at": NOW - 7200}]
    r = ar.decide(NODES, True, dict(settled(), recreates=two), [item()], NOW)
    assert not r["actions"] and [why for _, why in r["gave_up"]] == ["budget"]
    old = [{"workload": "mealie/mealie", "at": NOW - 90000}] * 2
    assert len(ar.decide(NODES, True, dict(settled(), recreates=old), [item()], NOW)["actions"]) == 1
    full = [{"workload": f"x/w{i}", "at": NOW - 60} for i in range(ar.MAX_TOTAL)]
    r = ar.decide(NODES, True, dict(settled(), recreates=full), [item()], NOW)
    assert not r["actions"] and [why for _, why in r["gave_up"]] == ["budget"]
    # Two dead pods of one workload in one run count against its budget too.
    one = [{"workload": "mealie/mealie", "at": NOW - 60}]
    r = ar.decide(NODES, True, dict(settled(), recreates=one), [item(pod="a"), item(pod="b")], NOW)
    assert [i["pod"] for i in r["actions"]] == ["a"] and [i["pod"] for i, _ in r["gave_up"]] == ["b"]


def test_priority_order():
    dead = [item(ns="theater", pod="sonarr-1", workload="sonarr"),
            item(ns="home", pod="home-assistant-postgresql-1", owner=("Cluster", "home-assistant-postgresql", "c"),
                 workload="home-assistant-postgresql"),
            item(ns="monitoring", pod="prometheus-0", owner=("StatefulSet", "prometheus", "s"), workload="prometheus"),
            item(ns="books", pod="audiobookshelf-1", workload="audiobookshelf"),
            item(ns="keycloak", pod="keycloak-db-1", owner=("Cluster", "keycloak-db", "k"), workload="keycloak-db")]
    r = ar.decide(NODES, True, settled(), dead, NOW)
    assert [i["pod"] for i in r["actions"]] == ["keycloak-db-1", "prometheus-0", "home-assistant-postgresql-1",
                                                "audiobookshelf-1", "sonarr-1"]


def test_metrics_text():
    r = ar.decide(NODES, True, settled(), [item(owner=None, workload="debug")], NOW)
    text = ar.metrics_text(NOW, True, r, 40, 1, 2, [{"at": NOW - 60}])
    assert f"iscsi_autorecover_last_run_timestamp_seconds {NOW:.0f}" in text
    assert "iscsi_autorecover_mounts_checked 40" in text and "iscsi_autorecover_mounts_dead 1" in text
    assert "iscsi_autorecover_mounts_unknown 2" in text and "iscsi_autorecover_recreates_24h 1" in text
    assert 'iscsi_autorecover_gave_up{namespace="mealie",workload="debug",reason="no-controller"} 1' in text
    assert 'iscsi_autorecover_blocked{reason="nas-down"} 0' in text
    down = ar.metrics_text(NOW, False, ar.decide(NODES, False, settled(), [], NOW), 40, 0, 0, [])
    assert "iscsi_autorecover_mounts_dead" not in down and 'iscsi_autorecover_blocked{reason="nas-down"} 1' in down
    ev = ar.event_text(item(), "ok", NOW)
    assert 'source="iscsi-autorecover",kind="pod-recreate",app="mealie/mealie"' in ev
    assert ev.endswith(f"{NOW:.0f}\n")


# ------------------------------------------------------------------ recreate

class Clock:
    def __init__(self):
        self.t = NOW

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


@pytest.fixture()
def cluster(monkeypatch):
    """A fake API: records writes; `moved` and `ready` say when the move and
    the replacement happen, `fail` names a call that raises."""
    c = {"writes": [], "moved_after": 0, "ready_after": 0, "fail": None, "delete": None}
    clock = Clock()
    monkeypatch.setattr(ar.time, "time", clock.time)
    monkeypatch.setattr(ar.time, "sleep", clock.sleep)

    def kube(path, method="GET", body=None, ctype="application/json"):
        if method != "GET":
            c["writes"].append((method, path, body))
        if c["fail"] and c["fail"] == method:
            raise ar.Error(f"{method} {path}: boom")
        if method == "DELETE" and c["delete"]:
            raise ar.Error(f"DELETE {path}: HTTP {c['delete']}")
        return {}
    monkeypatch.setattr(ar, "kube", kube)
    monkeypatch.setattr(ar, "moved", lambda it: clock.t - NOW >= c["moved_after"])
    monkeypatch.setattr(ar, "siblings", lambda it: [{"status": {"conditions": [
        {"type": "Ready", "status": "True" if clock.t - NOW >= c["ready_after"] else "False"}]}}])
    return c


def cordons(c):
    return [(b["spec"]["unschedulable"], b["metadata"]["annotations"][ar.CORDON_ANNOTATION])
            for m, p, b in c["writes"] if m == "PATCH"]


def test_recreate_moves_then_uncordons(cluster):
    cluster["moved_after"] = 20
    assert ar.recreate(item()) == "ok"
    delete = [b for m, _, b in cluster["writes"] if m == "DELETE"]
    assert delete == [{"kind": "DeleteOptions", "apiVersion": "v1",
                       "preconditions": {"uid": "u-mealie-59d49b5544-9km87"}}]
    assert cordons(cluster) == [(True, "mealie-59d49b5544-9km87"), (None, None)]


def test_recreate_uncordons_after_the_move_wait(cluster):
    cluster["moved_after"], cluster["ready_after"] = 10_000, 10_000
    assert ar.recreate(item()) == "not-ready"
    assert cordons(cluster)[-1] == (None, None)


def test_recreate_uncordons_when_already_gone(cluster):
    cluster["delete"] = 409
    assert ar.recreate(item()) == "gone"
    assert cordons(cluster) == [(True, "mealie-59d49b5544-9km87"), (None, None)]


def test_recreate_uncordons_on_an_exception(cluster):
    cluster["fail"] = "DELETE"
    with pytest.raises(ar.Error):
        ar.recreate(item())
    assert cordons(cluster)[-1] == (None, None)


def test_moved_by_volumes_in_use(monkeypatch):
    it = item()
    answers = {"/api/v1/namespaces/mealie/pods": {"items": []},
               "/api/v1/nodes/homelab-w-1": {"status": {"volumesInUse": [
                   "kubernetes.io/csi/org.democratic-csi.iscsi^h-mealie-59d49b5544-9km87"]}}}

    def kube(path, method="GET", body=None, ctype="application/json"):
        if path == "/api/v1/namespaces/mealie/pods/mealie-59d49b5544-9km87":
            raise ar.Error("GET: HTTP 404")
        return answers[path]
    monkeypatch.setattr(ar, "kube", kube)
    assert not ar.moved(it)
    answers["/api/v1/nodes/homelab-w-1"] = {"status": {"volumesInUse": []}}
    assert ar.moved(it)
    # A replacement placed on another node is enough.
    answers["/api/v1/namespaces/mealie/pods"] = {"items": [
        {"metadata": {"uid": "new", "ownerReferences": [{"uid": "rs-uid", "controller": True}]},
         "spec": {"nodeName": "homelab-cp-1"}}]}
    answers["/api/v1/nodes/homelab-w-1"] = {"status": {"volumesInUse": ["x^h-mealie-59d49b5544-9km87"]}}
    assert ar.moved(it)


# ------------------------------------------------------------------ API retries

def flaky_api(monkeypatch, errors):
    """http_json raising errors[i] on the i-th GET (None: answer), writes
    answering {}. Returns the GETs and the sleeps."""
    gets, sleeps = [], []

    def http_json(url, method="GET", body=None, ctype="application/json"):
        if method != "GET":
            return {}
        gets.append(url)
        err = errors[len(gets) - 1] if len(gets) <= len(errors) else None
        if err:
            raise ar.Error(f"GET {url}: {err}")
        return {"items": [{"metadata": {"uid": "new", "ownerReferences": [{"uid": "rs-uid", "controller": True}]},
                           "status": {"conditions": [{"type": "Ready", "status": "True"}]}}]}
    monkeypatch.setattr(ar, "http_json", http_json)
    monkeypatch.setattr(ar.time, "sleep", sleeps.append)
    return gets, sleeps


def test_a_read_timeout_then_success_is_retried_with_backoff(monkeypatch):
    gets, sleeps = flaky_api(monkeypatch, ["The read operation timed out", "HTTP 503"])
    assert ar.kube("/api/v1/namespaces/seerr/pods")["items"]
    assert len(gets) == 3 and sleeps == [2, 4]


def test_a_read_gives_up_after_the_retries(monkeypatch):
    gets, sleeps = flaky_api(monkeypatch, ["The read operation timed out"] * 9)
    with pytest.raises(ar.Error, match="timed out"):
        ar.kube("/api/v1/namespaces/seerr/pods")
    assert len(gets) == ar.RETRY_GETS + 1 and sleeps == [2, 4, 8]


def test_non_transient_errors_and_writes_are_not_retried(monkeypatch):
    gets, sleeps = flaky_api(monkeypatch, ["HTTP 403"])
    with pytest.raises(ar.Error, match="HTTP 403"):
        ar.kube("/api/v1/nodes")
    assert len(gets) == 1 and sleeps == []
    writes = []

    def timeout(url, method="GET", body=None, ctype="application/json"):
        writes.append(method)
        raise ar.Error(f"{method} {url}: The read operation timed out")
    monkeypatch.setattr(ar, "http_json", timeout)
    with pytest.raises(ar.Error, match="timed out"):
        ar.kube("/api/v1/nodes/x", "PATCH", {})
    assert writes == ["PATCH"] and sleeps == []


def test_recreate_rides_out_read_timeouts_while_waiting_for_ready(monkeypatch):
    # The 2026-12-14 15:00Z run failed here on seerr (#2595); two timeouts
    # in a row outlasted the single retry.
    clock = Clock()
    monkeypatch.setattr(ar.time, "time", clock.time)
    gets, sleeps = flaky_api(monkeypatch, ["The read operation timed out"] * 2)
    monkeypatch.setattr(ar.time, "sleep", lambda s: (sleeps.append(s), clock.sleep(s)))
    monkeypatch.setattr(ar, "moved", lambda it: True)
    it = item(ns="seerr", pod="seerr-6b48b8d5f6-m9knw", workload="seerr", node_name="homelab-cp-2")
    assert ar.recreate(it) == "ok"
    assert len(gets) == 3 and sleeps == [2, 4]


# ------------------------------------------------------------------ main

def fake_main(monkeypatch, items, state=None, nodes=NODES, nas=True):
    did = {"writes": [], "pushes": [], "recreates": [], "cordons": []}
    monkeypatch.setattr(ar, "read_state", lambda dry: ({"metadata": {}}, state or settled()))
    monkeypatch.setattr(ar, "gather", lambda: (nodes, nas, items, 40, 0))
    monkeypatch.setattr(ar, "write_state", lambda cm, st, now: did["writes"].append(json.loads(json.dumps(st))) or cm)
    monkeypatch.setattr(ar, "push", lambda m, g, t: did["pushes"].append((m, g, t)) or True)
    monkeypatch.setattr(ar, "recreate", lambda it: did["recreates"].append(it["pod"]) or "ok")
    monkeypatch.setattr(ar, "set_cordon", lambda n, pod=None: did["cordons"].append((n, pod)))
    monkeypatch.setattr(ar, "kube", lambda path, *a, **kw: {"items": []})
    monkeypatch.setattr(ar.time, "time", lambda: NOW)
    monkeypatch.setattr(ar.time, "sleep", lambda s: None)
    return did


def test_main_recreates_and_reports(monkeypatch, capsys):
    did = fake_main(monkeypatch, [item()])
    monkeypatch.setenv("DRY_RUN", "0")
    assert ar.main() == 0
    assert did["recreates"] == ["mealie-59d49b5544-9km87"]
    assert did["writes"][-1]["recreates"][0]["result"] == "ok"
    groups = [g for _, g, _ in did["pushes"]]
    assert groups == ["iscsi-autorecover-event/namespace/mealie/workload/mealie", "iscsi-autorecover"]
    assert "recreating mealie/mealie-59d49b5544-9km87" in capsys.readouterr().out


def test_main_dry_run_does_no_writes(monkeypatch, capsys):
    did = fake_main(monkeypatch, [item()], nodes=NODES[:3] + [node("homelab-w-1", cordoned=True, ours=True)])
    monkeypatch.setenv("DRY_RUN", "1")
    assert ar.main() == 0
    assert did == {"writes": [], "pushes": [], "recreates": [], "cordons": []}
    out = capsys.readouterr().out
    assert "recreate mealie/mealie-59d49b5544-9km87" in out and "would uncordon homelab-w-1" in out


def test_main_lifts_own_cordon(monkeypatch):
    did = fake_main(monkeypatch, [], nodes=NODES[:3] + [node("homelab-w-1", cordoned=True, ours=True)])
    monkeypatch.setenv("DRY_RUN", "0")
    assert ar.main() == 0 and did["cordons"] == [("homelab-w-1", None)]


def test_main_refuses_bad_settings(monkeypatch):
    monkeypatch.setenv("DRY_RUN", "yes")
    assert ar.main() == 2


# ------------------------------------------------------------------ RBAC

def test_cluster_role_is_pod_deletes_and_cordons_only():
    docs = list(yaml.safe_load_all((REPO / "platform" / "iscsi-autorecover" / "cronjob.yaml").read_text()))
    role = next(d for d in docs if d and d["kind"] == "ClusterRole")
    rules = {(tuple(r["apiGroups"]), tuple(r["resources"])): set(r["verbs"]) for r in role["rules"]}
    assert rules == {(("",), ("pods",)): {"list", "get", "delete"},
                     (("",), ("persistentvolumes",)): {"list"},
                     (("",), ("nodes",)): {"list", "get", "patch"}}
    talos = next(d for d in docs if d and d["apiVersion"] == "talos.dev/v1alpha1")
    assert talos["spec"]["roles"] == ["os:reader"]
