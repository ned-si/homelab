"""The rendered Seerr app keeps its invariants.

Seerr is reached only through its Keycloak gate, which admits only `admins`
until the settings Job exists and lets one path through for the probe; the
pod runs hardened under Pod Security `restricted`
(.kiro/specs/friends-media-requests/design.md#invariants).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DEPLOY = REPO / "deploy" / "apps" / "seerr"
NAMESPACE = REPO / "deploy" / "infrastructure" / "namespaces" / "namespace-seerr.yaml"


def doc(path: Path) -> dict:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def pod(name: str) -> dict:
    return doc(DEPLOY / f"deployment-{name}.yaml")["spec"]["template"]["spec"]


def test_image_pinned_by_digest():
    (c,) = pod("seerr")["containers"]
    assert re.fullmatch(r"ghcr\.io/seerr-team/seerr:v[0-9.]+@sha256:[0-9a-f]{64}", c["image"])


def test_api_key_from_the_sealed_secret():
    (c,) = pod("seerr")["containers"]
    env = {e["name"]: e for e in c["env"]}
    assert env["API_KEY"]["valueFrom"] == {"secretKeyRef": {"name": "seerr", "key": "API_KEY"}}
    assert env["DB_PASS"]["valueFrom"]["secretKeyRef"]["name"] == "seerr-postgresql-app"


def test_pod_hardened():
    spec = pod("seerr")
    assert spec["automountServiceAccountToken"] is False
    assert spec["securityContext"]["runAsNonRoot"] is True
    (c,) = spec["containers"]
    sc = c["securityContext"]
    assert sc["readOnlyRootFilesystem"] is True
    assert sc["allowPrivilegeEscalation"] is False
    assert sc["capabilities"] == {"drop": ["ALL"]}
    assert c["resources"]["requests"] and c["resources"]["limits"]


def test_namespace_restricted():
    labels = doc(NAMESPACE)["metadata"]["labels"]
    for mode in ("enforce", "warn", "audit"):
        assert labels[f"pod-security.kubernetes.io/{mode}"] == "restricted"


def test_gate_admits_only_admins_before_the_settings_job():
    (cm,) = DEPLOY.glob("configmap-seerr-sso-*.yaml")
    config = doc(cm)["data"]["alpha-config.yaml"]
    providers = json.loads(subprocess.run(["yq", "-o=json", "-I=0", ".providers", "-"], input=config,
                                          check=True, capture_output=True, text=True).stdout)
    (provider,) = providers
    assert provider["clientID"] == "seerr"
    assert provider["allowedGroups"] == ["admins"]


def test_gate_skips_only_the_status_path():
    (c,) = pod("seerr-sso")["containers"]
    skips = [a for a in c["args"] if a.startswith("--skip-auth")]
    assert skips == ["--skip-auth-route=GET=^/api/v1/status$"]
    assert "--redirect-url=https://wishlist.lilalala.com/oauth2/callback" in c["args"]


def test_route_goes_through_the_gate():
    route = doc(DEPLOY / "httproute-seerr.yaml")["spec"]
    assert route["hostnames"] == ["wishlist.lilalala.com"]
    backends = [b for r in route["rules"] for b in r["backendRefs"]]
    assert [(b["name"], b["port"]) for b in backends] == [("seerr-sso", 4180)]
