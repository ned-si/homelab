"""The rendered Seerr app keeps its invariants.

Seerr has no Keycloak gate (its own Plex sign-in only) and no public route
before its settings Job, which makes the owner user 1; the pod runs hardened
under Pod Security `restricted`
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


def test_no_gate():
    assert not list(DEPLOY.glob("*seerr-sso*"))


def test_settings_job_is_a_postsync_hook():
    job = doc(DEPLOY / "job-seerr-settings.yaml")
    assert job["metadata"]["annotations"]["argocd.argoproj.io/hook"] == "PostSync"
    spec = job["spec"]["template"]["spec"]
    assert spec["automountServiceAccountToken"] is False
    (c,) = spec["containers"]
    assert c["envFrom"] == [{"secretRef": {"name": "seerr"}}]
    assert c["securityContext"]["readOnlyRootFilesystem"] is True


def test_no_public_route_without_the_settings_job():
    # Seerr makes the first Plex sign-in its admin.
    if (DEPLOY / "httproute-seerr.yaml").exists():
        assert (DEPLOY / "job-seerr-settings.yaml").exists()


def test_route_goes_straight_to_seerr():
    route = doc(DEPLOY / "httproute-seerr.yaml")["spec"]
    assert route["hostnames"] == ["wishlist.lilalala.com"]
    backends = [b for r in route["rules"] for b in r["backendRefs"]]
    assert [(b["name"], b["port"]) for b in backends] == [("seerr", 5055)]
    headers = {h["name"] for r in route["rules"] for f in r["filters"]
               for h in f["responseHeaderModifier"]["set"]}
    assert {"Strict-Transport-Security", "Content-Security-Policy", "X-Frame-Options"} <= headers


def test_probes_skip_the_github_version_check():
    # A plain /api/v1/status asks the GitHub API on every call (#2053).
    (c,) = pod("seerr")["containers"]
    probes = [c[p]["httpGet"]["path"] for p in ("readinessProbe", "livenessProbe")]
    probes += doc(DEPLOY / "job-postsync-smoke.yaml")["spec"]["template"]["spec"]["containers"][0]["args"]
    public = doc(REPO / "deploy" / "platform" / "blackbox-exporter" / "probes" / "probe-public-https.yaml")
    probes += [t for t in public["spec"]["targets"]["staticConfig"]["static"] if "wishlist." in t]
    assert len(probes) == 4
    for url in probes:
        assert url.endswith("/api/v1/status?checkUpdateAvailable=false"), url
