"""Canary tokens: the repository agrees with decoys.yaml (spec canary-tokens).

platform/canary-tokens/decoys.yaml lists the canaries, their decoys and
plants and the only files that may name a decoy. CI checks, over git:

- the schema of decoys.yaml (design, Input validation);
- every plant: a rendered workload (Immich: its chart values) whose pod has
  the canary label, the decoy token volume (mode 0644) mounted read-only at
  the token path in the planted container, and no automounted token;
- no manifest under deploy/ and no script under scripts/ names a decoy
  outside `allowed_refs` (Requirement 6.2);
- no RoleBinding or ClusterRoleBinding under deploy/ names a decoy
  ServiceAccount, no pod template runs as one, and each decoy
  ServiceAccount sets automountServiceAccountToken: false (7.1, 7.2);
- CanaryDetectionBlind has one drill-stale `absent` term per canary,
  labelled with it (4.8), and, while a canary has an IAM user, an `aws`
  reason with `absent(aws_canary_configured)`;
- bootstrap/aws-backup gives the decoy IAM user one access key and no
  policy, group, login or other credential (7.3).

Each check is a function, tested on fixtures here so it can fail, then run
on the repository.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts" / "ci"))
import repo_policy  # noqa: E402  (scripts/ci is not a package)

DECOYS = REPO / "platform" / "canary-tokens" / "decoys.yaml"
RULES = REPO / "platform" / "kube-prometheus-stack" / "routes" / "canary-alerts.yaml"
NAMESPACES = REPO / "infrastructure" / "namespaces" / "namespaces.yaml"

ID = re.compile(r"^[a-z][a-z0-9-]+$")
K8S_NAME = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
IAM_USER = re.compile(r"^[A-Za-z0-9+=,.@_-]{1,64}$")
KINDS = {"read", "write", "use"}
WORKLOAD_KINDS = {"Deployment", "StatefulSet", "DaemonSet"}
BUILTIN_NAMESPACES = {"kube-system"}
POD_KINDS = {"Pod", "Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "ReplicaSet"}


def yq_json(path: Path) -> list:
    """Every document of a YAML file, as JSON values."""
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True, capture_output=True, text=True)
    return [json.loads(line) for line in out.stdout.splitlines() if line.strip()]


def namespaces() -> set[str]:
    return {d["metadata"]["name"] for d in yq_json(NAMESPACES) if d} | BUILTIN_NAMESPACES


# --- schema -----------------------------------------------------------------

def schema_errors(spec: dict, known_ns: set[str], root: Path) -> list[str]:
    errs = []
    if set(spec) != {"canaries", "allowed_refs"}:
        errs.append(f"top-level keys {sorted(spec)}, want canaries, allowed_refs")
    seen = set()
    for c in spec.get("canaries") or []:
        cid = c.get("id", "")
        if not ID.match(cid) or cid in seen:
            errs.append(f"canary id {cid!r}: not ^[a-z][a-z0-9-]+$ or not unique")
        seen.add(cid)
        unknown = set(c) - {"id", "kinds", "wait_minutes", "serviceaccounts", "secrets", "plants", "iam_user",
                            "drill_job"}
        if unknown:
            errs.append(f"{cid}: unknown keys {sorted(unknown)}")
        kinds = c.get("kinds") or []
        if not kinds or not set(kinds) <= KINDS:
            errs.append(f"{cid}: kinds {kinds}, want a non-empty subset of {sorted(KINDS)}")
        wm = c.get("wait_minutes", 10)
        if not isinstance(wm, int) or not 1 <= wm <= 120:
            errs.append(f"{cid}: wait_minutes {wm!r}, want 1 to 120")
        for key, fields in (("serviceaccounts", {"namespace", "name"}),
                            ("secrets", {"namespace", "name", "watched"}),
                            ("plants", {"namespace", "kind", "workload", "container"})):
            for item in c.get(key) or []:
                if set(item) != fields:
                    errs.append(f"{cid}: {key} entry {item}, want keys {sorted(fields)}")
                    continue
                if item["namespace"] not in known_ns:
                    errs.append(f"{cid}: namespace {item['namespace']} is not in infrastructure/namespaces/")
                for f in fields - {"namespace", "watched", "kind"}:
                    if not K8S_NAME.match(str(item[f])):
                        errs.append(f"{cid}: {key} {f} {item[f]!r} is not a Kubernetes name")
                if key == "secrets" and not isinstance(item["watched"], bool):
                    errs.append(f"{cid}: secret {item['name']}: watched must be true or false")
                if key == "plants" and item["kind"] not in WORKLOAD_KINDS:
                    errs.append(f"{cid}: plant kind {item['kind']}, want one of {sorted(WORKLOAD_KINDS)}")
        if "iam_user" in c and not IAM_USER.match(str(c["iam_user"])):
            errs.append(f"{cid}: iam_user {c['iam_user']!r} is not an IAM user name")
        if "drill_job" in c and not (root / str(c["drill_job"])).is_file():
            errs.append(f"{cid}: drill_job {c['drill_job']} does not exist")
    refs = spec.get("allowed_refs") or []
    if len(refs) != len(set(refs)):
        errs.append("allowed_refs has duplicates")
    for ref in refs:
        if not str(ref).startswith(("deploy/", "scripts/")) or not (root / str(ref)).is_file():
            errs.append(f"allowed_refs {ref}: not an existing file under deploy/ or scripts/")
    return errs


PLANT_LABEL = ("homelab.lilalala.com/canary", "plant")
TOKEN_DIR = "/var/run/secrets/kubernetes.io/serviceaccount"
TOKEN_MODE = 0o644  # a real automounted token's; stricter would hide reads from Tetragon


def plant_errors(spec: dict, docs: list[dict]) -> list[str]:
    """Every plant names a rendered workload and one of its containers, planted."""
    by_key = {(d.get("kind"), (d.get("metadata") or {}).get("namespace"), (d.get("metadata") or {}).get("name")): d
              for d in docs if isinstance(d, dict)}
    errs = []
    for c in spec.get("canaries") or []:
        secrets = {(s["namespace"], s["name"]) for s in c.get("secrets") or []}
        for p in c.get("plants") or []:
            where = f"{c['id']}: plant {p['namespace']}/{p['workload']}"
            d = by_key.get((p["kind"], p["namespace"], p["workload"]))
            if d is None:
                errs.append(f"{c['id']}: plant {p['kind']} {p['namespace']}/{p['workload']} is not under deploy/")
                continue
            ps = pod_spec(d)
            container = next((x for x in ps.get("containers") or [] if x.get("name") == p["container"]), None)
            if container is None:
                errs.append(f"{where} has no container {p['container']}")
                continue
            labels = (((d.get("spec") or {}).get("template") or {}).get("metadata") or {}).get("labels") or {}
            if labels.get(PLANT_LABEL[0]) != PLANT_LABEL[1]:
                errs.append(f"{where}: pod label {PLANT_LABEL[0]}: {PLANT_LABEL[1]} missing")
            if ps.get("automountServiceAccountToken") is not False:
                errs.append(f"{where}: automountServiceAccountToken must be false (the token path holds the decoy)")
            mounts = [m for m in container.get("volumeMounts") or [] if m.get("mountPath") == TOKEN_DIR]
            if len(mounts) != 1 or mounts[0].get("readOnly") is not True:
                errs.append(f"{where}: want one readOnly mount at {TOKEN_DIR} in {p['container']}")
                continue
            vol = next((v for v in ps.get("volumes") or [] if v.get("name") == mounts[0].get("name")), {})
            sec = vol.get("secret") or {}
            if (p["namespace"], sec.get("secretName")) not in secrets:
                errs.append(f"{where}: the volume at {TOKEN_DIR} is not a decoy Secret of {c['id']}")
            elif sec.get("defaultMode") != TOKEN_MODE:
                errs.append(f"{where}: defaultMode {sec.get('defaultMode')}, want 0644 ({TOKEN_MODE})")
    return errs


def helm_plant_errors(spec: dict, values: dict, namespace: str) -> list[str]:
    """Immich's plant, from its chart values (bjw-s common, server controller).

    The chart is not rendered under deploy/; the live drill proves the render.
    """
    errs = []
    for c in spec.get("canaries") or []:
        secrets = {s["name"] for s in c.get("secrets") or [] if s["namespace"] == namespace}
        for p in c.get("plants") or []:
            if p["namespace"] != namespace:
                continue
            server = values.get("server") or {}
            pod = (((server.get("controllers") or {}).get("main") or {}).get("pod") or {})
            if (pod.get("labels") or {}).get(PLANT_LABEL[0]) != PLANT_LABEL[1]:
                errs.append(f"{c['id']}: {namespace} values: server pod label {PLANT_LABEL[0]} missing")
            planted = [v for v in (server.get("persistence") or {}).values()
                       if isinstance(v, dict) and v.get("type") == "secret" and v.get("name") in secrets]
            if len(planted) != 1:
                errs.append(f"{c['id']}: {namespace} values: want one server persistence entry of a decoy Secret")
                continue
            v = planted[0]
            if v.get("defaultMode") != TOKEN_MODE:
                errs.append(f"{c['id']}: {namespace} values: defaultMode {v.get('defaultMode')}, want 0644")
            if v.get("globalMounts") != [{"path": TOKEN_DIR, "readOnly": True}]:
                errs.append(f"{c['id']}: {namespace} values: want globalMounts [{TOKEN_DIR}, readOnly]")
    return errs


# --- references -------------------------------------------------------------

def decoy_names(spec: dict) -> dict[str, str]:
    """Decoy object and user names -> canary id."""
    names = {}
    for c in spec.get("canaries") or []:
        for key in ("serviceaccounts", "secrets"):
            for item in c.get(key) or []:
                names[item["name"]] = c["id"]
        if c.get("iam_user"):
            names[c["iam_user"]] = c["id"]
    return names


def reference_errors(root: Path, names: dict[str, str], allowed: list[str]) -> list[str]:
    """Files under deploy/ and scripts/ that name a decoy, outside `allowed`."""
    if not names:
        return []
    pattern = re.compile(r"(?<![A-Za-z0-9_-])(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
                         + r")(?![A-Za-z0-9_-])")
    errs = []
    for top in ("deploy", "scripts"):
        for p in sorted((root / top).rglob("*")):
            rel = p.relative_to(root).as_posix()
            if not p.is_file() or rel in allowed:
                continue
            try:
                text = p.read_text()
            except UnicodeDecodeError:
                continue
            for m in sorted(set(pattern.findall(text))):
                errs.append(f"{rel} names the decoy {m} of {names[m]}: add it to allowed_refs or remove it")
    return errs


# --- RBAC -------------------------------------------------------------------

def pod_spec(doc: dict) -> dict:
    spec = doc.get("spec") or {}
    if doc.get("kind") == "Pod":
        return spec
    if doc.get("kind") == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    return (spec.get("template") or {}).get("spec") or {}


def rbac_errors(docs: list[dict], sas: set[tuple[str, str]]) -> list[str]:
    errs = []
    for d in docs:
        if not isinstance(d, dict):
            continue
        kind, meta = d.get("kind"), d.get("metadata") or {}
        where = f"{kind} {meta.get('namespace', '')}/{meta.get('name')}"
        if kind in ("RoleBinding", "ClusterRoleBinding"):
            for s in d.get("subjects") or []:
                if s.get("kind") == "ServiceAccount" and (s.get("namespace"), s.get("name")) in sas:
                    errs.append(f"{where} binds the decoy ServiceAccount {s.get('namespace')}/{s.get('name')}")
        elif kind in POD_KINDS:
            sa = pod_spec(d).get("serviceAccountName") or pod_spec(d).get("serviceAccount")
            if (meta.get("namespace"), sa) in sas:
                errs.append(f"{where} runs as the decoy ServiceAccount {sa}")
        elif kind == "ServiceAccount" and (meta.get("namespace"), meta.get("name")) in sas:
            if d.get("automountServiceAccountToken") is not False:
                errs.append(f"{where}: a decoy must set automountServiceAccountToken: false")
    return errs


AWS_BACKUP = REPO / "bootstrap" / "aws-backup"
CANARY_IAM_USER = "ned-si-homelab-backups-admin"
# Everything that would give the decoy IAM user a permission, a group, a
# login or another credential (7.3).
IAM_ATTACH_TYPES = ("aws_iam_user_policy", "aws_iam_user_policy_attachment", "aws_iam_policy_attachment",
                    "aws_iam_user_group_membership", "aws_iam_group_membership", "aws_iam_user_login_profile",
                    "aws_iam_user_ssh_key", "aws_iam_service_specific_credential", "aws_iam_signing_certificate")


def tofu_guard_errors(texts: dict[str, str]) -> list[str]:
    """The decoy user aws_iam_user.canary has one access key and nothing else.

    A block refers to it by `aws_iam_user.canary`, its name expression or the
    name itself; comments do not count."""
    def blocks(rtype: str, name: str = r'[^"]+') -> list[tuple[str, str]]:
        return [(f, re.sub(r"(#|//).*$", "", b, flags=re.M)) for f, t in texts.items()
                for b in repo_policy.hcl_blocks(t, rf'resource\s+"{rtype}"\s+"{name}"')]

    users = blocks("aws_iam_user", "canary")
    if len(users) != 1:
        return [f"want one resource aws_iam_user.canary, got {len(users)}"]
    body = users[0][1]
    name = re.search(r'^\s*name\s*=\s*("[^"\n]+")', body, re.M)
    if not name or re.search(r"^\s*(count|for_each)\s*=", body, re.M):
        return ["aws_iam_user.canary: want a quoted name and no count or for_each"]
    refers = re.compile(r"aws_iam_user\.canary\b|" + re.escape(name.group(1)) + "|" + re.escape(CANARY_IAM_USER))
    errs = [f"{f}: a {rtype} refers to the decoy user aws_iam_user.canary"
            for rtype in IAM_ATTACH_TYPES for f, b in blocks(rtype) if refers.search(b)]
    keys = [b for _, b in blocks("aws_iam_access_key") if refers.search(b)]
    if len(keys) != 1 or re.search(r"^\s*(count|for_each)\s*=", keys[0], re.M):
        errs.append(f"want exactly one aws_iam_access_key for aws_iam_user.canary, without count or for_each, "
                    f"got {len(keys)}")
    return errs


def deploy_docs(names: list[str]) -> list[dict]:
    """The deploy/ objects of every file that mentions one of `names`."""
    if not names:
        return []
    docs = []
    for p in sorted((REPO / "deploy").rglob("*.yaml")):
        text = p.read_text()
        if any(n in text for n in names):
            docs.extend(d for d in yq_json(p) if d)
    return docs


# --- the drill-stale terms --------------------------------------------------

ABSENT = re.compile(r'label_replace\(\s*absent\(\s*kube_configmap_created\{namespace="monitoring",\s*'
                    r'configmap="canary-drill-([a-z0-9-]+)"\}\s*\),\s*"canary",\s*"([a-z0-9-]+)",\s*"",\s*""\s*\)')
STALE = re.compile(r'kube_configmap_created\{namespace="monitoring",\s*configmap=~"canary-drill-\.\+"\}\)\s*>\s*8640000')


def drill_stale_errors(rules: list[dict], ids: list[str]) -> list[str]:
    stale = [r for r in rules if r.get("alert") == "CanaryDetectionBlind"
             and (r.get("labels") or {}).get("reason") == "drill-stale"]
    if len(stale) != 1:
        return [f"want one CanaryDetectionBlind rule with reason drill-stale, got {len(stale)}"]
    expr = stale[0]["expr"]
    errs = [] if STALE.search(expr) else ["drill-stale: no term for a marker older than 100 days"]
    terms = ABSENT.findall(expr)
    for marker, label in terms:
        if marker != label:
            errs.append(f"drill-stale: the absent term of canary-drill-{marker} is labelled canary={label}")
    got = sorted(m for m, _ in terms)
    if got != sorted(ids):
        errs.append(f"drill-stale: absent terms for {got}, want one per canary of decoys.yaml: {sorted(ids)}")
    return errs


def aws_blind_errors(rules: list[dict], spec: dict) -> list[str]:
    """While a canary has an IAM user, the aws reason fires when the exporter is gone."""
    if not any(c.get("iam_user") for c in spec.get("canaries") or []):
        return []
    aws = [r for r in rules if r.get("alert") == "CanaryDetectionBlind"
           and (r.get("labels") or {}).get("reason") == "aws"]
    if len(aws) != 1:
        return [f"want one CanaryDetectionBlind rule with reason aws, got {len(aws)}"]
    if not re.search(r"absent\(\s*aws_canary_configured\s*\)", aws[0]["expr"]):
        return ["CanaryDetectionBlind reason aws: no absent(aws_canary_configured) term"]
    return []


def alert_rules() -> list[dict]:
    return [r for d in yq_json(RULES) if d for g in d["spec"]["groups"] for r in g["rules"]]


# --- fixtures ---------------------------------------------------------------

def fixture_spec(**canary) -> dict:
    c = {"id": "kube-token", "kinds": ["read", "use"],
         "serviceaccounts": [{"namespace": "kube-system", "name": "decoy-sa"}],
         "secrets": [{"namespace": "kube-system", "name": "decoy-sa-token", "watched": True}]}
    c.update(canary)
    return {"canaries": [c], "allowed_refs": []}


def test_schema_fixture_ok(tmp_path):
    assert schema_errors(fixture_spec(), {"monitoring"} | BUILTIN_NAMESPACES, tmp_path) == []


@pytest.mark.parametrize("change, want", [
    ({"id": "Kube_Token"}, "not ^[a-z]"),
    ({"kinds": ["peek"]}, "kinds"),
    ({"kinds": []}, "kinds"),
    ({"wait_minutes": 0}, "wait_minutes"),
    ({"serviceaccounts": [{"namespace": "nowhere", "name": "x"}]}, "namespace nowhere"),
    ({"secrets": [{"namespace": "kube-system", "name": "x"}]}, "want keys"),
    ({"secrets": [{"namespace": "kube-system", "name": "x", "watched": "yes"}]}, "watched must be"),
    ({"plants": [{"namespace": "kube-system", "kind": "Pod", "workload": "w", "container": "c"}]}, "plant kind"),
    ({"iam_user": "has space"}, "iam_user"),
    ({"drill_job": "missing.yaml"}, "drill_job"),
    ({"extra": 1}, "unknown keys"),
])
def test_schema_fixture_errors(tmp_path, change, want):
    errs = schema_errors(fixture_spec(**change), BUILTIN_NAMESPACES, tmp_path)
    assert any(want in e for e in errs), errs


def test_schema_refs(tmp_path):
    spec = fixture_spec()
    spec["allowed_refs"] = ["docs/x.md", "scripts/missing.sh"]
    errs = schema_errors(spec, BUILTIN_NAMESPACES, tmp_path)
    assert sum("allowed_refs" in e for e in errs) == 2, errs
    spec = fixture_spec()
    spec["allowlist"] = []
    assert any("top-level keys" in e for e in schema_errors(spec, BUILTIN_NAMESPACES, tmp_path))


def planted(name: str, label: bool = True, mode: int = 0o644, read_only: bool = True, automount=False,
            secret: str = "decoy-pod-token") -> dict:
    return {"kind": "Deployment", "metadata": {"namespace": "mealie", "name": name},
            "spec": {"template": {
                "metadata": {"labels": {"homelab.lilalala.com/canary": "plant"} if label else {}},
                "spec": {"automountServiceAccountToken": automount,
                         "volumes": [{"name": "canary-token", "secret": {"secretName": secret, "defaultMode": mode}}],
                         "containers": [{"name": name, "volumeMounts": [
                             {"name": "canary-token", "mountPath": TOKEN_DIR, "readOnly": read_only}]}]}}}}


def test_plant_fixture():
    def spec_for(*workloads):
        return fixture_spec(secrets=[{"namespace": "mealie", "name": "decoy-pod-token", "watched": False}],
                            plants=[{"namespace": ns, "kind": "Deployment", "workload": w, "container": c}
                                    for ns, w, c in workloads])
    spec = spec_for(("mealie", "ok", "ok"), ("mealie", "ok", "x"), ("books", "gone", "c"))
    errs = plant_errors(spec, [planted("ok")])
    assert len(errs) == 2 and "no container x" in errs[0] and "books/gone" in errs[1], errs
    for doc, want in ((planted("a", label=False), "pod label"), (planted("a", mode=0o600), "defaultMode 384"),
                      (planted("a", read_only=False), "readOnly mount"), (planted("a", automount=None), "automount"),
                      (planted("a", secret="real"), "not a decoy Secret")):
        errs = plant_errors(spec_for(("mealie", "a", "a")), [doc])
        assert len(errs) == 1 and want in errs[0], (want, errs)


def test_helm_plant_fixture():
    spec = fixture_spec(secrets=[{"namespace": "immich", "name": "decoy-pod-token", "watched": False}],
                        plants=[{"namespace": "immich", "kind": "Deployment", "workload": "immich-server",
                                 "container": "main"}])
    good = {"server": {"controllers": {"main": {"pod": {"labels": {"homelab.lilalala.com/canary": "plant"}}}},
                       "persistence": {"canary-token": {"type": "secret", "name": "decoy-pod-token", "defaultMode": 0o644,
                                                        "globalMounts": [{"path": TOKEN_DIR, "readOnly": True}]}}}}
    assert helm_plant_errors(spec, good, "immich") == []
    bad = json.loads(json.dumps(good))
    bad["server"]["controllers"]["main"]["pod"]["labels"] = {}
    bad["server"]["persistence"]["canary-token"]["defaultMode"] = 0o400
    errs = helm_plant_errors(spec, bad, "immich")
    assert len(errs) == 2 and "label" in errs[0] and "defaultMode" in errs[1], errs
    assert "want one server persistence" in helm_plant_errors(spec, {"server": {}}, "immich")[1]


def test_reference_fixture(tmp_path):
    (tmp_path / "deploy" / "a").mkdir(parents=True)
    (tmp_path / "scripts").mkdir()
    (tmp_path / "deploy" / "a" / "secret-x.yaml").write_text("name: decoy-sa-token\n")
    (tmp_path / "deploy" / "a" / "other.yaml").write_text("name: decoy-sa-token-2 and not-decoy-sa\n")
    (tmp_path / "scripts" / "ok.sh").write_text("kubectl get secret decoy-sa-token\n")
    (tmp_path / "scripts" / "bad.sh").write_text("kubectl get sa decoy-sa\n")
    names = decoy_names(fixture_spec(iam_user="decoy-user"))
    assert names == {"decoy-sa": "kube-token", "decoy-sa-token": "kube-token", "decoy-user": "kube-token"}
    errs = reference_errors(tmp_path, names, ["scripts/ok.sh"])
    assert errs == [
        "deploy/a/secret-x.yaml names the decoy decoy-sa-token of kube-token: add it to allowed_refs or remove it",
        "scripts/bad.sh names the decoy decoy-sa of kube-token: add it to allowed_refs or remove it",
    ]


def test_rbac_fixture():
    sas = {("kube-system", "decoy-sa")}
    docs = [
        {"kind": "ClusterRoleBinding", "metadata": {"name": "b"},
         "subjects": [{"kind": "ServiceAccount", "namespace": "kube-system", "name": "decoy-sa"}]},
        {"kind": "RoleBinding", "metadata": {"namespace": "kube-system", "name": "ok"},
         "subjects": [{"kind": "ServiceAccount", "namespace": "other", "name": "decoy-sa"}]},
        {"kind": "CronJob", "metadata": {"namespace": "kube-system", "name": "c"},
         "spec": {"jobTemplate": {"spec": {"template": {"spec": {"serviceAccountName": "decoy-sa"}}}}}},
        {"kind": "ServiceAccount", "metadata": {"namespace": "kube-system", "name": "decoy-sa"}},
        {"kind": "ServiceAccount", "metadata": {"namespace": "kube-system", "name": "decoy-sa"},
         "automountServiceAccountToken": False},
    ]
    errs = rbac_errors(docs, sas)
    assert len(errs) == 3, errs
    assert "binds the decoy" in errs[0] and "runs as the decoy" in errs[1] and "automount" in errs[2]


def test_drill_stale_fixture():
    base = ('label_replace(min by (configmap) (time() - kube_configmap_created{namespace="monitoring", '
            'configmap=~"canary-drill-.+"}) > 8640000, "canary", "$1", "configmap", "canary-drill-(.+)")')
    term = ('label_replace(absent(kube_configmap_created{namespace="monitoring", configmap="canary-drill-%s"}), '
            '"canary", "%s", "", "")')

    def rule(expr: str) -> list[dict]:
        return [{"alert": "CanaryDetectionBlind", "labels": {"reason": "drill-stale"}, "expr": expr}]

    assert drill_stale_errors(rule(base), []) == []
    assert drill_stale_errors(rule(base + " or " + term % ("kube-token", "kube-token")), ["kube-token"]) == []
    assert "want one per canary" in drill_stale_errors(rule(base), ["kube-token"])[0]
    assert "labelled canary=pod-token" in drill_stale_errors(
        rule(base + " or " + term % ("kube-token", "pod-token")), ["kube-token"])[0]
    assert "older than 100 days" in drill_stale_errors(rule(term % ("a-b", "a-b")), ["a-b"])[0]
    assert "got 0" in drill_stale_errors([], [])[0]


def test_aws_blind_fixture():
    def rule(expr: str) -> list[dict]:
        return [{"alert": "CanaryDetectionBlind", "labels": {"reason": "aws"}, "expr": expr}]

    with_user = fixture_spec(iam_user="decoy-user")
    good = "aws_canary_configured == 0 or absent(aws_canary_configured)"
    assert aws_blind_errors(rule(good), with_user) == []
    assert aws_blind_errors([], fixture_spec()) == []
    assert "got 0" in aws_blind_errors([], with_user)[0]
    assert "no absent" in aws_blind_errors(rule("aws_canary_configured == 0"), with_user)[0]


CANARY_TF = '''
resource "aws_iam_user" "restic" {
  for_each = local.restic_writers
  name     = "${var.bucket_name}-restic-${each.key}"
}

resource "aws_iam_user_policy" "restic" {
  for_each = local.restic_writers
  user     = aws_iam_user.restic[each.key].name # not aws_iam_user.canary
}

resource "aws_iam_access_key" "restic" {
  for_each = local.restic_writers
  user     = aws_iam_user.restic[each.key].name
}

resource "aws_iam_user" "canary" {
  name = "${var.bucket_name}-admin"
}

resource "aws_iam_access_key" "canary" {
  user = aws_iam_user.canary.name
}
'''


def test_tofu_guard_fixture():
    assert tofu_guard_errors({"main.tf": CANARY_TF}) == []
    for extra, want in (
        ('resource "aws_iam_user_policy" "x" {\n  user = aws_iam_user.canary.name\n}\n', "aws_iam_user_policy"),
        ('resource "aws_iam_user_policy_attachment" "x" {\n  user = "${var.bucket_name}-admin"\n}\n',
         "aws_iam_user_policy_attachment"),
        ('resource "aws_iam_user_group_membership" "x" {\n  user = "ned-si-homelab-backups-admin"\n}\n',
         "aws_iam_user_group_membership"),
        ('resource "aws_iam_group_membership" "x" {\n  users = [aws_iam_user.canary.name]\n}\n',
         "aws_iam_group_membership"),
        ('resource "aws_iam_user_login_profile" "x" {\n  user = aws_iam_user.canary.name\n}\n', "login_profile"),
        ('resource "aws_iam_access_key" "second" {\n  user = aws_iam_user.canary.name\n}\n', "got 2"),
    ):
        errs = tofu_guard_errors({"main.tf": CANARY_TF, "extra.tf": extra})
        assert len(errs) == 1 and want in errs[0], (want, errs)
    counted = CANARY_TF.replace("user = aws_iam_user.canary.name", "count = 2\n  user  = aws_iam_user.canary.name")
    assert "without count" in tofu_guard_errors({"main.tf": counted})[0]
    no_key = CANARY_TF.replace("user = aws_iam_user.canary.name", "user = aws_iam_user.other.name")
    assert "got 0" in tofu_guard_errors({"main.tf": no_key})[0]
    assert "got 0" in tofu_guard_errors({"main.tf": CANARY_TF.replace('"canary"', '"decoy"')})[0]


# --- the repository ---------------------------------------------------------

@pytest.fixture(scope="module")
def spec() -> dict:
    return yq_json(DECOYS)[0]


def test_decoys_schema(spec):
    assert schema_errors(spec, namespaces(), REPO) == []


# Plants rendered from an upstream chart, not under deploy/: namespace -> values.
HELM_PLANTS = {"immich": REPO / "apps" / "immich" / "values.yaml"}


def test_decoys_plants(spec):
    rendered = {"canaries": [c | {"plants": [p for p in c.get("plants") or [] if p["namespace"] not in HELM_PLANTS]}
                             for c in spec["canaries"]]}
    plants = [p["workload"] for c in rendered["canaries"] for p in c["plants"]]
    assert plant_errors(rendered, deploy_docs(plants)) == []
    for ns, values in HELM_PLANTS.items():
        assert helm_plant_errors(spec, yq_json(values)[0], ns) == []


def test_no_decoy_named_outside_allowed_refs(spec):
    assert reference_errors(REPO, decoy_names(spec), spec["allowed_refs"]) == []


def test_decoys_grant_nothing(spec):
    sas = {(s["namespace"], s["name"]) for c in spec["canaries"] for s in c.get("serviceaccounts") or []}
    assert rbac_errors(deploy_docs(sorted({n for _, n in sas})), sas) == []


def test_drill_stale_term_per_canary(spec):
    assert drill_stale_errors(alert_rules(), [c["id"] for c in spec["canaries"]]) == []


def test_aws_blind_when_a_canary_has_an_iam_user(spec):
    assert aws_blind_errors(alert_rules(), spec) == []


def test_alertmanager_counts_per_receiver():
    """The drill attributes its page by receiver_name="ntfy-urgent" (exit 6 without)."""
    values = yq_json(REPO / "platform" / "kube-prometheus-stack" / "values.yaml")[0]
    assert "receiver-name-in-metrics" in (values["alertmanager"].get("enableFeatures") or [])


def test_aws_decoy_user_has_only_its_key():
    texts = {p.name: p.read_text() for p in sorted(AWS_BACKUP.glob("*.tf"))}
    assert tofu_guard_errors(texts) == []
    vars_ = (REPO / "scripts" / "ci" / "tofu-run.sh").read_text()
    assert '"bucket_name=ned-si-homelab-backups"' in vars_, "the decoy user name is <bucket_name>-admin"
