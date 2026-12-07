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


def lb(ns: str, ip: str, *ports: dict, kind: str = "LoadBalancer") -> dict:
    return {"metadata": {"namespace": ns}, "spec": {"type": kind, "ports": list(ports)},
            "status": {"loadBalancer": {"ingress": [{"ip": ip}]}}}


def test_exposed_namespaces_by_route():
    routes = {"items": [
        {"metadata": {"namespace": "immich"}, "spec": {"rules": [{"backendRefs": [{"name": "immich-server"}]}]}},
        {"metadata": {"namespace": "gateway"}, "spec": {"rules": [{"backendRefs": [{"name": "argocd-server", "namespace": "argo"}]}]}},
        # A redirect-only route has no backend.
        {"metadata": {"namespace": "gateway"}, "spec": {"rules": [{"filters": [{"type": "RequestRedirect"}]}]}},
    ]}
    assert enrich.exposed_namespaces(routes, {"items": []}, FORWARDS) == {"immich", "argo"}


def test_exposed_namespaces_by_forward():
    services = {"items": [
        lb("jamulus", "192.168.1.202", {"port": 41124, "protocol": "UDP"}),
        # Protocol defaults to TCP.
        lb("theater", "192.168.1.200", {"port": 50000}),
        # The forwarded address, another port.
        lb("other-port", "192.168.1.202", {"port": 22124, "protocol": "UDP"}),
        # The forwarded address and port, another protocol.
        lb("other-proto", "192.168.1.202", {"port": 41124, "protocol": "TCP"}),
        lb("cluster-ip", "192.168.1.202", {"port": 41124, "protocol": "UDP"}, kind="ClusterIP"),
        {"metadata": {"namespace": "pending"}, "spec": {"type": "LoadBalancer", "ports": [{"port": 41124}]}},
    ]}
    assert enrich.exposed_namespaces({"items": []}, services, FORWARDS) == {"jamulus", "theater"}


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
                         {"CVE-2026-0002": (0.4, 0.99)}, {"immich"}, 1700000000.5)
    lines = [line for line in text.splitlines() if not line.startswith("#")]
    assert lines == [
        'vuln_kev{vuln_id="CVE-2026-0001"} 1',
        'vuln_epss_score{vuln_id="CVE-2026-0002"} 0.4',
        'vuln_epss_percentile{vuln_id="CVE-2026-0002"} 0.99',
        'vuln_namespace_exposed{namespace="immich"} 1',
        "vuln_enrich_cves 2",
        "vuln_enrich_last_success_timestamp_seconds 1700000000",
    ]
