"""Canary tokens: the repository agrees with decoys.yaml (spec canary-tokens).

platform/canary-tokens/decoys.yaml lists the canaries, their decoys and
plants, the read allowlist and the only files that may name a decoy. CI
checks, over git:

- the schema of decoys.yaml (design, Input validation);
- no manifest under deploy/ and no script under scripts/ names a decoy
  outside `allowed_refs` (Requirement 6.2);
- no RoleBinding or ClusterRoleBinding under deploy/ names a decoy
  ServiceAccount, no pod template runs as one, and each decoy
  ServiceAccount sets automountServiceAccountToken: false (7.1, 7.2);
- CanaryDetectionBlind has one drill-stale `absent` term per canary,
  labelled with it (4.8);
- the audit tailer's literal decoy names and allowlist
  (platform/canary-tokens/audit/vector.yaml) match decoys.yaml.

Each check is a function, tested on fixtures here so it can fail, then run
on the repository.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DECOYS = REPO / "platform" / "canary-tokens" / "decoys.yaml"
RULES = REPO / "platform" / "kube-prometheus-stack" / "routes" / "canary-alerts.yaml"
NAMESPACES = REPO / "infrastructure" / "namespaces" / "namespaces.yaml"
AUDIT_CONFIG = REPO / "platform" / "canary-tokens" / "audit" / "vector.yaml"

ID = re.compile(r"^[a-z][a-z0-9-]+$")
K8S_NAME = re.compile(r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$")
IAM_USER = re.compile(r"^[A-Za-z0-9+=,.@_-]{1,64}$")
KINDS = {"read", "write", "use"}
VERBS = {"get", "list", "watch", "create", "patch", "update", "delete"}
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
    if set(spec) != {"canaries", "allowlist", "allowed_refs"}:
        errs.append(f"top-level keys {sorted(spec)}, want canaries, allowlist, allowed_refs")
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
    for a in spec.get("allowlist") or []:
        verbs = a.get("verbs") or []
        if not a.get("user") or not verbs or not set(verbs) <= VERBS or not str(a.get("reason") or "").strip():
            errs.append(f"allowlist entry {a}: want user, verbs within {sorted(VERBS)} and a reason")
    refs = spec.get("allowed_refs") or []
    if len(refs) != len(set(refs)):
        errs.append("allowed_refs has duplicates")
    for ref in refs:
        if not str(ref).startswith(("deploy/", "scripts/")) or not (root / str(ref)).is_file():
            errs.append(f"allowed_refs {ref}: not an existing file under deploy/ or scripts/")
    return errs


def plant_errors(spec: dict, docs: list[dict]) -> list[str]:
    """Every plant names a rendered workload and one of its containers."""
    by_key = {(d.get("kind"), (d.get("metadata") or {}).get("namespace"), (d.get("metadata") or {}).get("name")): d
              for d in docs if isinstance(d, dict)}
    errs = []
    for c in spec.get("canaries") or []:
        for p in c.get("plants") or []:
            d = by_key.get((p["kind"], p["namespace"], p["workload"]))
            if d is None:
                errs.append(f"{c['id']}: plant {p['kind']} {p['namespace']}/{p['workload']} is not under deploy/")
                continue
            names = [x.get("name") for x in pod_spec(d).get("containers") or []]
            if p["container"] not in names:
                errs.append(f"{c['id']}: plant {p['namespace']}/{p['workload']} has no container {p['container']}")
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


def alert_rules() -> list[dict]:
    return [r for d in yq_json(RULES) if d for g in d["spec"]["groups"] for r in g["rules"]]


# --- the audit tailer's filter ----------------------------------------------

CONTAINS = re.compile(r'contains\(m,\s*"([^"]+)"\)')


def vrl_map(source: str, name: str) -> dict | None:
    """The JSON object literal assigned to `name` in a VRL program."""
    m = re.search(r"^\s*" + re.escape(name) + r"\s*=\s*(\{[^}]*\})", source, re.M)
    return json.loads(m.group(1)) if m else None


def filter_errors(cfg: dict, spec: dict) -> list[str]:
    """The literal names and the allowlist of the tailer match decoys.yaml."""
    transforms = cfg.get("transforms") or {}
    route = ((transforms.get("candidates") or {}).get("route") or {}).get("decoy", "")
    source = (transforms.get("touches") or {}).get("source", "")
    want_users, want_watched, names = {}, {}, set()
    for c in spec.get("canaries") or []:
        if not c.get("plants"):
            for sa in c.get("serviceaccounts") or []:
                want_users[f"system:serviceaccount:{sa['namespace']}:{sa['name']}"] = c["id"]
        names |= {sa["name"] for sa in c.get("serviceaccounts") or []}
        for s in c.get("secrets") or []:
            if s["watched"]:
                want_watched[f"{s['namespace']}/{s['name']}"] = c["id"]
                names.add(s["name"])
    want_allow = {a["user"]: a["verbs"] for a in spec.get("allowlist") or []}
    errs = []
    for var, want in (("users", want_users), ("watched", want_watched), ("allow", want_allow)):
        got = vrl_map(source, var)
        if got != want:
            errs.append(f"touches: {var} is {got}, want {want} from decoys.yaml")
    literals = CONTAINS.findall(route)
    for n in sorted(names):
        if not any(lit in n for lit in literals):
            errs.append(f"candidates: no contains() literal matches the decoy {n}")
    for lit in literals:
        if not any(lit in n for n in names):
            errs.append(f"candidates: the literal {lit!r} names no decoy of decoys.yaml")
    return errs


# --- fixtures ---------------------------------------------------------------

def fixture_spec(**canary) -> dict:
    c = {"id": "kube-token", "kinds": ["read", "use"],
         "serviceaccounts": [{"namespace": "kube-system", "name": "decoy-sa"}],
         "secrets": [{"namespace": "kube-system", "name": "decoy-sa-token", "watched": True}]}
    c.update(canary)
    return {"canaries": [c], "allowlist": [{"user": "system:apiserver", "verbs": ["patch"], "reason": "x"}],
            "allowed_refs": []}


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


def test_schema_allowlist_and_refs(tmp_path):
    spec = fixture_spec()
    spec["allowlist"] = [{"user": "x", "verbs": ["exec"], "reason": "r"}, {"user": "y", "verbs": ["get"], "reason": " "}]
    spec["allowed_refs"] = ["docs/x.md", "scripts/missing.sh"]
    errs = schema_errors(spec, BUILTIN_NAMESPACES, tmp_path)
    assert sum("allowlist entry" in e for e in errs) == 2, errs
    assert sum("allowed_refs" in e for e in errs) == 2, errs


def test_plant_fixture():
    spec = fixture_spec(plants=[{"namespace": "mealie", "kind": "Deployment", "workload": "mealie", "container": "mealie"},
                                {"namespace": "mealie", "kind": "Deployment", "workload": "mealie", "container": "x"},
                                {"namespace": "books", "kind": "Deployment", "workload": "gone", "container": "c"}])
    docs = [{"kind": "Deployment", "metadata": {"namespace": "mealie", "name": "mealie"},
             "spec": {"template": {"spec": {"containers": [{"name": "mealie"}]}}}}]
    errs = plant_errors(spec, docs)
    assert len(errs) == 2 and "no container x" in errs[0] and "books/gone" in errs[1], errs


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


def fixture_filter(users: str, watched: str, allow: str, route: str) -> dict:
    source = f"users = {users}\nwatched = {watched}\nallow = {allow}\nallowed = array(get(allow, [user]) ?? []) ?? []\n"
    return {"transforms": {"candidates": {"route": {"decoy": route}}, "touches": {"source": source}}}


def test_filter_fixture():
    spec = fixture_spec()
    users = '{"system:serviceaccount:kube-system:decoy-sa": "kube-token"}'
    watched = '{"kube-system/decoy-sa-token": "kube-token"}'
    allow = '{"system:apiserver": [\n  "patch"]}'
    route = 'm = string(.message) ?? ""; contains(m, "decoy-sa")'
    assert filter_errors(fixture_filter(users, watched, allow, route), spec) == []
    errs = filter_errors(fixture_filter("{}", watched, '{"talos:admin": ["get"]}',
                                        'contains(m, "decoy-sa-token") || contains(m, "other")'), spec)
    assert any("users is {}" in e for e in errs), errs
    assert any("allow is" in e for e in errs), errs
    assert any("matches the decoy decoy-sa" in e for e in errs), errs
    assert any("'other' names no decoy" in e for e in errs), errs
    assert any("watched is None" in e for e in filter_errors({"transforms": {}}, spec))


# --- the repository ---------------------------------------------------------

@pytest.fixture(scope="module")
def spec() -> dict:
    return yq_json(DECOYS)[0]


def test_decoys_schema(spec):
    assert schema_errors(spec, namespaces(), REPO) == []


def test_decoys_plants(spec):
    plants = [p["workload"] for c in spec["canaries"] for p in c.get("plants") or []]
    assert plant_errors(spec, deploy_docs(plants)) == []


def test_no_decoy_named_outside_allowed_refs(spec):
    assert reference_errors(REPO, decoy_names(spec), spec["allowed_refs"]) == []


def test_decoys_grant_nothing(spec):
    sas = {(s["namespace"], s["name"]) for c in spec["canaries"] for s in c.get("serviceaccounts") or []}
    assert rbac_errors(deploy_docs(sorted({n for _, n in sas})), sas) == []


def test_audit_filter_matches_decoys(spec):
    assert filter_errors(yq_json(AUDIT_CONFIG)[0], spec) == []


def test_drill_stale_term_per_canary(spec):
    assert drill_stale_errors(alert_rules(), [c["id"] for c in spec["canaries"]]) == []


def test_alertmanager_counts_per_receiver():
    """The drill attributes its page by receiver_name="ntfy-urgent" (exit 6 without)."""
    values = yq_json(REPO / "platform" / "kube-prometheus-stack" / "values.yaml")[0]
    assert "receiver-name-in-metrics" in (values["alertmanager"].get("enableFeatures") or [])
