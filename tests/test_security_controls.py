"""Every security policy maps to published framework controls.

policies/kyverno/upstream/controls.yaml maps each Kyverno policy (the vendored
set and the homelab ones in policies/kyverno/) to CIS Kubernetes Benchmark
section 5, NIST SP 800-190 section 4, the NSA/CISA Kubernetes Hardening Guide
and NIST CSF 2.0. platform/tetragon/policies/controls.yaml, once it exists,
maps each TracingPolicy to one MITRE ATT&CK technique and to DE.CM-09. Only
the policies in platform/tetragon/enforce/ may carry an enforcement action,
each with its exceptions, RuntimeBlocked rule and promtool case (area spec
security, requirement 13.10).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
KYVERNO = REPO / "policies" / "kyverno"
UPSTREAM = KYVERNO / "upstream"
TETRAGON = REPO / "platform" / "tetragon" / "policies"

CIS = re.compile(r"^5\.[1-7](\.\d{1,2})?$")
NIST_800_190 = re.compile(r"^4\.[1-5]\.[1-5]$")
CSF = re.compile(r"^(GV|ID|PR|DE|RS|RC)\.[A-Z]{2}-\d{2}$")
MITRE = re.compile(r"^T\d{4}(\.\d{3})?$")
NSA_CISA = {
    "Kubernetes Pod security: Non-root containers and rootless container engines",
    "Kubernetes Pod security: Immutable container file systems",
    "Kubernetes Pod security: Building secure container images",
    "Kubernetes Pod security: Pod security enforcement",
    "Kubernetes Pod security: Protecting Pod service account tokens",
    "Kubernetes Pod security: Hardening container environments",
    "Network separation and hardening: Namespaces",
    "Network separation and hardening: Network policies",
    "Network separation and hardening: Resource policies",
    "Network separation and hardening: Control plane hardening",
    "Authentication and authorization",
    "Audit logging and threat detection",
    "Upgrading and application security practices",
}
ENFORCEMENT = {"Sigkill", "Override", "Signal", "NotifyEnforcer"}


def docs(path: Path) -> list[dict]:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True, capture_output=True, text=True)
    return [d for d in (json.loads(line) for line in out.stdout.splitlines() if line.strip()) if isinstance(d, dict)]


def kyverno_policies() -> dict[str, Path]:
    files = sorted(KYVERNO.glob("*.yaml")) + sorted(p for p in UPSTREAM.rglob("*.yaml") if p.name != "controls.yaml")
    out = {}
    for f in files:
        for d in docs(f):
            if d.get("kind") == "ValidatingPolicy":
                out[d["metadata"]["name"]] = f
    return out


def kyverno_controls() -> dict:
    return docs(UPSTREAM / "controls.yaml")[0]["policies"]


def test_every_kyverno_policy_has_an_entry():
    missing = sorted(set(kyverno_policies()) - set(kyverno_controls()))
    assert not missing, f"no entry in policies/kyverno/upstream/controls.yaml: {missing}"


def test_every_kyverno_entry_names_a_policy():
    policies = kyverno_policies()
    for name, entry in kyverno_controls().items():
        assert name in policies, f"controls.yaml: {name} is not a policy"
        assert (UPSTREAM / entry["file"]).resolve() == policies[name].resolve(), f"{name}: file is {policies[name]}"


def test_cluster_runs_every_kyverno_policy():
    """policies/kyverno/kustomization.yaml (what the cluster syncs) lists every policy file CI runs."""
    listed = {(KYVERNO / r).resolve() for r in docs(KYVERNO / "kustomization.yaml")[0]["resources"]}
    files = {p.resolve() for p in kyverno_policies().values()}
    assert listed == files, f"kustomization.yaml vs policy files: {sorted(str(p) for p in listed ^ files)}"


@pytest.mark.parametrize("name", sorted(kyverno_controls()))
def test_kyverno_ids(name):
    entry = kyverno_controls()[name]
    for cis in entry["cis"]:
        assert CIS.match(cis), f"{name}: CIS {cis}"
    for nist in entry["nist_800_190"]:
        assert NIST_800_190.match(nist), f"{name}: NIST SP 800-190 {nist}"
    for nsa in entry["nsa_cisa"]:
        assert nsa in NSA_CISA, f"{name}: NSA/CISA section {nsa!r}"
    assert entry["csf"], f"{name}: no CSF 2.0 subcategory"
    for csf in entry["csf"]:
        assert CSF.match(csf), f"{name}: CSF {csf}"
    if not (entry["cis"] or entry["nist_800_190"] or entry["nsa_cisa"]):
        assert entry.get("reliability_only"), f"{name}: needs a CIS, NIST SP 800-190 or NSA/CISA control"


def test_verify_own_images_audit_and_identity():
    """verify-own-images: synced, Audit and fail-open, ghcr.io/ned-si only, one attestor per image, signature and provenance."""
    root = REPO / "infrastructure" / "kyverno-policies"
    assert "verify-own-images.yaml" in docs(root / "kustomization.yaml")[0]["resources"]
    (policy,) = docs(root / "verify-own-images.yaml")
    assert policy["kind"] == "ImageValidatingPolicy"
    spec = policy["spec"]
    assert spec["validationActions"] == ["Audit"]
    assert spec["failurePolicy"] == "Ignore"
    assert spec["validationConfigurations"]["mutateDigest"] is False
    assert spec["matchImageReferences"] == [{"glob": "ghcr.io/ned-si/*"}]
    out = subprocess.run(["yq", "-o=json", ".", str(REPO / "ci" / "image-signers.yaml")], check=True, capture_output=True, text=True)
    own = [e for e in json.loads(out.stdout) if e["repository"].startswith("ghcr.io/ned-si/")]
    assert own, "no ghcr.io/ned-si entry in ci/image-signers.yaml"
    attestors = {a["name"]: a["cosign"]["keyless"]["identities"] for a in spec["attestors"]}
    assert spec["attestations"] == [{"name": "provenance", "intoto": {"type": "https://slsa.dev/provenance/v1"}}]
    # Each image: exactly one attestor with its identity alone, one signature
    # validation and one provenance validation against that attestor.
    for e in own:
        identity = [{"issuer": e["issuer"], "subject": e["subject"]}]
        (name,) = [n for n, ids in attestors.items() if ids == identity]
        prefix = f"startsWith('{e['repository']}')"
        mine = [v["expression"] for v in spec["validations"] if prefix in v["expression"]]
        (sig,) = [x for x in mine if "verifyImageSignatures(" in x]
        (prov,) = [x for x in mine if "verifyAttestationSignatures(" in x]
        assert len(mine) == 2, f"{e['repository']}: expected one signature and one provenance validation"
        assert f"verifyImageSignatures(i, [attestors.{name}])" in sig, f"{e['repository']}: signature uses another attestor"
        assert f"verifyAttestationSignatures(i, attestations.provenance, [attestors.{name}])" in prov, f"{e['repository']}: provenance uses another attestor"
        assert "runner_environment == 'github-hosted'" in prov, f"{e['repository']}: provenance does not require a GitHub-hosted runner"
    assert len(attestors) == len(own)
    assert len(spec["validations"]) == 2 * len(own)


def test_dashboard_route_and_server_headers_match():
    """The dashboard's HTTPRoute sets the headers its server sets, CSP included."""
    golden = {}
    for line in (REPO / "dashboard" / "internal" / "web" / "testdata" / "headers.golden").read_text().splitlines():
        name, _, value = line.partition(": ")
        golden[name.lower()] = value
    (route,) = [d for d in docs(REPO / "apps" / "homelab-dashboard" / "httproute.yaml") if d["kind"] == "HTTPRoute"]
    (rule,) = route["spec"]["rules"]
    (f,) = [f for f in rule["filters"] if f["type"] == "ResponseHeaderModifier"]
    route_headers = {h["name"].lower(): h["value"] for h in f["responseHeaderModifier"]["set"]}
    assert "content-security-policy" in route_headers
    for name, value in route_headers.items():
        assert golden.get(name) == value, f"{name}: route {value!r}, server {golden.get(name)!r}"


ENFORCE = TETRAGON.parent / "enforce"
CANARY = TETRAGON.parent / "canary"  # observe only (spec canary-tokens)
OBSERVE = TETRAGON.parent / "observe"  # homelab observe-only hooks (#2024)
EXCEPTIONS = ENFORCE / "exceptions.yaml"
ALERTS = REPO / "platform" / "kube-prometheus-stack" / "routes" / "tetragon-alerts.yaml"
PROMTOOL_TESTS = REPO / "tests" / "prometheus" / "tetragon_test.yaml"
NAMESPACE_KEY = "k8s:io.kubernetes.pod.namespace"
ENFORCING_ACTIONS = {"Sigkill", "Override"}
ENTRY_KEYS = ("file", "hook", "action", "page", "mitre")
# The pods every enforcing policy leaves alone (area spec security,
# requirement 13.4), as (key, operator, value). Written here, not read from
# exceptions.yaml, so deleting an exception there fails CI.
BASELINE = {
    ("namespace", "In", "kube-system"),
    ("namespace", "In", "tetragon"),
    ("cnpg.io/cluster", "Exists", ""),
    ("app.kubernetes.io/name", "In", "cloudnative-pg"),
    ("app.kubernetes.io/name", "In", "democratic-csi"),
    ("app", "In", "barman-cloud"),
}


def policies_in(root: Path) -> dict[str, dict]:
    out = {}
    for f in sorted(root.rglob("*.yaml")) if root.is_dir() else []:
        if f.name in ("controls.yaml", "exceptions.yaml"):
            continue
        for d in docs(f):
            if d.get("kind") in ("TracingPolicy", "TracingPolicyNamespaced"):
                out[d["metadata"]["name"]] = d | {"_file": f.name}
    return out


def tracing_policies() -> dict[str, dict]:
    return policies_in(TETRAGON) | policies_in(ENFORCE) | policies_in(OBSERVE) | policies_in(CANARY)


def deployed_policies() -> dict[str, dict]:
    out = {}
    for f in sorted((REPO / "deploy").rglob("tracingpolicy*.yaml")):
        for d in docs(f):
            if d.get("kind") in ("TracingPolicy", "TracingPolicyNamespaced"):
                out[d["metadata"]["name"]] = d
    return out


def exception_entries() -> dict[str, dict]:
    return (docs(EXCEPTIONS)[0].get("policies") or {}) if EXCEPTIONS.is_file() else {}


def actions(node) -> set[str]:
    found = set()
    if isinstance(node, dict):
        if isinstance(node.get("action"), str):
            found.add(node["action"])
        for v in node.values():
            found |= actions(v)
    elif isinstance(node, list):
        for v in node:
            found |= actions(v)
    return found


def atoms(exceptions: list[dict]) -> set[tuple[str, str, str]]:
    """The exceptions as (key, operator, value): `values` means In, none means Exists."""
    out = set()
    for e in exceptions:
        if "namespace" in e:
            out.add(("namespace", "In", e["namespace"]))
        elif e.get("values"):
            out |= {(e["label"], "In", v) for v in e["values"]}
        elif "label" in e:
            out.add((e["label"], "Exists", ""))
    return out


def selector_for(exceptions: list[dict]) -> dict:
    """The podSelector that excludes exactly these exceptions (design, Exceptions)."""
    not_in: dict[str, set[str]] = {}
    absent = set()
    for key, op, value in atoms(exceptions):
        if op == "Exists":
            absent.add(key)
        else:
            not_in.setdefault(NAMESPACE_KEY if key == "namespace" else key, set()).add(value)
    exprs = [{"key": k, "operator": "NotIn", "values": sorted(v)} for k, v in sorted(not_in.items())]
    exprs += [{"key": k, "operator": "DoesNotExist"} for k in sorted(absent)]
    return {"matchExpressions": exprs}


def normal_selector(sel) -> list:
    if not isinstance(sel, dict) or set(sel) - {"matchExpressions"}:
        return [sel]
    return sorted(
        (e.get("key"), e.get("operator"), tuple(sorted(e.get("values") or []))) for e in sel.get("matchExpressions") or []
    )


def check_placement(deployed: dict[str, dict], vendored: dict[str, dict], enforcing: dict[str, dict], entries: dict) -> list[str]:
    """Enforcement only in platform/tetragon/enforce/, each policy there with an entry, each entry a policy."""
    msgs = []
    for name, policy in sorted(deployed.items()):
        bad = actions(policy) & ENFORCEMENT
        if bad and name not in enforcing:
            msgs.append(f"TracingPolicy {name} has enforcement actions {sorted(bad)} outside platform/tetragon/enforce/")
    for name, policy in sorted(vendored.items()):
        bad = actions(policy) & ENFORCEMENT
        if bad:
            msgs.append(f"vendored TracingPolicy {name} has enforcement actions {sorted(bad)}")
    for name in sorted(set(enforcing) - set(entries)):
        msgs.append(f"{name}: no entry in platform/tetragon/enforce/exceptions.yaml")
    for name in sorted(set(entries) - set(enforcing)):
        msgs.append(f"exceptions.yaml: {name} is not a TracingPolicy in platform/tetragon/enforce/")
    return msgs


def check_entry(name: str, entry: dict, policy: dict) -> list[str]:
    """One enforcing policy against its exceptions.yaml entry (Requirement 7.2, 7.3)."""
    msgs = [f"{name}: exceptions.yaml entry has no {k}" for k in ENTRY_KEYS if not entry.get(k)]
    action, page, mitre = entry.get("action"), entry.get("page"), entry.get("mitre")
    if action and action not in ENFORCING_ACTIONS:
        msgs.append(f"{name}: action {action!r}, want Sigkill or Override")
    if page and page != "human":
        msgs.append(f"{name}: page {page!r}, want human (a review-class block needs its own alert, RuntimeBlockedReview)")
    if mitre and not MITRE.match(str(mitre)):
        msgs.append(f"{name}: MITRE {mitre}")
    exceptions = entry.get("exceptions") or []
    for i, e in enumerate(exceptions):
        what = e.get("namespace") or e.get("label") or f"#{i}"
        if ("namespace" in e) == ("label" in e):
            msgs.append(f"{name}: exception {what} needs exactly one of label or namespace")
        if not str(e.get("reason") or "").strip():
            msgs.append(f"{name}: exception {what} has no reason")
        metric = e.get("metric")
        if not isinstance(metric, list) or not metric or not all(isinstance(m, str) and m.strip() for m in metric):
            msgs.append(f"{name}: exception {what} has no metric matchers")
    for key, op, value in sorted(BASELINE - atoms(exceptions)):
        msgs.append(f"{name}: missing baseline exception {key} {op} {value}".rstrip())
    if entry.get("file") and policy.get("_file") != entry["file"]:
        msgs.append(f"{name}: defined in {policy.get('_file')}, exceptions.yaml says {entry['file']}")
    if policy.get("kind") != "TracingPolicy":
        msgs.append(f"{name}: kind {policy.get('kind')}, want TracingPolicy")
    spec = policy.get("spec") or {}
    if "hostSelector" in spec:
        msgs.append(f"{name}: has a hostSelector; an enforcing policy applies to pods only")
    modes = [o.get("value") for o in spec.get("options") or [] if o.get("name") == "policy-mode"]
    if modes not in (["monitor"], ["enforce"]):
        msgs.append(f"{name}: spec.options policy-mode is {modes}, want monitor or enforce")
    want = selector_for(exceptions)
    if normal_selector(spec.get("podSelector")) != normal_selector(want):
        msgs.append(f"{name}: podSelector differs from its exceptions, want {json.dumps(want)}")
    hooks = {f"kprobe:{k.get('call')}" for k in spec.get("kprobes") or []}
    hooks |= {f"lsm:{h.get('hook')}" for h in spec.get("lsmhooks") or []}
    if entry.get("hook") and entry["hook"] not in hooks:
        msgs.append(f"{name}: hook {entry['hook']} not in the policy ({sorted(hooks)})")
    found = actions(spec)
    if action and found - {"Post"} != {action}:
        msgs.append(f"{name}: actions {sorted(found)}, want {action} (and Post at most)")
    return msgs


def check_alert(name: str, entry: dict, rules: list[dict], tests: list[dict]) -> list[str]:
    """A RuntimeBlocked rule and a promtool case for one enforcing policy (Requirement 7.4)."""
    msgs = []
    mine = [r for r in rules if r.get("alert") == "RuntimeBlocked" and f'policy="{name}"' in r.get("expr", "")]
    if not mine:
        msgs.append(f'{name}: no RuntimeBlocked rule selecting policy="{name}"')
    for r in mine:
        labels = r.get("labels") or {}
        if labels.get("action") != entry.get("page"):
            msgs.append(f"{name}: RuntimeBlocked action {labels.get('action')!r}, exceptions.yaml page {entry.get('page')!r}")
        if labels.get("mitre_technique") != entry.get("mitre"):
            msgs.append(f"{name}: RuntimeBlocked mitre_technique {labels.get('mitre_technique')!r}, exceptions.yaml mitre {entry.get('mitre')!r}")
    cases = [
        a
        for t in tests
        for c in t.get("tests") or []
        for rt in c.get("alert_rule_test") or []
        if rt.get("alertname") == "RuntimeBlocked"
        for a in rt.get("exp_alerts") or []
        if (a.get("exp_labels") or {}).get("policy") == name
    ]
    if not cases:
        msgs.append(f"{name}: no promtool case in tests/prometheus/tetragon_test.yaml expecting RuntimeBlocked")
    return msgs


def alert_rules() -> list[dict]:
    return [r for d in docs(ALERTS) if d.get("kind") == "PrometheusRule" for g in d["spec"]["groups"] for r in g["rules"]]


def test_actions_finds_nested_enforcement():
    policy = {"spec": {"kprobes": [{"selectors": [{"matchActions": [{"action": "Post"}, {"action": "Sigkill"}]}]}]}}
    assert actions(policy) & ENFORCEMENT == {"Sigkill"}


def test_enforcement_only_in_enforce_dir():
    msgs = check_placement(deployed_policies(), policies_in(TETRAGON), policies_in(ENFORCE), exception_entries())
    assert not msgs, "\n".join(msgs)


def test_exceptions_file_has_policies():
    (doc,) = docs(EXCEPTIONS)
    assert "policies" in doc, "platform/tetragon/enforce/exceptions.yaml: no `policies` key"


def test_enforcing_policies_checked():
    enforcing, rules, tests = policies_in(ENFORCE), alert_rules(), docs(PROMTOOL_TESTS)
    msgs = []
    for name, entry in sorted(exception_entries().items()):
        if name in enforcing:
            msgs += check_entry(name, entry, enforcing[name]) + check_alert(name, entry, rules, tests)
    assert not msgs, "\n".join(msgs)


# Unit tests of the checks: a valid enforcing policy, then one break each.
def good_exceptions() -> list[dict]:
    def exc(**kw):
        return kw | {"metric": ['namespace="x"'], "reason": "r"}

    return [
        exc(namespace="kube-system"),
        exc(namespace="tetragon"),
        exc(label="cnpg.io/cluster"),
        exc(label="app.kubernetes.io/name", values=["cloudnative-pg"]),
        exc(label="app.kubernetes.io/name", values=["democratic-csi"]),
        exc(label="app", values=["barman-cloud"]),
    ]


def good_fixture() -> tuple[dict, dict, list[dict], list[dict]]:
    entry = {
        "file": "block-userns.yaml",
        "hook": "kprobe:create_user_ns",
        "action": "Sigkill",
        "page": "human",
        "mitre": "T1611",
        "exceptions": good_exceptions(),
    }
    policy = {
        "kind": "TracingPolicy",
        "_file": "block-userns.yaml",
        "metadata": {"name": "homelab-block-userns"},
        "spec": {
            "options": [{"name": "policy-mode", "value": "monitor"}],
            "podSelector": selector_for(entry["exceptions"]),
            "kprobes": [{"call": "create_user_ns", "selectors": [{"matchActions": [{"action": "Sigkill"}]}]}],
        },
    }
    rules = [
        {
            "alert": "RuntimeBlocked",
            "expr": 'tetragon:policy_events:increase5m{policy="homelab-block-userns"}',
            "labels": {"action": "human", "mitre_technique": "T1611"},
        }
    ]
    tests = [{"tests": [{"alert_rule_test": [{"alertname": "RuntimeBlocked", "exp_alerts": [{"exp_labels": {"policy": "homelab-block-userns"}}]}]}]}]
    return entry, policy, rules, tests


def test_selector_for_renders_the_design_example():
    assert normal_selector(selector_for(good_exceptions())) == [
        ("app", "NotIn", ("barman-cloud",)),
        ("app.kubernetes.io/name", "NotIn", ("cloudnative-pg", "democratic-csi")),
        ("cnpg.io/cluster", "DoesNotExist", ()),
        (NAMESPACE_KEY, "NotIn", ("kube-system", "tetragon")),
    ]


def test_good_fixture_passes():
    entry, policy, rules, tests = good_fixture()
    assert check_entry("homelab-block-userns", entry, policy) == []
    assert check_alert("homelab-block-userns", entry, rules, tests) == []


def drop_cnpg(entry, policy):
    entry["exceptions"] = [x for x in entry["exceptions"] if x.get("label") != "cnpg.io/cluster"]
    policy["spec"]["podSelector"] = selector_for(entry["exceptions"])


BROKEN_ENTRY = {
    "no CNPG exception": (drop_cnpg, "missing baseline exception cnpg.io/cluster Exists"),
    "no reason": (lambda e, p: e["exceptions"][0].pop("reason"), "exception kube-system has no reason"),
    "no metric": (lambda e, p: e["exceptions"][1].update(metric=[]), "exception tetragon has no metric matchers"),
    "page review": (lambda e, p: e.update(page="review"), "page 'review', want human"),
    "no page": (lambda e, p: e.pop("page"), "entry has no page"),
    "action Signal": (lambda e, p: e.update(action="Signal"), "action 'Signal', want Sigkill or Override"),
    "other action": (lambda e, p: e.update(action="Override"), "actions ['Sigkill'], want Override"),
    "selector differs": (lambda e, p: p["spec"]["podSelector"]["matchExpressions"].pop(), "podSelector differs from its exceptions"),
    "hostSelector": (lambda e, p: p["spec"].update(hostSelector={}), "has a hostSelector"),
    "no policy-mode": (lambda e, p: p["spec"].pop("options"), "policy-mode is [], want monitor or enforce"),
    "other hook": (lambda e, p: e.update(hook="kprobe:security_capset"), "hook kprobe:security_capset not in the policy"),
    "other file": (lambda e, p: e.update(file="other.yaml"), "exceptions.yaml says other.yaml"),
    "namespaced": (lambda e, p: p.update(kind="TracingPolicyNamespaced"), "want TracingPolicy"),
}

BROKEN_ALERT = {
    "no rule": (lambda r, t: r.clear(), 'no RuntimeBlocked rule selecting policy="homelab-block-userns"'),
    "rule action review": (lambda r, t: r[0]["labels"].update(action="review"), "RuntimeBlocked action 'review'"),
    "rule technique": (lambda r, t: r[0]["labels"].update(mitre_technique="T1068"), "RuntimeBlocked mitre_technique 'T1068'"),
    "no promtool case": (lambda r, t: t.clear(), "no promtool case"),
}


@pytest.mark.parametrize("case", sorted(BROKEN_ENTRY))
def test_check_entry_messages(case):
    entry, policy, _, _ = good_fixture()
    breaker, want = BROKEN_ENTRY[case]
    breaker(entry, policy)
    msgs = check_entry("homelab-block-userns", entry, policy)
    assert any(want in m for m in msgs), msgs


@pytest.mark.parametrize("case", sorted(BROKEN_ALERT))
def test_check_alert_messages(case):
    entry, _, rules, tests = good_fixture()
    breaker, want = BROKEN_ALERT[case]
    breaker(rules, tests)
    msgs = check_alert("homelab-block-userns", entry, rules, tests)
    assert any(want in m for m in msgs), msgs


def test_check_placement_messages():
    _, policy, _, _ = good_fixture()
    vendored = {"privileges-raise": {"spec": {"kprobes": [{"selectors": [{"matchActions": [{"action": "Override"}]}]}]}}}
    msgs = check_placement({"homelab-block-userns": policy, "x": policy}, vendored, {"homelab-block-userns": policy}, {"y": {}})
    assert msgs == [
        "TracingPolicy x has enforcement actions ['Sigkill'] outside platform/tetragon/enforce/",
        "vendored TracingPolicy privileges-raise has enforcement actions ['Override']",
        "homelab-block-userns: no entry in platform/tetragon/enforce/exceptions.yaml",
        "exceptions.yaml: y is not a TracingPolicy in platform/tetragon/enforce/",
    ]


def test_cluster_runs_every_tracing_policy():
    if not tracing_policies():
        pytest.skip("no TracingPolicy yet")
    root = TETRAGON.parent
    listed = {(root / r).resolve() for r in docs(root / "kustomization.yaml")[0]["resources"]
              if r.startswith(("policies/", "enforce/", "observe/", "canary/"))}
    files = {p.resolve() for d in (TETRAGON, ENFORCE, OBSERVE, CANARY) for p in d.rglob("*.yaml")
             if p.name not in ("controls.yaml", "exceptions.yaml")}
    assert listed == files, f"platform/tetragon/kustomization.yaml vs policies/, enforce/, observe/ and canary/: {sorted(str(p) for p in listed ^ files)}"


def test_tracing_policies_mapped():
    policies = tracing_policies()
    if not policies:
        pytest.skip("no TracingPolicy yet")
    controls = docs(TETRAGON / "controls.yaml")[0]["policies"]
    assert set(policies) == set(controls), f"controls.yaml vs TracingPolicies: {sorted(set(policies) ^ set(controls))}"
    for name, entry in controls.items():
        assert MITRE.match(entry["mitre"]), f"{name}: MITRE {entry['mitre']}"
        assert "DE.CM-09" in entry["csf"], f"{name}: CSF must include DE.CM-09"
        assert (TETRAGON / entry["file"]).is_file(), f"{name}: no file {entry['file']}"
        calls = {k.get("call") for k in policies[name].get("spec", {}).get("kprobes", [])}
        for hook, technique in entry.get("hooks", {}).items():
            assert hook in calls, f"{name}: no kprobe {hook}"
            assert MITRE.match(technique), f"{name}/{hook}: MITRE {technique}"


def route_headers(name: str) -> dict[str, str]:
    (route,) = [d for d in docs(REPO / "apps" / "website" / "httproute.yaml") if d["kind"] == "HTTPRoute" and d["metadata"]["name"] == name]
    (rule,) = route["spec"]["rules"]
    (f,) = [f for f in rule["filters"] if f["type"] == "ResponseHeaderModifier"]
    return {h["name"].lower(): h["value"] for h in f["responseHeaderModifier"]["set"]}


def test_charts_route_headers_match_website():
    """charts.nedsi.io has the website headers; its CSP adds media-src 'self' and nothing else (first-party-sites 1.9)."""
    website, charts = route_headers("website"), route_headers("website-charts")
    assert set(website) == set(charts)
    for name, value in website.items():
        if name != "content-security-policy":
            assert charts[name] == value, f"{name}: charts {charts[name]!r}, website {value!r}"
    csp = website["content-security-policy"]
    assert "media-src" not in csp
    assert "img-src 'self';" in csp
    assert charts["content-security-policy"] == csp.replace("img-src 'self';", "img-src 'self'; media-src 'self';")


# tetragon.Filter fields (api/v1/tetragon/events.proto): an unknown one stops the agent.
FILTER_FIELDS = {
    "binary_regex", "namespace", "health_check", "pid", "pid_set", "event_set", "pod_regex",
    "arguments_regex", "labels", "policy_names", "capabilities", "parent_binary_regex",
    "cel_expression", "parent_arguments_regex", "container_id", "in_init_tree",
    "ancestor_binary_regex", "container_name_regex", "namespace_regex",
}
REGEX_FIELDS = {k for k in FILTER_FIELDS if k.endswith("_regex")}


def export_deny_list() -> list[dict]:
    """The filters as Tetragon reads them: a stream of JSON objects."""
    text = docs(REPO / "platform" / "tetragon" / "values.yaml")[0]["tetragon"]["exportDenyList"]
    decoder, rest, out = json.JSONDecoder(), text.strip(), []
    while rest:
        obj, end = decoder.raw_decode(rest)
        out.append(obj)
        rest = rest[end:].lstrip()
    return out


def test_export_deny_list_keeps_detections():
    """The export drops only host exec, host runc's privileges-raise, the /proc snapshot and exact polling loops (#2165)."""
    for f in export_deny_list():
        assert set(f) <= FILTER_FIELDS, f"unknown filter field(s) {sorted(set(f) - FILTER_FIELDS)} in {f}"
        for key in REGEX_FIELDS & set(f):
            for pattern in f[key]:
                re.compile(pattern)
                assert pattern.startswith("^") and pattern.endswith("$"), f"{key} {pattern!r}: anchor it"
        if f == {"health_check": True}:
            continue
        events = set(f.get("event_set", []))
        assert events in ({"PROCESS_EXEC"}, {"PROCESS_KPROBE"}), f"one event type per line: {f}"
        if events == {"PROCESS_KPROBE"}:
            # Only host runc's own setuid/setgid/capset: every alert allowlists it.
            assert f == {"event_set": ["PROCESS_KPROBE"], "policy_names": ["privileges-raise"],
                         "namespace": [""], "binary_regex": ["^/usr/bin/runc$"]}, f
        elif "cel_expression" in f:
            # The agent's start-up snapshot of running processes (#2181).
            assert f == {"event_set": ["PROCESS_EXEC"],
                         "cel_expression": ["process_exec.process.flags.contains('procFS')"]}, f
        elif "binary_regex" in f:
            assert "parent_binary_regex" in f, f"exec filter without a parent: {f}"
        else:
            assert f == {"event_set": ["PROCESS_EXEC"], "namespace": ["", "kube-system", "tetragon"]}, f


def test_export_stdout_starts_at_end():
    """A new export-stdout sidecar ships only lines written after it starts (#2181)."""
    stdout = docs(REPO / "platform" / "tetragon" / "values.yaml")[0]["export"]["stdout"]
    assert stdout["commandOverride"] == ["/bin/sh", "-c", 'exec /usr/bin/tail -q -n 0 -F "$@" 2> /dev/null',
                                         "hubble-export-stdout"]
    assert not stdout.get("argsOverride"), "the chart's default args pass the export file as $1"
