"""platform/vuln-enrich/enrich.py: feed parsing, exposure and the pushed metrics."""
from __future__ import annotations

import gzip
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

SRC = Path(__file__).resolve().parent.parent / "platform" / "vuln-enrich" / "enrich.py"
spec = importlib.util.spec_from_file_location("enrich", SRC)
enrich = importlib.util.module_from_spec(spec)
spec.loader.exec_module(enrich)


def epss_gz(rows: list[str], pad: int = 1000) -> bytes:
    body = "#model_version:v2025.03.14,score_date:2026-10-15T00:00:00+0000\ncve,epss,percentile\n"
    body += "".join(r + "\n" for r in rows)
    body += "".join(f"CVE-1999-{i:05d},0.0001,0.01\n" for i in range(pad))
    return gzip.compress(body.encode())


def test_our_cves():
    res = {"status": "success", "data": {"result": [
        {"metric": {"vuln_id": "CVE-2026-0001"}, "value": [0, "3"]},
        {"metric": {"vuln_id": "GHSA-xxxx"}, "value": [0, "1"]},
        {"metric": {}, "value": [0, "1"]}]}}
    assert enrich.our_cves(res) == {"CVE-2026-0001", "GHSA-xxxx"}
    with pytest.raises(ValueError):
        enrich.our_cves({"status": "error"})


def test_parse_kev():
    raw = json.dumps({"vulnerabilities": [{"cveID": "CVE-2026-0001"}, {"cveID": "CVE-2021-44228"}]}).encode()
    assert enrich.parse_kev(raw) == {"CVE-2026-0001", "CVE-2021-44228"}
    with pytest.raises(ValueError):
        enrich.parse_kev(b'{"vulnerabilities": []}')


def test_parse_epss_keeps_only_wanted():
    raw = epss_gz(["CVE-2026-0001,0.42,0.97", "CVE-2026-0002,0.001,0.2"])
    assert enrich.parse_epss(raw, {"CVE-2026-0001", "CVE-2026-0404"}) == {"CVE-2026-0001": (0.42, 0.97)}


def test_parse_epss_rejects_a_truncated_or_changed_file():
    with pytest.raises(ValueError):
        enrich.parse_epss(epss_gz([], pad=10), set())
    bad = gzip.compress(b"cve,score\nCVE-1,0.1\n")
    with pytest.raises(ValueError):
        enrich.parse_epss(bad, set())


FORWARDS = {("192.168.1.202", 41124, "udp"), ("192.168.1.200", 50000, "tcp")}


def svc(ns: str, name: str, selector: dict | None = None, labels: dict | None = None) -> dict:
    return {"metadata": {"namespace": ns, "name": name, "labels": labels or {}},
            "spec": {"type": "ClusterIP", "selector": selector}}


def lb(ns: str, ip: str, *ports: dict, kind: str = "LoadBalancer") -> dict:
    return {"metadata": {"namespace": ns, "name": ns}, "spec": {"type": kind, "ports": list(ports),
                                                              "selector": {"app": ns}},
            "status": {"loadBalancer": {"ingress": [{"ip": ip}]}}}


def pod(ns: str, name: str, labels: dict, owner: tuple[str, str] | None = None) -> dict:
    meta = {"namespace": ns, "name": name, "labels": labels}
    if owner:
        meta["ownerReferences"] = [{"kind": owner[0], "name": owner[1], "controller": True}]
    return {"metadata": meta}


def route(ns: str, *refs: dict) -> dict:
    return {"metadata": {"namespace": ns}, "spec": {"rules": [{"backendRefs": list(refs)}]}}


def test_exposed_workloads_by_route():
    routes = {"items": [
        route("immich", {"name": "immich-server"}),
        route("gateway", {"name": "argocd-server", "namespace": "argo"}),
        # A redirect-only route has no backend.
        {"metadata": {"namespace": "gateway"}, "spec": {"rules": [{"filters": [{"type": "RequestRedirect"}]}]}},
    ]}
    services = {"items": [
        svc("immich", "immich-server", {"app": "server"}),
        svc("immich", "immich-machine-learning", {"app": "ml"}),
        svc("argo", "argocd-server", {"app": "argocd-server"}),
    ]}
    pods = {"items": [
        pod("immich", "immich-server-6fdfbbc8fd-abcde", {"app": "server", "pod-template-hash": "6fdfbbc8fd"},
            ("ReplicaSet", "immich-server-6fdfbbc8fd")),
        # In the namespace of a route, behind no route.
        pod("immich", "immich-machine-learning-55f8b67b8-fghij", {"app": "ml"},
            ("ReplicaSet", "immich-machine-learning-55f8b67b8")),
        pod("argo", "argocd-server-0", {"app": "argocd-server", "extra": "x"}, ("StatefulSet", "argocd-server")),
        # Same labels, another namespace.
        pod("other", "argocd-server-0", {"app": "argocd-server"}, ("StatefulSet", "argocd-server")),
    ]}
    assert enrich.exposed_workloads(routes, services, pods, FORWARDS, {}) == {
        ("immich", "ReplicaSet", "immich-server"), ("argo", "StatefulSet", "argocd-server")}


def test_exposed_workloads_by_forward():
    services = {"items": [
        lb("jamulus", "192.168.1.202", {"port": 41124, "protocol": "UDP"}),
        # Protocol defaults to TCP.
        lb("theater", "192.168.1.200", {"port": 50000}),
        # The forwarded address, another port.
        lb("other-port", "192.168.1.202", {"port": 22124, "protocol": "UDP"}),
        # The forwarded address and port, another protocol.
        lb("other-proto", "192.168.1.202", {"port": 41124, "protocol": "TCP"}),
        lb("cluster-ip", "192.168.1.202", {"port": 41124, "protocol": "UDP"}, kind="ClusterIP"),
        {"metadata": {"namespace": "pending", "name": "pending"},
         "spec": {"type": "LoadBalancer", "ports": [{"port": 41124}], "selector": {"app": "pending"}}},
    ]}
    pods = {"items": [pod(ns, f"{ns}-0", {"app": ns}, ("StatefulSet", ns)) for ns in
                      ("jamulus", "theater", "other-port", "other-proto", "cluster-ip", "pending")]}
    assert enrich.exposed_workloads({"items": []}, services, pods, FORWARDS, {}) == {
        ("jamulus", "StatefulSet", "jamulus"), ("theater", "StatefulSet", "theater")}


def test_exposed_workloads_through_a_proxy_and_the_gateway():
    routes = {"items": [route("portal", {"name": "portal-sso"})]}
    services = {"items": [
        svc("portal", "portal-sso", {"app": "portal-sso"}),
        svc("portal", "portal", {"app": "portal"}),
        svc("kube-system", "hubble-ui", {"app": "hubble-ui"}),
        {"metadata": {"namespace": "gateway", "name": "cilium-gateway-shared",
                      "labels": {"io.cilium.gateway/owning-gateway": "shared"}},
         "spec": {"type": "LoadBalancer", "ports": [{"port": 50000}]},
         "status": {"loadBalancer": {"ingress": [{"ip": "192.168.1.200"}]}}},
    ]}
    pods = {"items": [
        pod("portal", "portal-sso-7f9679cffd-tpnvz", {"app": "portal-sso"}, ("ReplicaSet", "portal-sso-7f9679cffd")),
        pod("portal", "portal-5d8c7b9f4d-qwert", {"app": "portal"}, ("ReplicaSet", "portal-5d8c7b9f4d")),
        # An upstream of a proxy nothing exposes.
        pod("kube-system", "hubble-ui-845cc5999-zxcvb", {"app": "hubble-ui"}, ("ReplicaSet", "hubble-ui-845cc5999")),
        pod("kube-system", "cilium-envoy-6279v", {"k8s-app": "cilium-envoy"}, ("DaemonSet", "cilium-envoy")),
        # A pod without a controller, as CNPG's.
        pod("kube-system", "kube-apiserver-homelab-cp-1", {"k8s-app": "cilium-envoy"}),
    ]}
    proxies = {("portal", "portal-sso"): {("portal", "portal")},
               ("hubble", "hubble-sso"): {("kube-system", "hubble-ui")}}
    assert enrich.exposed_workloads(routes, services, pods, FORWARDS, proxies) == {
        ("portal", "ReplicaSet", "portal-sso"), ("portal", "ReplicaSet", "portal"),
        ("kube-system", "DaemonSet", "cilium-envoy"), ("kube-system", "Pod", "kube-apiserver-homelab-cp-1")}


def test_parse_proxies():
    assert enrich.parse_proxies("") == {}
    assert enrich.parse_proxies(" theater/theater-sso=theater/sonarr\ntheater/theater-sso=theater/radarr ") == {
        ("theater", "theater-sso"): {("theater", "sonarr"), ("theater", "radarr")}}
    for bad in ["theater/theater-sso", "theater/theater-sso=sonarr", "theater/theater-sso=theater/sonarr=x",
                "Theater/sso=theater/sonarr", "theater/sso=theater/sonarr.theater", "theater//sso=theater/sonarr"]:
        with pytest.raises(ValueError):
            enrich.parse_proxies(bad)


def test_proxy_upstreams_equal_the_alpha_configs():
    """PROXY_UPSTREAMS lists every oauth2-proxy alpha-config upstream in
    deploy/, keyed by the Service in front of the proxy."""
    root = SRC.parent.parent.parent
    objs = []
    for f in sorted((root / "deploy").rglob("*.yaml")):
        objs += [d for d in yaml.safe_load_all(f.read_text()) if isinstance(d, dict) and d.get("kind")]
    want = set()
    for d in objs:
        if d["kind"] != "Deployment":
            continue
        ns, spec = d["metadata"]["namespace"], d["spec"]["template"]["spec"]
        for c in spec["containers"]:
            path = next((a.split("=", 1)[1] for a in c.get("args", []) if a.startswith("--alpha-config=")), None)
            if not path:
                continue
            mount = next(m for m in c["volumeMounts"] if path.startswith(m["mountPath"] + "/"))
            cm_name = next(v["configMap"]["name"] for v in spec["volumes"] if v["name"] == mount["name"])
            cm = next(o for o in objs if o["kind"] == "ConfigMap" and o["metadata"]["name"] == cm_name
                      and o["metadata"]["namespace"] == ns)
            config = yaml.safe_load(cm["data"][path.rsplit("/", 1)[1]])
            labels = d["spec"]["template"]["metadata"]["labels"]
            fronts = [o["metadata"]["name"] for o in objs if o["kind"] == "Service" and o["metadata"]["namespace"] == ns
                      and o["spec"].get("selector") and o["spec"]["selector"].items() <= labels.items()]
            assert fronts, f"no Service in front of {ns}/{d['metadata']['name']}"
            for u in config["upstreamConfig"]["upstreams"]:
                host = u["uri"].split("://", 1)[1].split("/", 1)[0].split(":", 1)[0].split(".")
                up = f"{host[1] if len(host) > 1 else ns}/{host[0]}"
                want |= {f"{ns}/{front}={up}" for front in fronts}
    docs = yaml.safe_load_all((SRC.parent / "cronjob.yaml").read_text())
    cron = next(d for d in docs if d and d["kind"] == "CronJob")
    env = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
    value = next(e["value"] for e in env if e["name"] == "PROXY_UPSTREAMS")
    assert want and set(value.split()) == want
    assert enrich.parse_proxies(value)


def test_parse_forwards():
    assert enrich.parse_forwards(" 192.168.1.202:41124/udp\n192.168.1.200:50000/tcp ") == FORWARDS
    for bad in ["", "  ", "192.168.1.202:41124", "192.168.1.202/udp", "192.168.1.202:0/udp",
                "192.168.1.202:65536/tcp", "192.168.1.202:80/sctp", "192.168.1:80/tcp",
                "192.168.1.256:80/tcp", "host:80/tcp", "192.168.1.202:80/TCP"]:
        with pytest.raises(ValueError):
            enrich.parse_forwards(bad)


def test_forwarded_ports_equal_the_pentest_scope():
    root = SRC.parent.parent.parent
    docs = yaml.safe_load_all((SRC.parent / "cronjob.yaml").read_text())
    cron = next(d for d in docs if d and d["kind"] == "CronJob")
    env = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["env"]
    value = next(e["value"] for e in env if e["name"] == "FORWARDED_PORTS")
    scope = yaml.safe_load((root / "docs" / "pentest" / "scope.yaml").read_text())
    want = {f"{f['host']}:{p}" for f in scope["in_scope"]["forwarded_ports"] for p in f["ports"]}
    assert set(value.split()) == want
    assert enrich.parse_forwards(value)


def test_render():
    text = enrich.render({"CVE-2026-0001", "CVE-2026-0002"}, {"CVE-2026-0001", "CVE-2021-44228"},
                         {"CVE-2026-0002": (0.4, 0.99)}, {("immich", "ReplicaSet", "immich-server")},
                         1700000000.5)
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    assert lines == [
        'vuln_kev{vuln_id="CVE-2026-0001"} 1',
        'vuln_epss_score{vuln_id="CVE-2026-0002"} 0.4',
        'vuln_epss_percentile{vuln_id="CVE-2026-0002"} 0.99',
        'vuln_workload_exposed{namespace="immich",resource_kind="ReplicaSet",workload="immich-server"} 1',
        "vuln_enrich_cves 2",
        "vuln_enrich_last_success_timestamp_seconds 1700000000",
    ]
