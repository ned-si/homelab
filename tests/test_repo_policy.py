"""scripts/ci/repo_policy.py: one fixture per rule (failing), plus clean trees (passing)."""
import copy
import json
import subprocess
import sys

import pytest

from conftest import FIXTURES, REPO, SCRIPTS, git_init, write

LAN_GONE = "192.168." + "2.0/24"
EXCLUDE = "external-dns.kubernetes.io/" + "exclude"
LEGACY_ANN_PREFIX = "external-dns." + "alpha.kubernetes.io/"


def policy(tmp_path, files=None, renders=None):
    root, out = tmp_path / "repo", tmp_path / "render"
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in (files or {"README.md": "x\n"}).items():
        write(root, rel, text)
    git_init(root)
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for app, scope, layer, ns, docs in renders or []:
        index.append({"app": app, "scope": scope, "layer": layer, "namespace": ns, "error": None,
                      "objects": len(docs), "notes": [], "kinds": {}, "children": [], "origin": "test"})
        (out / app).mkdir(parents=True, exist_ok=True)
        (out / app / "manifests.yaml").write_text("".join("---\n" + json.dumps(d) + "\n" for d in docs))
    (out / "index.json").write_text(json.dumps(index))
    r = subprocess.run([sys.executable, str(SCRIPTS / "repo_policy.py"), "--render", str(out), "--repo-root", str(root)],
                       capture_output=True, text=True)
    return r


def fails(r):
    return [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL ")]


def cronjob(name="backup", ns="mealie", suspend=True, guard=True, containers=1, mode=None,
            restic=True, guard_first=True):
    c = {"name": "backup", "image": "restic/restic:0.17.3", "command": ["/bin/sh", "-c", "run"],
         "env": [{"name": "RESTIC_REPOSITORY", "value": "s3:x"}] if restic else [{"name": "OTHER", "value": "y"}],
         "envFrom": [{"secretRef": {"name": "s3-backup"}}],
         "volumeMounts": [{"name": "data", "mountPath": "/data"}]}
    pod = {"containers": [copy.deepcopy(c) for _ in range(containers)], "initContainers": []}
    for x in pod["containers"]:
        x["securityContext"] = {"readOnlyRootFilesystem": True}
    if guard:
        g = {"name": "pending-guard", "image": c["image"], "command": ["/bin/sh", "/guard/pending-guard.sh"],
             "env": copy.deepcopy(c["env"]) + ([{"name": "GUARD_MODE", "value": mode}] if mode else []),
             "envFrom": copy.deepcopy(c["envFrom"]),
             "volumeMounts": copy.deepcopy(c["volumeMounts"]) + [{"name": "guard", "mountPath": "/guard"}]}
        pod["initContainers"].append(g)
    dump = {"name": "dump", "image": "postgres:16", "command": ["pg_dump"]}
    if guard_first:
        pod["initContainers"].append(dump)
    else:
        pod["initContainers"].insert(0, dump)
    return {"apiVersion": "batch/v1", "kind": "CronJob", "metadata": {"name": name, "namespace": ns},
            "spec": {"suspend": suspend, "schedule": "0 3 * * *", "failedJobsHistoryLimit": 1,
                     "jobTemplate": {"spec": {"template": {"spec": pod}}}}}


def test_clean_tree_passes(tmp_path):
    r = policy(tmp_path)
    assert r.returncode == 0, r.stdout
    assert fails(r) == []


def test_lan_literal_fails_outside_docs_only(tmp_path):
    r = policy(tmp_path, files={"ci/proof.yaml": f"cidr: {LAN_GONE}\n", "docs/net.md": f"was {LAN_GONE}\n"})
    assert fails(r) == ["FAIL no-lan-192-168-2: ci/proof.yaml:1"]


def test_wan_ip_single_source(tmp_path):
    ip = ".".join(["203", "0", "113", "7"])
    files = {"infrastructure/external-dns/values.yaml": f"args: [--default-targets={ip}]\n"}
    assert policy(tmp_path, files=files).returncode == 0
    files["apps/x/other.yaml"] = f"target: {ip}\n"
    r = policy(tmp_path / "b", files=files)
    assert any("wan-ip-single-source" in f and "other.yaml:1" in f for f in fails(r))
    files2 = {"infrastructure/external-dns/values.yaml": f"- --default-targets={ip}\n",
              "apps/x/b.yaml": f"- --default-targets={ip}\n"}
    r = policy(tmp_path / "c", files=files2)
    assert any("sets --default-targets 2 times" in f for f in fails(r))


def test_immich_db_image(tmp_path):
    good = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": {"name": "immich-db"},
            "spec": {"imageName": "ghcr.io/tensorchord/cloudnative-vectorchord:16.15-1.1.1"
                                  "@sha256:f5a17fa05faf25e81304ee95e9f920d8ae077ac4a4ef0a1251e09c7197cbb236"}}
    assert not [f for f in fails(policy(tmp_path, renders=[("legacy/all-apps", "1", None, "argo", [good])]))
                if "immich-db-image" in f]
    bad = copy.deepcopy(good)
    bad["spec"]["imageName"] = "ghcr.io/tensorchord/cloudnative-pgvecto.rs:16.5-v0.3.0"
    r = policy(tmp_path / "b", renders=[("legacy/all-apps", "1", None, "argo", [bad])])
    assert any("immich-db-image" in f for f in fails(r))
    r = policy(tmp_path / "c", files={"apps/immich/values.yaml": "x: 1\n"})
    assert any("no rendered CNPG Cluster immich-db" in f for f in fails(r))


def test_resources_finalizer(tmp_path):
    app = {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
           "metadata": {"name": "x", "finalizers": ["resources-finalizer.argocd.argoproj.io"]}}
    r = policy(tmp_path, renders=[("layer-apps", "2", None, "argo", [app])])
    assert any("no-resources-finalizer" in f for f in fails(r))
    r = policy(tmp_path / "b", files={"clusters/homelab/apps/x.yaml": (FIXTURES / "apps/root-finalizer.yaml").read_text()})
    assert any("no-resources-finalizer: clusters/homelab/apps/x.yaml" in f for f in fails(r))


def test_pvc_rules_new_layout_only(tmp_path):
    data = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "immich-data", "namespace": "immich"}}
    plain = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "cfg", "namespace": "mealie"}}
    ok = copy.deepcopy(plain)
    ok["metadata"]["annotations"] = {"argocd.argoproj.io/sync-options": "Delete=false,Prune=false"}
    # Legacy render (scope 1) is exempt.
    assert policy(tmp_path, renders=[("legacy/all-apps", "1", None, "argo", [data, plain])]).returncode == 0
    r = policy(tmp_path / "b", renders=[("immich", "2+3", "apps", "immich", [data, plain, ok])])
    f = fails(r)
    assert any("renders PVC immich/immich-data" in x for x in f)
    assert any("PVC mealie/cfg lacks" in x for x in f)
    assert len(f) == 2


def test_immich_cluster_keeps_prune_guard(tmp_path):
    db = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": {"name": "db", "namespace": "immich"}}
    kept = copy.deepcopy(db)
    kept["metadata"]["annotations"] = {"argocd.argoproj.io/sync-options": "Delete=false,Prune=false"}
    other = copy.deepcopy(db)
    other["metadata"]["namespace"] = "scratch"
    r = policy(tmp_path, renders=[("immich", "2+3", "apps", "immich", [db, other])])
    assert [x for x in fails(r) if "pvc-sync-options" in x] == \
        ["FAIL pvc-sync-options: immich: Cluster immich/db lacks argocd.argoproj.io/sync-options: Delete=false,Prune=false"]
    r = policy(tmp_path / "b", renders=[("immich", "2+3", "apps", "immich", [kept, other])])
    assert not [x for x in fails(r) if "pvc-sync-options" in x]


def test_exclude_annotation_anywhere(tmp_path):
    r = policy(tmp_path, files={"infrastructure/gateway/route.yaml": f"annotations:\n  {EXCLUDE}: \"true\"\n"})
    assert any("no-external-dns-exclude: infrastructure/gateway/route.yaml:2" in f for f in fails(r))


def test_wildcard_route_needs_controller_none(tmp_path):
    route = {"apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute",
             "metadata": {"name": "redirect", "namespace": "gateway"}, "spec": {"hostnames": ["*.example.org"]}}
    r = policy(tmp_path, renders=[("gateway", "2+3", "infrastructure", "gateway", [route])])
    assert any("wildcard-route-dns" in f for f in fails(r))
    route["metadata"]["annotations"] = {"external-dns.kubernetes.io/controller": "none"}
    assert policy(tmp_path / "b", renders=[("gateway", "2+3", "infrastructure", "gateway", [route])]).returncode == 0
def test_legacy_annotation_prefix_fails(tmp_path):
    svc = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "jamulus", "namespace": "jamulus",
           "annotations": {LEGACY_ANN_PREFIX + "hostname": "jam.example.org"}}}
    r = policy(tmp_path, files={"apps/jamulus/service.yaml": f"annotations:\n  {LEGACY_ANN_PREFIX}hostname: x\n"},
               renders=[("jamulus", "2+3", "apps", "jamulus", [svc])])
    assert [f for f in fails(r) if "external-dns-annotation-prefix" in f] == [
        "FAIL external-dns-annotation-prefix: apps/jamulus/service.yaml:2",
        "FAIL external-dns-annotation-prefix: jamulus: Service jamulus/jamulus"]
    svc["metadata"]["annotations"] = {"external-dns.kubernetes.io/hostname": "jam.example.org"}
    files = {"apps/jamulus/service.yaml": "annotations:\n  external-dns.kubernetes.io/hostname: x\n"}
    assert policy(tmp_path / "b", files=files, renders=[("jamulus", "2+3", "apps", "jamulus", [svc])]).returncode == 0


def test_monitor_needs_release_label(tmp_path):
    sm = {"apiVersion": "monitoring.coreos.com/v1", "kind": "ServiceMonitor",
          "metadata": {"name": "tetragon", "namespace": "tetragon"}, "spec": {}}
    r = policy(tmp_path, renders=[("tetragon", "2+3", "platform", "tetragon", [sm])])
    assert [f for f in fails(r) if "monitor-selected" in f] == [
        "FAIL monitor-selected: tetragon: ServiceMonitor tetragon/tetragon has no label "
        "release: kube-prometheus-stack, so Prometheus ignores it"]
    sm["metadata"]["labels"] = {"release": "kube-prometheus-stack"}
    assert policy(tmp_path / "b", renders=[("tetragon", "2+3", "platform", "tetragon", [sm])]).returncode == 0


def test_container_args_repeated_fails(tmp_path):
    flt = "--collector.filesystem.fs-types-exclude=^(proc|sysfs)$"
    ds = {"apiVersion": "apps/v1", "kind": "DaemonSet", "metadata": {"name": "node-exporter", "namespace": "monitoring"},
          "spec": {"template": {"spec": {"containers": [
              {"name": "node-exporter", "args": ["--path.procfs=/host/proc", flt, flt]},
              {"name": "sidecar", "command": ["/bin/sh", "-c"], "args": ["x", "x"]}]}}}}
    render = [("kube-prometheus-stack", "2+3", "platform", "monitoring", [ds])]
    assert [f for f in fails(policy(tmp_path, renders=render)) if "container-args-unique" in f] == [
        "FAIL container-args-unique: kube-prometheus-stack: DaemonSet monitoring/node-exporter container "
        "node-exporter repeats --collector.filesystem.fs-types-exclude"]
    ds["spec"]["template"]["spec"]["containers"][0]["args"] = ["--source=service", "--source=ingress", flt]
    assert policy(tmp_path / "b", renders=render).returncode == 0


def project(name, cluster, namespaced=None, namespaces=("*",)):
    spec = {"destinations": [{"server": "https://kubernetes.default.svc", "namespace": n} for n in namespaces],
            "clusterResourceWhitelist": cluster}
    if namespaced is not None:
        spec["namespaceResourceWhitelist"] = namespaced
    return {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
            "metadata": {"name": name, "namespace": "argo"}, "spec": spec}


def application(name, proj, ns):
    return {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application", "metadata": {"name": name, "namespace": "argo"},
            "spec": {"project": proj, "destination": {"server": "https://kubernetes.default.svc", "namespace": ns}}}


def obj(api, kind, name, ns=None):
    meta = {"name": name, **({"namespace": ns} if ns else {})}
    return {"apiVersion": api, "kind": kind, "metadata": meta}


DELETING = obj("policies.kyverno.io/v1", "DeletingPolicy", "delete-shutdown-pods")
CR = obj("rbac.authorization.k8s.io/v1", "ClusterRole", "reader")
INFRA = project("infrastructure", [{"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"}])
WILD = [{"group": "*", "kind": "*"}]


def project_tree(tmp_path, projects, leaf_docs, leaf=("kyverno-policies", "infrastructure", "kyverno"), files=None,
                 crds=()):
    app, proj, ns = leaf
    return policy(tmp_path, files=files, renders=[
        ("root", "2", None, "argo", projects),
        ("layer-x", "2", None, "argo", [application(app, proj, ns)]),
        ("crds", "2+3", "infrastructure", "kube-system", list(crds)),
        (app, "2+3", proj, ns, leaf_docs)])


def crd(group, kind, scope):
    return {"apiVersion": "apiextensions.k8s.io/v1", "kind": "CustomResourceDefinition",
            "metadata": {"name": f"{kind.lower()}s.{group}"},
            "spec": {"group": group, "names": {"kind": kind}, "scope": scope}}


def kind_fails(r):
    return [f for f in fails(r) if "appproject-kinds" in f]


def test_appproject_kinds_catch_820(tmp_path):
    """#820: a cluster-scoped DeletingPolicy that the infrastructure project did not list."""
    pol_crd = crd("policies.kyverno.io", "DeletingPolicy", "Cluster")
    r = project_tree(tmp_path, [INFRA], [DELETING, CR], crds=[pol_crd])
    assert kind_fails(r) == [
        "FAIL appproject-kinds: kyverno-policies (project infrastructure): cluster-scoped "
        "policies.kyverno.io/DeletingPolicy (delete-shutdown-pods) is not in the AppProject "
        "clusterResourceWhitelist"], r.stdout
    fixed = copy.deepcopy(INFRA)
    fixed["spec"]["clusterResourceWhitelist"].append({"group": "policies.kyverno.io", "kind": "DeletingPolicy"})
    assert project_tree(tmp_path / "b", [fixed], [DELETING, CR], crds=[pol_crd]).returncode == 0


def test_appproject_kinds_scope_needs_crd_or_list(tmp_path):
    r = project_tree(tmp_path, [INFRA], [DELETING])
    assert kind_fails(r) == [
        "FAIL appproject-kinds: kyverno-policies (project infrastructure): policies.kyverno.io/DeletingPolicy "
        "(delete-shutdown-pods) has no known scope: no rendered CRD and no ci/crd-scopes.txt entry"], r.stdout
    listed = {"ci/crd-scopes.txt": "# runtime CRDs\npolicies.kyverno.io DeletingPolicy Cluster  # kyverno\n"}
    r = project_tree(tmp_path / "b", [INFRA], [DELETING], files=listed)
    assert "is not in the AppProject clusterResourceWhitelist" in "".join(kind_fails(r)), r.stdout
    listed_ns = {"ci/crd-scopes.txt": "policies.kyverno.io DeletingPolicy Namespaced\n"}
    assert project_tree(tmp_path / "c", [INFRA], [DELETING], files=listed_ns).returncode == 0


def test_appproject_kinds_stale_scope_entries(tmp_path):
    files = {"ci/crd-scopes.txt": "cilium.io CiliumNode Cluster\npolicies.kyverno.io DeletingPolicy Cluster\n"
                                  "apps Deployment Namespaced\nbogus line\n"}
    r = project_tree(tmp_path, [INFRA], [CR], files=files, crds=[crd("policies.kyverno.io", "DeletingPolicy", "Cluster")])
    assert kind_fails(r) == [
        "FAIL appproject-kinds: ci/crd-scopes.txt: malformed line 'bogus line' (want: <group> <Kind> Cluster|Namespaced)",
        "FAIL appproject-kinds: ci/crd-scopes.txt: apps Deployment is a built-in group; drop the entry",
        "FAIL appproject-kinds: ci/crd-scopes.txt: cilium.io CiliumNode is not a rendered kind (stale entry)",
        "FAIL appproject-kinds: ci/crd-scopes.txt: policies.kyverno.io DeletingPolicy is a rendered CRD "
        "(scope Cluster); drop the entry"], r.stdout


def test_appproject_kinds_apps_project(tmp_path):
    """The apps project: no cluster-scoped kind, namespaced wildcard, listed namespaces only."""
    apps = project("apps", [], WILD, namespaces=("mealie", "immich"))
    cm = obj("v1", "ConfigMap", "cfg")
    leaf = ("mealie", "apps", "mealie")
    assert project_tree(tmp_path, [apps], [cm, obj("v1", "Secret", "s", "immich")], leaf=leaf).returncode == 0
    r = project_tree(tmp_path / "b", [apps], [cm, CR, obj("v1", "Namespace", "mealie"),
                                              obj("v1", "Secret", "s", "theater"), obj("v1", "Secret", "t", "theater")],
                     leaf=leaf)
    assert kind_fails(r) == [
        "FAIL appproject-kinds: mealie (project apps): cluster-scoped core/Namespace (mealie) is not in "
        "the AppProject clusterResourceWhitelist",
        "FAIL appproject-kinds: mealie (project apps): cluster-scoped rbac.authorization.k8s.io/ClusterRole "
        "(reader) is not in the AppProject clusterResourceWhitelist",
        "FAIL appproject-kinds: mealie (project apps): namespace theater (Secret s and 1 more) is not in the "
        "AppProject destinations"], r.stdout
    r = project_tree(tmp_path / "c", [apps], [cm], leaf=("paperless", "apps", "paperless"))
    assert kind_fails(r) == [
        "FAIL appproject-kinds: paperless (project apps): destination namespace paperless is not in the AppProject "
        "destinations",
        "FAIL appproject-kinds: paperless (project apps): namespace paperless (ConfigMap cfg) is not in the "
        "AppProject destinations"], r.stdout


@pytest.mark.parametrize("namespaced,ok", [(None, True), (WILD, True), ([], False),
                                           ([{"group": "", "kind": "Config*"}], True),
                                           ([{"group": "apps", "kind": "*"}], False)])
def test_appproject_kinds_namespaced_whitelist(tmp_path, namespaced, ok):
    proj = project("platform", [], namespaced)
    r = project_tree(tmp_path, [proj], [obj("v1", "ConfigMap", "cfg")], leaf=("vector", "platform", "logging"))
    assert (kind_fails(r) == []) is ok, r.stdout


def test_appproject_kinds_blacklist_and_unknown_project(tmp_path):
    proj = project("platform", WILD)
    proj["spec"]["clusterResourceBlacklist"] = [{"group": "rbac.authorization.k8s.io", "kind": "*"}]
    r = project_tree(tmp_path, [proj], [CR], leaf=("vector", "platform", "logging"))
    assert kind_fails(r) == [
        "FAIL appproject-kinds: vector (project platform): cluster-scoped rbac.authorization.k8s.io/ClusterRole "
        "(reader) is in the AppProject clusterResourceBlacklist"], r.stdout
    # An Application of a project that is not rendered (the built-in default) is not checked.
    assert project_tree(tmp_path / "b", [proj], [CR], leaf=("vector", "default", "logging")).returncode == 0


SPEC_INDEX = "# Specs\n\n- [a](a/)\n"


SPEC_ACTIVE = "---\nkind: change\nstatus: active\ncreated: 2026-10-24\nissue: 750\n---\n"
SPEC_DONE = "---\nkind: change\nstatus: done\ncreated: 2026-10-24\nclosed: 2026-10-30\n---\n"
SPEC_CLOSED = ("| [b](https://github.com/ned-si/homelab/tree/" + "0" * 40
               + "/.kiro/specs/b/) | #12 | 2026-11-02 |\n")
TO_FOLD_A = {"ci/specs-to-fold.txt": "# legacy\na\n"}


def spec_files(header, tasks, index=SPEC_INDEX, extra=None):
    return {".kiro/specs/README.md": index,
            ".kiro/specs/a/requirements.md": header + "# Requirements: a\n",
            ".kiro/specs/a/tasks.md": tasks, **(extra or {})}


def spec_fails(tmp_path, *args, **kwargs):
    return [f for f in fails(policy(tmp_path, files=spec_files(*args, **kwargs))) if "spec-lifecycle" in f]


def test_spec_lifecycle(tmp_path):
    active, done = SPEC_ACTIVE, SPEC_DONE
    assert spec_fails(tmp_path / "1", active, "- [ ] 1. x\n") == []
    assert spec_fails(tmp_path / "2", done, "- [x] 1. (#1) x\n", extra=TO_FOLD_A) == []
    assert spec_fails(tmp_path / "3", done, "- [x] 1. x\n- [ ] 2. y\n", extra=TO_FOLD_A) == [
        "FAIL spec-lifecycle: .kiro/specs/a: status done with unticked tasks 2. "
        "(tick them, or move them to an issue)"]
    living = "---\nkind: area\nstatus: living\ncreated: 2026-10-16\n---\n"
    assert spec_fails(tmp_path / "4", living, "- 3. Moved to the backlog: #9 (z).\n") == []
    assert spec_fails(tmp_path / "5", "", "") == [
        "FAIL spec-lifecycle: .kiro/specs/a/requirements.md: no header (---, kind, status, created, ---)"]
    assert spec_fails(tmp_path / "6", active.replace("issue: 750\n", ""), "") == [
        "FAIL spec-lifecycle: .kiro/specs/a: an active spec names its issue (issue: <number>)"]
    assert spec_fails(tmp_path / "7", living.replace("living", "active"), "") == [
        "FAIL spec-lifecycle: .kiro/specs/a: kind 'area' with status 'active'; allowed: "
        "area living, change active, change done",
        "FAIL spec-lifecycle: .kiro/specs/a: an active spec names its issue (issue: <number>)"]
    assert [f for f in fails(policy(tmp_path / "8", files=spec_files(active, "", "# Specs\n")))
            if "spec-lifecycle" in f] == ["FAIL spec-lifecycle: .kiro/specs/README.md does not link a/"]


def test_spec_done_is_folded_and_removed(tmp_path):
    # A done spec outside ci/specs-to-fold.txt fails: closing deletes the directory.
    assert spec_fails(tmp_path / "1", SPEC_DONE, "- [x] 1. (#1) x\n") == [
        "FAIL spec-lifecycle: .kiro/specs/a: status done stays out of the tree: fold it into its area spec "
        "and docs/decisions.md, delete the directory, and give it a closed line in .kiro/specs/README.md"]
    # The list shrinks: a line whose spec is gone or not done is stale.
    stale = {"ci/specs-to-fold.txt": "a\nb\n"}
    assert spec_fails(tmp_path / "2", SPEC_ACTIVE, "", extra=stale) == [
        "FAIL spec-lifecycle: ci/specs-to-fold.txt: a is not a done spec in the tree; drop the line",
        "FAIL spec-lifecycle: ci/specs-to-fold.txt: b is not a done spec in the tree; drop the line"]


def test_spec_closed_index_lines(tmp_path):
    index = SPEC_INDEX + "\n| Spec | Issue | Closed |\n| --- | --- | --- |\n" + SPEC_CLOSED
    assert spec_fails(tmp_path / "1", SPEC_ACTIVE, "", index) == []
    noted = SPEC_CLOSED.replace("2026-11-02 |", "2026-11-02, task 2 dropped |").replace("#12", "-")
    assert spec_fails(tmp_path / "2", SPEC_ACTIVE, "", SPEC_INDEX + noted) == []
    fmt = ("FAIL spec-lifecycle: .kiro/specs/README.md:{}: a closed spec line is | [<name>]"
           "(https://github.com/ned-si/homelab/tree/<commit>/.kiro/specs/<name>/) | #<issue> or - "
           "| <closed YYYY-MM-DD> |")
    for i, bad in enumerate((SPEC_CLOSED.replace("0" * 40, "0" * 12), SPEC_CLOSED.replace("| #12 |", "|"),
                             SPEC_CLOSED.replace("specs/b/", "specs/c/"))):
        assert spec_fails(tmp_path / f"3{i}", SPEC_ACTIVE, "", SPEC_INDEX + bad) == [fmt.format(4)]
    assert spec_fails(tmp_path / "4", SPEC_ACTIVE, "", SPEC_INDEX + SPEC_CLOSED * 2) == [
        "FAIL spec-lifecycle: .kiro/specs/README.md:5: b has two closed lines"]
    # A closed line for a spec still in the tree, and a plain link to a deleted one.
    assert spec_fails(tmp_path / "5", SPEC_ACTIVE, "", SPEC_INDEX + SPEC_CLOSED.replace("[b]", "[a]").replace("specs/b/", "specs/a/")) == [
        "FAIL spec-lifecycle: .kiro/specs/README.md:4: a has a closed line but is still in the tree"]
    assert spec_fails(tmp_path / "6", SPEC_ACTIVE, "", SPEC_INDEX + "- [b](b/)\n") == [
        "FAIL spec-lifecycle: .kiro/specs/README.md links b/, which is not in the tree "
        "(closed: give it a closed line)"]


def test_spec_references_resolve(tmp_path):
    refs = {"scripts/x.sh": "# (.kiro/specs/a/design.md) (.kiro/specs/b/design.md#c) .kiro/specs/wave3-*\n",
            "docs/x.md": "[b](https://github.com/ned-si/homelab/tree/" + "1" * 40 + "/.kiro/specs/b/)\n"}
    assert spec_fails(tmp_path, SPEC_ACTIVE, "", extra=refs) == [
        "FAIL spec-lifecycle: scripts/x.sh:1: names .kiro/specs/b, which is not in the tree "
        "(point it at the area spec or doc its content moved to)"]


def test_https_route_needs_security_headers(tmp_path):
    hdrs = {"type": "ResponseHeaderModifier", "responseHeaderModifier": {"set": [
        {"name": "Strict-Transport-Security", "value": "max-age=31536000"},
        {"name": "X-Content-Type-Options", "value": "nosniff"}]}}
    route = {"apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute",
             "metadata": {"name": "app", "namespace": "app"},
             "spec": {"parentRefs": [{"name": "shared", "sectionName": "https"}], "hostnames": ["app.example.org"],
                      "rules": [{"filters": [hdrs]}, {"backendRefs": []}]}}
    r = policy(tmp_path, renders=[("app", "2+3", "apps", "app", [route])])
    assert [f for f in fails(r) if "route-security-headers" in f] == [
        "FAIL route-security-headers: app: HTTPRoute app/app rule 1 does not set "
        "strict-transport-security, x-content-type-options (ResponseHeaderModifier set)"]
    route["spec"]["rules"][1]["filters"] = [hdrs]
    assert policy(tmp_path / "b", renders=[("app", "2+3", "apps", "app", [route])]).returncode == 0
    # The :80 redirect route is exempt.
    redirect = {"apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute",
                "metadata": {"name": "r", "namespace": "gateway"},
                "spec": {"parentRefs": [{"name": "shared", "sectionName": "http"}], "rules": [{}]}}
    assert policy(tmp_path / "c", renders=[("gw", "2+3", "infrastructure", "gateway", [redirect])]).returncode == 0


def namespace_doc(name, **levels):
    labels = "".join(f"    pod-security.kubernetes.io/{m}: {v}\n" for m, v in levels.items())
    return f"---\napiVersion: v1\nkind: Namespace\nmetadata:\n  name: {name}\n  labels:\n{labels}"


def test_pod_security_labels(tmp_path):
    ns = "infrastructure/namespaces/namespaces.yaml"
    good = (namespace_doc("a", enforce="restricted", warn="restricted", audit="restricted")
            + namespace_doc("b", enforce="privileged", warn="baseline", audit="restricted"))
    r = policy(tmp_path / "good", files={ns: good})
    assert r.returncode == 0 and "pod-security-labels" in r.stdout, r.stdout
    bad = (namespace_doc("c", warn="baseline", audit="baseline")
           + namespace_doc("d", enforce="restricted", warn="baseline", audit="restricted")
           + namespace_doc("e", enforce="baseline", warn="baseline", audit="strict"))
    r = policy(tmp_path / "bad", files={ns: bad})
    assert [f for f in fails(r) if "pod-security-labels" in f] == [
        f"FAIL pod-security-labels: {ns}: Namespace c needs a level for enforce=None",
        f"FAIL pod-security-labels: {ns}: Namespace d: warn baseline is looser than enforce restricted",
        f"FAIL pod-security-labels: {ns}: Namespace e needs a level for audit=strict",
    ]


def test_iscsi_storage_class_needs_selinux_label(tmp_path):
    sc = {"apiVersion": "storage.k8s.io/v1", "kind": "StorageClass", "metadata": {"name": "iscsi"},
          "provisioner": "org.democratic-csi.iscsi", "mountOptions": ["nouuid"]}
    other = {"apiVersion": "storage.k8s.io/v1", "kind": "StorageClass", "metadata": {"name": "nfs"},
             "provisioner": "nfs.csi.k8s.io"}
    r = policy(tmp_path, renders=[("democratic-csi", "2+3", "infrastructure", "democratic-csi", [sc, other])])
    assert [f for f in fails(r) if "iscsi-selinux-label" in f] == [
        "FAIL iscsi-selinux-label: democratic-csi: StorageClass iscsi lacks the mount option "
        "context=system_u:object_r:ephemeral_t:s0"]
    sc["mountOptions"] = ["context=system_u:object_r:ephemeral_t:s0"]
    sc["parameters"] = {"csi.storage.k8s.io/node-stage-secret-name": "stage"}
    stage = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "stage"},
             "stringData": {"node-db.node.session.timeo.replacement_timeout": "900"}}
    r = policy(tmp_path / "b", renders=[("democratic-csi", "2+3", "infrastructure", "democratic-csi",
                                          [sc, other, stage])])
    assert r.returncode == 0 and "iscsi-selinux-label" in r.stdout


def test_static_pv_resize(tmp_path):
    app = {"apiVersion": "argoproj.io/v1alpha1", "kind": "Application", "metadata": {"name": "iscsi-volumes"},
           "spec": {"syncPolicy": {"syncOptions": ["ServerSideApply=true", "RespectIgnoreDifferences=true"]},
                    "ignoreDifferences": [{"group": "", "kind": "PersistentVolume",
                                           "jsonPointers": ["/spec/claimRef", "/spec/capacity"]}]}}
    pv = {"apiVersion": "v1", "kind": "PersistentVolume", "metadata": {"name": "pvc-1"},
          "spec": {"capacity": {"storage": "20Gi"}, "claimRef": {"namespace": "theater", "name": "cfg"},
                   "csi": {"driver": "org.democratic-csi.iscsi", "volumeHandle": "pvc-1"}}}
    nfs = {"apiVersion": "v1", "kind": "PersistentVolume", "metadata": {"name": "media"},
           "spec": {"capacity": {"storage": "1Ti"}, "nfs": {"server": "nas", "path": "/m"}}}
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "cfg", "namespace": "theater"},
           "spec": {"resources": {"requests": {"storage": "20480Mi"}}}}

    def run(where, app, pv, pvc):
        return policy(tmp_path / where, renders=[
            ("layer-infrastructure", "2+3", "infrastructure", "argo", [app]),
            ("iscsi-volumes", "2+3", "infrastructure", "monitoring", [pv, nfs]),
            ("theater", "2+3", "apps", "theater", [pvc] if pvc else [])])

    r = run("ok", app, pv, pvc)
    assert not [f for f in fails(r) if "static-pv-resize" in f] and "static-pv-resize" in r.stdout, r.stdout
    grown = copy.deepcopy(pvc)
    grown["spec"]["resources"]["requests"]["storage"] = "30Gi"
    assert [f for f in fails(run("grown", app, pv, grown)) if "static-pv-resize" in f] == [
        "FAIL static-pv-resize: iscsi-volumes: PersistentVolume pvc-1: capacity 20Gi differs from the "
        "request 30Gi of theater/cfg (raise both in one PR)"]
    assert [f for f in fails(run("orphan", app, pv, None)) if "static-pv-resize" in f] == [
        "FAIL static-pv-resize: iscsi-volumes: PersistentVolume pvc-1: claim theater/cfg is not rendered"]
    for i, change in enumerate((lambda a: a["spec"]["syncPolicy"]["syncOptions"].pop(),
                                lambda a: a["spec"]["ignoreDifferences"][0]["jsonPointers"].pop())):
        bad = copy.deepcopy(app)
        change(bad)
        assert [f for f in fails(run(f"app{i}", bad, pv, pvc)) if "static-pv-resize" in f] == [
            "FAIL static-pv-resize: iscsi-volumes: PersistentVolume pvc-1: Application iscsi-volumes must "
            "ignore PersistentVolume /spec/capacity with RespectIgnoreDifferences=true"]


def test_iscsi_storage_class_needs_replacement_timeout(tmp_path):
    key = "node-db.node.session.timeo.replacement_timeout"
    sc = {"apiVersion": "storage.k8s.io/v1", "kind": "StorageClass", "metadata": {"name": "iscsi"},
          "provisioner": "org.democratic-csi.iscsi",
          "mountOptions": ["context=system_u:object_r:ephemeral_t:s0"],
          "parameters": {"csi.storage.k8s.io/node-stage-secret-name": "node-stage-secret-iscsi"}}
    secret = {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "node-stage-secret-iscsi"},
              "stringData": {key: "900"}}

    def run(where, docs):
        r = policy(tmp_path / where, renders=[("democratic-csi", "2+3", "infrastructure", "democratic-csi", docs)])
        return r, [f for f in fails(r) if "iscsi-replacement-timeout" in f]

    _, got = run("missing", [sc])
    assert got == ["FAIL iscsi-replacement-timeout: democratic-csi: StorageClass iscsi: node-stage Secret "
                   "node-stage-secret-iscsi is not in the render"]
    for where, data in (("nokey", {}), ("wrong", {key: "120"})):
        _, got = run(where, [sc, dict(secret, stringData=data)])
        assert got == ["FAIL iscsi-replacement-timeout: democratic-csi: StorageClass iscsi: Secret "
                       f"node-stage-secret-iscsi does not set {key} to 900"]
    r, got = run("ok", [sc, secret])
    assert got == [] and r.returncode == 0 and "iscsi-replacement-timeout" in r.stdout


GUARD_FILES = {"ci/non-backup-cronjobs.txt": "theater/recyclarr\n",
               "ci/guard-modes.txt": "backup-verify/backup-verify-files s3-creds\n"}


def guarded_tree(tmp_path, jobs, files=None):
    verify = cronjob("backup-verify-files", "backup-verify", mode="s3-creds", restic=False)
    recyclarr = cronjob("recyclarr", "theater", guard=False, restic=False)
    return policy(tmp_path, files=files or GUARD_FILES,
                  renders=[("apps-x", "2+3", "apps", "default", jobs + [recyclarr]),
                           ("backup-verify", "3", "platform", "backup-verify", [verify])])


def test_guarded_cronjobs_pass(tmp_path):
    r = guarded_tree(tmp_path, [cronjob()])
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("job,needle", [
    (cronjob(suspend=False), "is not suspended"),
    (cronjob(guard=False), "initContainers[0] is not pending-guard"),
    (cronjob(guard_first=False), "initContainers[0] is not pending-guard"),
    (cronjob(containers=2), "has 2 containers"),
    (cronjob(restic=False), "no RESTIC_REPOSITORY"),
    (cronjob(mode="s3-creds"), "env is not containers[0] env"),
])
def test_guard_rule_failures(tmp_path, job, needle):
    r = guarded_tree(tmp_path, [job])
    assert any(needle in f for f in fails(r)), r.stdout


def test_listed_job_without_guard_mode_fails(tmp_path):
    verify = cronjob("backup-verify-files", "backup-verify", mode=None, restic=False)
    r = policy(tmp_path, files=GUARD_FILES, renders=[("backup-verify", "3", "platform", "backup-verify", [verify])])
    assert any("plus GUARD_MODE=s3-creds" in f for f in fails(r)), r.stdout


def test_stale_and_unknown_guard_modes(tmp_path):
    files = dict(GUARD_FILES)
    files["ci/guard-modes.txt"] += "backup-verify/gone always-block\nbackup-verify/backup-verify-files bogus\n"
    r = guarded_tree(tmp_path, [cronjob()], files=files)
    f = fails(r)
    assert any("backup-verify/gone is not a rendered guarded CronJob" in x for x in f)
    assert any("unknown mode 'bogus'" in x for x in f)


def test_active_cronjob_runs_without_guard(tmp_path):
    files = dict(GUARD_FILES, **{"ci/active-cronjobs.txt": "# reviewed\nmealie/live\n"})
    r = guarded_tree(tmp_path, [cronjob(), cronjob("live", suspend=False, guard=False)], files=files)
    assert r.returncode == 0, r.stdout
    assert "cronjob-active" in r.stdout


@pytest.mark.parametrize("suspend", [True, None])
def test_active_cronjob_must_say_suspend_false(tmp_path, suspend):
    files = dict(GUARD_FILES, **{"ci/active-cronjobs.txt": "mealie/live\n"})
    job = cronjob("live", suspend=suspend, guard=False)
    if suspend is None:
        del job["spec"]["suspend"]
    r = guarded_tree(tmp_path, [job], files=files)
    assert any("cronjob-active" in f and "mealie/live" in f and "suspend: false" in f for f in fails(r)), r.stdout


def test_stale_active_cronjob_entry(tmp_path):
    files = dict(GUARD_FILES, **{"ci/active-cronjobs.txt": "mealie/gone\n"})
    r = guarded_tree(tmp_path, [cronjob()], files=files)
    assert fails(r) == ["FAIL cronjob-active: ci/active-cronjobs.txt: mealie/gone is not a rendered CronJob (stale entry)"]


def test_unlisted_unsuspended_cronjob_still_fails(tmp_path):
    files = dict(GUARD_FILES, **{"ci/active-cronjobs.txt": "mealie/live\n"})
    r = guarded_tree(tmp_path, [cronjob("live", suspend=False, guard=False), cronjob("other", suspend=False)],
                     files=files)
    assert any("CronJob mealie/other is not suspended" in f for f in fails(r)), r.stdout


def test_cronjobs_outside_apps_platform_and_legacy_are_ignored(tmp_path):
    job = cronjob(suspend=False, guard=False)
    r = policy(tmp_path, renders=[("legacy/all-apps", "1", None, "argo", [job]),
                                  ("infra-x", "2+3", "infrastructure", "kube-system", [job])])
    assert r.returncode == 0, r.stdout


RESTIC_GOOD = """restic init 2>/dev/null || true
# a comment: restic backup /x
restic unlock
restic backup --retry-lock 30m /data \\
  --tag t
restic unlock
restic check --retry-lock 30m --with-cache
files=$(restic ls --retry-lock 30m latest)
"""
PRUNE_GOOD = """restic unlock
restic forget --retry-lock 30m --keep-monthly 12 --prune
restic check --retry-lock 30m
"""


def restic_job(script, **kw):
    job = cronjob(suspend=False, guard=False, **kw)
    c = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]
    c["command"], c["args"] = ["/bin/sh", "-c"], [script]
    return job


def restic_tree(tmp_path, docs):
    return policy(tmp_path, renders=[("infra-x", "2+3", "infrastructure", "default", docs)])


def test_restic_locks_pass(tmp_path):
    cm = {"kind": "ConfigMap", "metadata": {"name": "s", "namespace": "default"}, "data": {"p.sh": PRUNE_GOOD}}
    r = restic_tree(tmp_path, [restic_job(RESTIC_GOOD), cm])
    assert r.returncode == 0, r.stdout
    assert "restic-locks" in r.stdout


@pytest.mark.parametrize("script,needle", [
    (RESTIC_GOOD.replace("backup --retry-lock 30m", "backup"), "restic backup without --retry-lock"),
    (RESTIC_GOOD.replace("ls --retry-lock 30m", "ls"), "restic ls without --retry-lock"),
    (RESTIC_GOOD.replace("restic unlock\nrestic check", "restic check"), "restic check is not preceded by restic unlock"),
    (RESTIC_GOOD.replace("restic unlock\nrestic backup", "restic backup"), "restic backup before any restic unlock"),
    (PRUNE_GOOD.replace("restic unlock\n", ""), "restic forget is not preceded by restic unlock"),
    (PRUNE_GOOD.replace("restic unlock", "restic unlock --remove-all"), "--remove-all"),
])
def test_restic_locks_script_failures(tmp_path, script, needle):
    cm = {"kind": "ConfigMap", "metadata": {"name": "s", "namespace": "default"}, "data": {"p.sh": script}}
    for docs in ([restic_job(script)], [restic_job(RESTIC_GOOD), cm]):
        r = restic_tree(tmp_path / str(len(docs)), docs)
        assert any("restic-locks" in f and needle in f for f in fails(r)), r.stdout


@pytest.mark.parametrize("limit", [0, None])
def test_restic_locks_failed_jobs_history(tmp_path, limit):
    job = restic_job(RESTIC_GOOD)
    if limit is None:
        del job["spec"]["failedJobsHistoryLimit"]
    else:
        job["spec"]["failedJobsHistoryLimit"] = limit
    r = restic_tree(tmp_path, [job])
    assert any("restic-locks" in f and "failedJobsHistoryLimit" in f for f in fails(r)), r.stdout


@pytest.mark.parametrize("fixture,needle", [
    ("root-ns-argocd.yaml", "metadata.namespace"),
    ("root-finalizer.yaml", "finalizers"),
    ("root-prune-true.yaml", "automated"),
    ("root-target-deployed.yaml", "targetRevision"),
])
def test_root_profile_in_git(tmp_path, fixture, needle):
    r = policy(tmp_path, files={"clusters/homelab/root.yaml": (FIXTURES / "apps" / fixture).read_text()})
    assert any(f.startswith("FAIL root-profiles: clusters/homelab/root.yaml (root)") and needle in f for f in fails(r)), r.stdout


def test_good_root_passes(tmp_path):
    r = policy(tmp_path, files={"clusters/homelab/root.yaml": (FIXTURES / "apps/root.yaml").read_text()})
    assert r.returncode == 0, r.stdout


def _bootstrap_app(name, repo, chart, version):
    return ("apiVersion: argoproj.io/v1alpha1\nkind: Application\n"
            f"metadata: {{name: {name}, namespace: argo}}\n"
            f"spec:\n  sources:\n    - {{repoURL: {repo}, chart: {chart}, targetRevision: {version}}}\n")


HELM_RELEASES = ("releases:\n"
                 "  - {name: argocd, repo: https://argoproj.github.io/argo-helm, chart: argo-cd, version: 10.10.3}\n"
                 "  - {name: cilium, repo: https://helm.cilium.io, chart: cilium, version: 1.20.2}\n")


@pytest.mark.parametrize("name,repo,chart,good,bad", [
    ("cilium", "https://helm.cilium.io", "cilium", "1.20.2", "1.17.18"),
    ("argocd", "https://argoproj.github.io/argo-helm", "argo-cd", "10.10.3", "10.2.2"),
])
def test_bootstrap_chart_versions_match_helm_releases(tmp_path, name, repo, chart, good, bad):
    rel = f"clusters/homelab/infrastructure/{name}.yaml"
    r = policy(tmp_path, files={rel: _bootstrap_app(name, repo, chart, bad), "ci/helm-releases.yaml": HELM_RELEASES})
    assert any("bootstrap-chart-versions" in f and chart in f for f in fails(r)), r.stdout
    r = policy(tmp_path / "b", files={rel: _bootstrap_app(name, repo, chart, good), "ci/helm-releases.yaml": HELM_RELEASES})
    assert r.returncode == 0, r.stdout


def _main_tf(argocd, cilium):
    return (f'resource "helm_release" "cilium" {{\n  chart   = "cilium"\n  version = "{cilium}"\n}}\n\n'
            f'resource "helm_release" "argocd" {{\n  chart   = "argo-cd"\n  version   = "{argocd}"\n}}\n')


@pytest.mark.parametrize("argocd,cilium,needle", [
    ("10.10.5", "1.20.2", "helm_release.argocd"),
    ("10.10.3", "1.17.18", "helm_release.cilium"),
])
def test_bootstrap_main_tf_matches_helm_releases(tmp_path, argocd, cilium, needle):
    app = _bootstrap_app("argocd", "https://argoproj.github.io/argo-helm", "argo-cd", "10.10.3")
    files = {"clusters/homelab/infrastructure/argocd.yaml": app, "ci/helm-releases.yaml": HELM_RELEASES}
    r = policy(tmp_path, files=dict(files, **{"bootstrap/main.tf": _main_tf(argocd, cilium)}))
    assert any("bootstrap-chart-versions" in f and needle in f for f in fails(r)), r.stdout
    r = policy(tmp_path / "b", files=dict(files, **{"bootstrap/main.tf": _main_tf("10.10.3", "1.20.2")}))
    assert r.returncode == 0, r.stdout


def test_bootstrap_chart_without_helm_releases_entry(tmp_path):
    hr = "releases:\n  - {name: cilium, repo: https://helm.cilium.io, chart: cilium, version: 1.20.2}\n"
    app = _bootstrap_app("argocd", "https://argoproj.github.io/argo-helm", "argo-cd", "10.10.3")
    r = policy(tmp_path, files={"clusters/homelab/infrastructure/argocd.yaml": app, "ci/helm-releases.yaml": hr})
    assert "FAIL bootstrap-chart-versions: ci/helm-releases.yaml has no argocd entry" in fails(r), r.stdout


LOCK_STATEMENT = '''  statement {
    sid    = "DenyVersionDestruction"
    effect = "Deny"
    actions = [
      "s3:DeleteObjectVersion",
      "s3:PutBucketVersioning",
      "s3:DeleteBucket",
    ]
    resources = [
      aws_s3_bucket.backups.arn,
      "${aws_s3_bucket.backups.arn}/*",
    ]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
  }
'''


def _aws_backup_tf(statement=LOCK_STATEMENT, policy="data.aws_iam_policy_document.bucket.json"):
    return ('# A comment with a { brace.\n'
            'data "aws_iam_policy_document" "bucket" {\n'
            '  statement {\n    sid     = "DenyInsecureTransport"\n    effect  = "Deny"\n'
            '    actions = ["s3:*"]\n    resources = ["${aws_s3_bucket.backups.arn}/*"]\n'
            '    condition {\n      test = "Bool"\n      variable = "aws:SecureTransport"\n      values = ["false"]\n    }\n'
            '  }\n\n' + statement + '}\n\n'
            'resource "aws_s3_bucket_policy" "backups" {\n'
            '  bucket = aws_s3_bucket.backups.id\n'
            f'  policy = {policy}\n'
            '}\n')


def test_backup_bucket_lock_passes(tmp_path):
    r = policy(tmp_path, files={"bootstrap/aws-backup/main.tf": _aws_backup_tf()})
    assert r.returncode == 0, r.stdout
    assert "backup-bucket-lock" in r.stdout


def test_backup_bucket_lock_real_tree_passes():
    from pathlib import Path
    sys.path.insert(0, str(SCRIPTS))
    import repo_policy
    text = (Path(SCRIPTS).parents[1] / "bootstrap/aws-backup/main.tf").read_text()
    doc = repo_policy.hcl_block(text, r'data\s+"aws_iam_policy_document"\s+"bucket"')
    assert doc is not None
    assert any(repo_policy.lock_statement(s) for s in repo_policy.hcl_blocks(doc, "statement"))


@pytest.mark.parametrize("statement,policy_ref", [
    ("", "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT.replace('"Deny"', '"Allow"'), "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT.replace('      "s3:DeleteObjectVersion",\n', ""), "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT.replace('identifiers = ["*"]', 'identifiers = ["arn:aws:iam::1:root"]'),
     "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT.replace('      "${aws_s3_bucket.backups.arn}/*",\n', ""), "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT.replace("    principals {", '    condition {\n      test = "StringEquals"\n'
                            '      variable = "aws:PrincipalArn"\n      values = ["x"]\n    }\n    principals {'),
     "data.aws_iam_policy_document.bucket.json"),
    (LOCK_STATEMENT, "data.aws_iam_policy_document.other.json"),
])
def test_backup_bucket_lock_fails(tmp_path, statement, policy_ref):
    r = policy(tmp_path, files={"bootstrap/aws-backup/main.tf": _aws_backup_tf(statement, policy_ref)})
    assert any(f.startswith("FAIL backup-bucket-lock:") for f in fails(r)), r.stdout


def cnpg_set():
    plugin = "barman-cloud.cloudnative-pg.io"
    cl = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": {"name": "db"},
          "spec": {"plugins": [{"name": plugin, "isWALArchiver": True,
                                "parameters": {"barmanObjectName": "cnpg-backup"}}]}}
    store = {"apiVersion": "barmancloud.cnpg.io/v1", "kind": "ObjectStore", "metadata": {"name": "cnpg-backup"}}
    sb = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "ScheduledBackup", "metadata": {"name": "db-daily"},
          "spec": {"cluster": {"name": "db"}, "method": "plugin", "pluginConfiguration": {"name": plugin}}}
    return cl, store, sb


def cnpg_fails(tmp_path, docs):
    return [x for x in fails(policy(tmp_path, renders=[("mealie", "2+3", "apps", "mealie", docs)])) if "cnpg-backup" in x]


def test_cnpg_backup_plugin_set_passes(tmp_path):
    assert cnpg_fails(tmp_path, list(cnpg_set())) == []


def test_cnpg_backup_in_tree_barman_fails(tmp_path):
    cl, store, sb = cnpg_set()
    cl["spec"]["backup"] = {"barmanObjectStore": {}}
    assert any("in-tree" in x for x in cnpg_fails(tmp_path, [cl, store, sb]))


def test_cnpg_backup_non_plugin_scheduled_backup_fails(tmp_path):
    cl, store, sb = cnpg_set()
    sb["spec"]["method"] = "barmanObjectStore"
    assert any("is not method: plugin" in x for x in cnpg_fails(tmp_path, [cl, store, sb]))


def test_cnpg_backup_scheduled_backup_without_archiving_cluster_fails(tmp_path):
    cl, store, sb = cnpg_set()
    del cl["spec"]["plugins"]
    assert any("not a rendered Cluster" in x for x in cnpg_fails(tmp_path, [cl, store, sb]))


def test_cnpg_backup_cluster_without_plugin_fails(tmp_path):
    cl, _, _ = cnpg_set()
    del cl["spec"]["plugins"]
    assert any("does not archive WAL" in x for x in cnpg_fails(tmp_path, [cl]))


def test_cnpg_backup_suspended_scheduled_backup_fails(tmp_path):
    cl, store, sb = cnpg_set()
    sb["spec"]["suspend"] = True
    assert any("is suspended" in x for x in cnpg_fails(tmp_path, [cl, store, sb]))


def test_cnpg_backup_plugin_cluster_without_scheduled_backup_fails(tmp_path):
    cl, store, _ = cnpg_set()
    assert any("has no ScheduledBackup" in x for x in cnpg_fails(tmp_path, [cl, store]))


def test_cnpg_backup_missing_object_store_fails(tmp_path):
    cl, _, sb = cnpg_set()
    assert any("is not rendered" in x for x in cnpg_fails(tmp_path, [cl, sb]))


def test_kiro_only_specs_and_steering_tracked(tmp_path):
    files = {**spec_files("---\nkind: change\nstatus: active\ncreated: 2026-10-24\nissue: 1\n---\n", "x\n"),
             ".kiro/steering/tech.md": "x\n", ".kiro/settings/mcp.json": "{}\n"}
    assert fails(policy(tmp_path, files=files)) == [
        "FAIL kiro-tracked: .kiro/settings/mcp.json: only .kiro/specs/ and .kiro/steering/ are tracked under .kiro/"]


def test_generated_folded(tmp_path):
    files = {"deploy/apps/a/configmap-a.yaml": "x\n", "ci/schemas/a.json": "{}\n"}
    assert fails(policy(tmp_path / "bad", files=files)) == [
        "FAIL generated-folded: ci/schemas/a.json: generated, but no linguist-generated line in .gitattributes "
        "covers it",
        "FAIL generated-folded: deploy/apps/a/configmap-a.yaml: generated, but no linguist-generated line in "
        ".gitattributes covers it"]
    attrs = {".gitattributes": "deploy/** linguist-generated\nci/schemas/** linguist-generated\n"}
    assert fails(policy(tmp_path / "good", files={**files, **attrs})) == []


def test_cilium_explicit_xds(tmp_path):
    bad = {"infrastructure/cilium/values.yaml": "envoy:\n  enabled: true\n"}
    good = {"infrastructure/cilium/values.yaml": "envoy:\n  enabled: true\n  # pinned\n  xdsMode: ads\nhubble: {}\n"}
    assert fails(policy(tmp_path / "bad", files=bad)) == [
        "FAIL cilium-explicit-xds: infrastructure/cilium/values.yaml: set envoy.xdsMode explicitly "
        "(the chart default changed in 1.20.4)"]
    assert fails(policy(tmp_path / "good", files=good)) == []


PORTAL_PROXY = "apps/portal/sso-alpha-config.yaml"
THEATER_SSO = ("apiVersion: v1\nkind: ConfigMap\nmetadata:\n  name: theater-sso\ndata:\n  alpha.yaml: |\n"
               "    providers:\n      - id: keycloak\n        allowedGroups:\n          - admins\n"
               "          - TheaterAdmins\n")
GROUP_GATES = {
    "platform/keycloak/realm/access.conf": "argocd=admins ArgoCDAdmins\nimmich=admins household relatives friends\n",
    "platform/keycloak/realm/platform.conf": ("mfa_groups=admins ArgoCDAdmins TheaterAdmins HomeAssistantAdmins\n"
                                              "proxy_clients=theater-sso:TheaterAdmins portal:household\n"
                                              "pentest_group=household\n"),
    "platform/keycloak/realm/groups.conf": "# labels\nfriends/amicale\nrelatives/swiss\nrelatives/swiss/cousins\n",
    PORTAL_PROXY: (REPO / PORTAL_PROXY).read_text(),
    "apps/theater/sso.yaml": THEATER_SSO,
    "bootstrap/argocd-values.yaml": ("configs:\n  cm:\n    accounts.agent: apiKey\n  rbac:\n    policy.csv: |\n"
                                     "      g, admins, role:admin\n      g, agent, role:readonly\n"),
    "platform/kube-prometheus-stack/values.yaml": ("grafana:\n  grafana.ini:\n    auth.generic_oauth:\n"
                                                   "      role_attribute_path: contains(groups[*], 'admins') && "
                                                   "'Admin' || 'Viewer'\n"),
    "apps/home/config/configuration.yaml": "auth_oidc:\n  roles:\n    admin: HomeAssistantAdmins\n",
    "portal/internal/web/catalogue.go": '\t\tGroups: []string{"admins", "household", "relatives", "friends"},\n',
    "portal/internal/web/i18n.go": 'const householdGroup = "household"\n',
}


def test_keycloak_group_names_pass(tmp_path):
    # Admin and Viewer in role_attribute_path are Grafana roles, not groups; agent is a local Argo CD account.
    assert rule_fails(policy(tmp_path, files=GROUP_GATES), "keycloak-group-names") == []


def test_keycloak_group_names_real_tree_passes(tmp_path):
    rels = [p for p in subprocess.run(["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True,
                                      check=True).stdout.splitlines()
            if p.startswith("platform/keycloak/realm/") or p in GROUP_GATES
            or (p.endswith("sso-alpha-config.yaml") and not p.startswith("deploy/"))]
    assert "platform/keycloak/realm/groups.conf" in rels and PORTAL_PROXY in rels
    r = policy(tmp_path, files={p: (REPO / p).read_text() for p in rels})
    assert "keycloak-group-names" in r.stdout.splitlines()[-1]
    assert rule_fails(r, "keycloak-group-names") == []


def test_keycloak_group_names_real_tree_reads_every_gate(tmp_path):
    # A gate file renamed or reshaped would drop out of the rule without a failure.
    import repo_policy
    (tmp_path / "index.json").write_text("[]")
    got = {rel for rel, _ in repo_policy.Policy(REPO, tmp_path).claim_gates()}
    want = {"apps/portal/sso-alpha-config.yaml", "apps/syncthing/sso-alpha-config.yaml",
            "platform/headlamp/resources/sso-alpha-config.yaml", "platform/hubble-access/sso-alpha-config.yaml",
            "apps/theater/sso.yaml",
            "bootstrap/argocd-values.yaml", "platform/kube-prometheus-stack/values.yaml",
            "apps/home/config/configuration.yaml", "portal/internal/web/catalogue.go", "portal/internal/web/i18n.go"}
    assert want - got == set()


@pytest.mark.parametrize("rel,old,new", [
    (PORTAL_PROXY, "      - friends\n", "      - friends\n      - amicale\n"),
    ("apps/theater/sso.yaml", "- TheaterAdmins\n", "- TheaterAdmins\n          - cousins\n"),
    ("bootstrap/argocd-values.yaml", "      g, admins", "      g, swiss, role:admin\n      g, admins"),
    ("platform/kube-prometheus-stack/values.yaml", "'admins'", "'amicale'"),
    ("apps/home/config/configuration.yaml", "HomeAssistantAdmins", "cousins"),
    ("portal/internal/web/catalogue.go", '"friends"', '"amicale"'),
    ("portal/internal/web/i18n.go", '"household"', '"swiss"'),
])
def test_keycloak_group_names_leaf_name_fails(tmp_path, rel, old, new):
    files = dict(GROUP_GATES)
    assert old in files[rel]
    files[rel] = files[rel].replace(old, new, 1)
    got = rule_fails(policy(tmp_path, files=files), "keycloak-group-names")
    assert len(got) == 1 and got[0].startswith(f"FAIL keycloak-group-names: {rel}: ") and "is a leaf name" in got[0]


def test_keycloak_group_names_unknown_group_fails(tmp_path):
    files = dict(GROUP_GATES, **{"apps/home/config/configuration.yaml": "auth_oidc:\n  roles:\n    admin: HAAdmins\n"})
    assert rule_fails(policy(tmp_path, files=files), "keycloak-group-names") == [
        "FAIL keycloak-group-names: apps/home/config/configuration.yaml: HAAdmins is not a top-level group of "
        "platform/keycloak/realm/access.conf or platform.conf"]


def nas_nfs(**spec):
    base = {"description": "x",
            "endpointSelector": {"matchExpressions": [{"key": "app.kubernetes.io/name", "operator": "NotIn",
                                                       "values": ["prometheus-blackbox-exporter"]}]},
            "enableDefaultDeny": {"ingress": False, "egress": False},
            "egressDeny": [{"toCIDR": ["192.168.1.228/32"],
                            "toPorts": [{"ports": [{"port": "2049", "protocol": "TCP"},
                                                   {"port": "2049", "protocol": "UDP"}]}]}]}
    base.update(spec)
    return {"apiVersion": "cilium.io/v2", "kind": "CiliumClusterwideNetworkPolicy",
            "metadata": {"name": "deny-pod-nfs-to-nas"}, "spec": {k: v for k, v in base.items() if v is not None}}


NETPOL = {"infrastructure/network-policies/kustomization.yaml": "resources: []\n"}
NAS_NFS_DIFFERS = ("FAIL nas-nfs-deny: network-policies: CiliumClusterwideNetworkPolicy deny-pod-nfs-to-nas differs "
                   "from NAS_NFS_SPEC in scripts/ci/repo_policy.py; change both together (#1774)")


@pytest.mark.parametrize("docs,want", [
    ([nas_nfs()], []),
    ([nas_nfs(description="other")], []),
    ([], ["FAIL nas-nfs-deny: CiliumClusterwideNetworkPolicy deny-pod-nfs-to-nas is rendered 0 time(s), want 1 "
          "(infrastructure/network-policies/96-nas-nfs.yaml, #1774)"]),
    ([nas_nfs(endpointSelector={"matchExpressions": [{"key": "io.kubernetes.pod.namespace", "operator": "NotIn",
                                                      "values": ["democratic-csi"]}]})], [NAS_NFS_DIFFERS]),
    ([nas_nfs(enableDefaultDeny={"ingress": False, "egress": True})], [NAS_NFS_DIFFERS]),
    ([nas_nfs(egressDeny=[{"toCIDR": ["192.168.1.228/32"],
                           "toPorts": [{"ports": [{"port": "2049", "protocol": "TCP"}]}]}])], [NAS_NFS_DIFFERS]),
    ([nas_nfs(egressDeny=None, egress=nas_nfs()["spec"]["egressDeny"])], [NAS_NFS_DIFFERS]),
])
def test_nas_nfs_deny(tmp_path, docs, want):
    r = policy(tmp_path, files=NETPOL, renders=[("network-policies", "2", "infrastructure", "argo", docs)])
    assert fails(r) == want
    assert "nas-nfs-deny" in r.stdout


def test_nas_nfs_deny_inactive_without_network_policies(tmp_path):
    r = policy(tmp_path)
    assert "nas-nfs-deny" not in r.stdout


PROBE = ("apiVersion: monitoring.coreos.com/v1\nkind: Probe\nmetadata: {{name: {name}}}\n"
         "spec:\n  module: {module}\n  targets:\n    staticConfig:\n      labels: {{probe: {probe}}}\n"
         "      static: [https://x.lilalala.com/]\n")


@pytest.mark.parametrize("codes,probe,want", [
    ("[200, 302]", "public", []),
    ("[]", "public", []),
    ("[401, 302]", "public", ["FAIL public-probe-codes: platform/blackbox-exporter/values.yaml: module gated of "
                              "public Probe p expects 401, outside 200-399"]),
    ("[401]", "internal", []),
])
def test_public_probe_codes(tmp_path, codes, probe, want):
    files = {"platform/blackbox-exporter/values.yaml":
             f"config:\n  modules:\n    gated:\n      prober: http\n      http:\n        valid_status_codes: {codes}\n",
             "platform/blackbox-exporter/probes/probes.yaml": PROBE.format(name="p", module="gated", probe=probe)}
    assert fails(policy(tmp_path, files=files)) == want


def test_public_probe_unknown_module(tmp_path):
    files = {"platform/blackbox-exporter/values.yaml": "config:\n  modules: {}\n",
             "platform/blackbox-exporter/probes/probes.yaml": PROBE.format(name="p", module="nope", probe="public")}
    assert fails(policy(tmp_path, files=files)) == [
        "FAIL public-probe-codes: platform/blackbox-exporter/probes/probes.yaml: Probe p uses module nope, "
        "not defined in platform/blackbox-exporter/values.yaml"]


def test_expected_ingresses(tmp_path):
    ing = {"apiVersion": "networking.k8s.io/v1", "kind": "Ingress", "metadata": {"name": "argo", "namespace": "argo"}}
    files = {"ci/expected-ingresses.txt": "# ns/name\nargo/argo\nmealie/mealie\n"}
    r = policy(tmp_path, files=files, renders=[("legacy-ingress", "2+3", "infrastructure", "argo", [ing])])
    assert fails(r) == ["FAIL expected-ingresses: Ingress mealie/mealie is not rendered by the new layout"]


ALERT_RULES = ("apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata: {name: x}\nspec:\n"
               "  groups:\n    - name: x\n      rules:\n"
               "        - {record: 'x:up', expr: up}\n"
               "        - {alert: Tested, expr: up == 0, labels: {action: auto}}\n"
               "        - {alert: Untested, expr: up == 0, labels: {action: auto}}\n"
               "        - {alert: Untested, expr: up == 2, labels: {action: auto}}\n")
ALERT_TESTS = ("rule_files: [x.yaml]\ntests:\n  - interval: 1m\n    input_series: []\n"
               "    alert_rule_test:\n      - {eval_time: 1m, alertname: Tested, exp_alerts: []}\n")


def test_alert_tests_every_alert_has_a_promtool_test(tmp_path):
    files = {"platform/x/rules.yaml": ALERT_RULES, "tests/prometheus/x_test.yaml": ALERT_TESTS,
             "docs/rules.yaml": ALERT_RULES.replace("Untested", "DocOnly")}
    assert fails(policy(tmp_path, files=files)) == [
        "FAIL alert-tests: platform/x/rules.yaml: Untested has no alert_rule_test in tests/prometheus/*_test.yaml"]
    files["tests/prometheus/y_test.yaml"] = ALERT_TESTS.replace("Tested", "Untested")
    r = policy(tmp_path / "b", files=files)
    assert r.returncode == 0, r.stdout
    assert "alert-tests" in r.stdout


def backup_targets(*pairs):
    rules = "".join(f"        - {{record: 'slo:backup_target:info', expr: vector(1), "
                    f"labels: {{kind: restic, namespace: {ns}, cronjob: {cj}}}}}\n" for ns, cj in pairs)
    return ("apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata: {name: t}\nspec:\n"
            "  groups:\n    - name: t\n      rules:\n" + rules)


def test_backup_slo_targets_match_active_cronjobs(tmp_path):
    rel = "platform/kube-prometheus-stack/routes/backup-slo-targets.yaml"
    files = {"ci/active-cronjobs.txt": "# x\nmealie/mealie-backup\nmealie/mealie-prune\nbackup-verify/backup-verify-files\n",
             rel: backup_targets(("mealie", "mealie-backup"))}
    r = policy(tmp_path, files=files)
    assert not [f for f in fails(r) if "backup-slo-targets" in f], r.stdout
    assert "backup-slo-targets" in r.stdout
    files["ci/active-cronjobs.txt"] += "home/home-assistant-backup\n"
    files[rel] = backup_targets(("mealie", "mealie-backup"), ("books", "books-gone-backup"))
    assert [f for f in fails(policy(tmp_path / "b", files=files)) if "backup-slo-targets" in f] == [
        f"FAIL backup-slo-targets: {rel}: no slo:backup_target:info for home/home-assistant-backup (ci/active-cronjobs.txt)",
        f"FAIL backup-slo-targets: {rel}: books/books-gone-backup is not a backup CronJob of ci/active-cronjobs.txt"]


def k8s_tree(k8s="1.37.1", node="v1.37.0", talos="v1.37.1"):
    ci = (f"name: ci\nenv:\n  K8S_VERSION: \"{k8s}\"\n"
          f"  KIND_NODE_IMAGE: kindest/node:{node}@sha256:{'0' * 64}\n")
    return {".github/workflows/ci.yaml": ci, "talos/talconfig.yaml": f"clusterName: x\nkubernetesVersion: {talos}\n"}


def test_k8s_version_match_passes(tmp_path):
    r = policy(tmp_path, files=k8s_tree())
    assert r.returncode == 0, r.stdout
    assert "k8s-version-match" in r.stdout


@pytest.mark.parametrize("kw,key", [
    ({"k8s": "1.32.13"}, "K8S_VERSION"),
    ({"node": "v1.32.11"}, "KIND_NODE_IMAGE"),
    ({"talos": "v1.38.0"}, "K8S_VERSION"),
])
def test_k8s_version_mismatch_fails(tmp_path, kw, key):
    r = policy(tmp_path, files=k8s_tree(**kw))
    assert any(f.startswith("FAIL k8s-version-match: .github/workflows/ci.yaml: env " + key) for f in fails(r)), r.stdout


def talosctl_tree(talosctl, talos):
    files = k8s_tree()
    files[".github/workflows/ci.yaml"] += f"  TALOSCTL_VERSION: {talosctl}\n"
    files["talos/talconfig.yaml"] += f"talosVersion: {talos}\n"
    return files


@pytest.mark.parametrize("talosctl,talos", [("v1.14.9", "v1.14.9"), ("v1.15.0", "v1.14.9"), ("v1.15.0", "v1.15.3")])
def test_talosctl_version_match_passes(tmp_path, talosctl, talos):
    r = policy(tmp_path, files=talosctl_tree(talosctl, talos))
    assert r.returncode == 0, r.stdout
    assert "talosctl-version-match" in r.stdout


@pytest.mark.parametrize("talosctl,talos", [("v1.14.2", "v1.15.0"), ("v1.16.0", "v1.14.9"), ("v2.15.0", "v1.15.0"), ("", "v1.15.0")])
def test_talosctl_version_mismatch_fails(tmp_path, talosctl, talos):
    r = policy(tmp_path, files=talosctl_tree(talosctl, talos))
    assert any(f.startswith("FAIL talosctl-version-match: .github/workflows/ci.yaml: env TALOSCTL_VERSION")
               for f in fails(r)), r.stdout


DIGEST = "@sha256:" + "0" * 64


def deployment(image, comment="", digest=DIGEST):
    return f"spec:\n  containers:\n    - name: app\n      image: {image}{digest}{comment}\n"


@pytest.mark.parametrize("line,bad", [
    ("image: example/app:1.0" + DIGEST, False),
    ("image: 'example/app:1.0" + DIGEST + "'", False),
    ("image: example/app:1.0", True),
    ("imageName: ghcr.io/cloudnative-pg/postgresql:18.6", True),
    ("reference: ghcr.io/siderolabs/talosctl:v1.14.3", True),
    ("image: example/app:1.0@sha256:abc", True),
    ("image: example/app:1.0  # image-policy: allow frozen", False),
    ("image: siderolabs/sbc-rockchip", False),
])
def test_image_digest(tmp_path, line, bad):
    files = {"apps/x/d.yaml": f"spec:\n  {line}\n", "docs/x.yaml": "image: example/app:1.0\n",
             "tests/fixtures/apps/x.yaml": "image: example/app:1.0\n"}
    r = policy(tmp_path, files=files)
    got = [f for f in fails(r) if "image-digest" in f]
    assert bool(got) == bad, r.stdout
    if bad:
        assert got[0].startswith("FAIL image-digest: apps/x/d.yaml:2: ")


@pytest.mark.parametrize("image,bad", [
    ("docker.io/library/python:3.15.0", True),
    ("python:3.15.0-alpine3.24", False),
    ("node:24", True),
    ("node:24-alpine", False),
    ("golang:1.26-bookworm", True),
    ("ubuntu:26.04", True),
    ("debian:trixie-slim", False),
    ("gcr.io/distroless/python3-debian13:nonroot", False),
    ("ghcr.io/example/python:3.15.0", False),
])
def test_image_bulky_base(tmp_path, image, bad):
    r = policy(tmp_path, files={"platform/x/deployment.yaml": deployment(image), "docs/x.yaml": deployment("node:24")})
    got = [f for f in fails(r) if "image-bulky-base" in f]
    assert bool(got) == bad, r.stdout
    if bad:
        assert got[0].startswith("FAIL image-bulky-base: platform/x/deployment.yaml:4: ")


def test_image_bulky_base_allow_comment(tmp_path):
    files = {"apps/x/d.yaml": deployment("python:3.15.0", "  # image-policy: allow needs glibc wheels")}
    assert policy(tmp_path, files=files).returncode == 0
    files = {"apps/x/d.yaml": deployment("python:3.15.0", "  # image-policy: allow")}
    assert any("image-bulky-base" in f for f in fails(policy(tmp_path / "b", files=files)))


def variant_policy(tmp_path, before, after, *extra):
    """Commit `before` as the base, write `after` over it, run with --base HEAD."""
    root = tmp_path / "repo"
    r = policy(tmp_path, files=before)
    assert r.returncode == 0, r.stdout
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org",
                    "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base"], check=True)
    for rel, text in after.items():
        write(root, rel, text)
    out = tmp_path / "render"
    return subprocess.run([sys.executable, str(SCRIPTS / "repo_policy.py"), "--render", str(out),
                           "--repo-root", str(root), "--base", "HEAD", *extra], capture_output=True, text=True)


@pytest.mark.parametrize("old,new,bad", [
    ("python:3.14.8-alpine3.24", "python:3.15.0-alpine3.24", False),
    ("python:3.14.8-alpine3.24", "python:3.15.0-alpine3.25", False),
    ("docker.io/library/python:3.14.8-alpine3.24", "docker.io/library/python:3.15.0", True),
    ("debian:bookworm-slim", "debian:trixie-slim", True),
    ("memcached:1.6.45", "memcached:1.6.45-alpine", False),
    ("postgres:18-bookworm", "postgres:18-bookworm-slim", False),
    ("ghcr.io/cloudnative-pg/postgresql:18.6", "ghcr.io/cloudnative-pg/postgresql:18.6-minimal-trixie", False),
    ("ghcr.io/cloudnative-pg/postgresql:18.6", "ghcr.io/cloudnative-pg/postgresql:18.6-trixie", True),
    ("example/app:1.0-bookworm", "example/app:1.0-slim-trixie", True),
    ("example/app:1.0-alpine", "example/app:1.1-slim", True),
    ("plexinc/pms-docker:1.43.4.10903-e5521bd8c", "plexinc/pms-docker:1.43.5.11000-0abc1234d", False),
])
def test_image_variant(tmp_path, old, new, bad):
    r = variant_policy(tmp_path, {"apps/x/d.yaml": deployment(old)}, {"apps/x/d.yaml": deployment(new)})
    got = [f for f in fails(r) if "image-variant" in f]
    assert bool(got) == bad, r.stdout
    assert "image-variant" in r.stdout


@pytest.mark.parametrize("extra,exempt", [
    (["--pr-title", "fix(keycloak): put keycloak-db back on the 17.11 image"], False),
    (["--pr-title", "revert: fix(cnpg): minimal images (auto)"], True),
    (["--pr-title", 'Revert "fix(cnpg): minimal images"'], True),
    (["--pr-branch", "auto-revert/d52a5f6b2f36"], True),
    (["--pr-branch", "fix/auto-revert-docs"], False),
])
def test_image_variant_reverts_are_exempt(tmp_path, extra, exempt):
    old = "ghcr.io/cloudnative-pg/postgresql:17.11-minimal-trixie"
    r = variant_policy(tmp_path, {"apps/x/d.yaml": deployment(old)},
                       {"apps/x/d.yaml": deployment("ghcr.io/cloudnative-pg/postgresql:17.11")}, *extra)
    assert (r.returncode == 0) == exempt, r.stdout
    assert ("image-variant: skipped" in r.stdout) == exempt


def test_image_variant_allow_and_new_image(tmp_path):
    before = {"apps/x/d.yaml": deployment("example/app:1.0-alpine")}
    after = {"apps/x/d.yaml": deployment("example/app:1.1", "  # image-policy: allow upstream dropped alpine"),
             "apps/y/d.yaml": deployment("other/app:2.0")}
    assert variant_policy(tmp_path, before, after).returncode == 0


def test_image_variant_unknown_base(tmp_path):
    r = policy(tmp_path, files={"apps/x/d.yaml": deployment("example/app:1.0")})
    out = tmp_path / "render"
    r = subprocess.run([sys.executable, str(SCRIPTS / "repo_policy.py"), "--render", str(out),
                        "--repo-root", str(tmp_path / "repo"), "--base", "0" * 40], capture_output=True, text=True)
    assert fails(r) == [f"FAIL image-variant: base {'0' * 40} is not in the checkout"], r.stdout


SITE_IMAGE = "ghcr.io/ned-si/homelab-site"
SITE_WORKFLOW = f"""\
on:
  push:
    branches: [main]
    paths:
      - site/**
      - .github/workflows/site-publish.yaml
env:
  IMAGE: {SITE_IMAGE}
"""


def smoke_job(checks, curl="b"):
    script = "fail=0\n" + "".join(f"{c}\n" for c in checks) + 'exit "$fail"\n'
    return json.dumps({"apiVersion": "batch/v1", "kind": "Job",
                       "metadata": {"name": "postsync-smoke", "annotations": {"argocd.argoproj.io/hook": "PostSync"}},
                       "spec": {"template": {"spec": {"containers": [
                           {"name": "smoke", "image": f"curlimages/curl:8.23.0@sha256:{curl * 64}",
                            "command": ["/bin/sh", "-c", script, "postsync-smoke"]}]}}}}) + "\n"


def site_files(digest="a", checks=("expect 200 https://charts.nedsi.io/",), curl="b", page="hello\n"):
    image = f"image: {SITE_IMAGE}:main@sha256:{digest * 64}\n"
    return {".github/workflows/site-publish.yaml": SITE_WORKFLOW, ".gitattributes": "deploy/** linguist-generated\n",
            "apps/website/deployment.yaml": image,
            "deploy/apps/website/deployment-website.yaml": image,
            "deploy/apps/website/job-postsync-smoke.yaml": smoke_job(checks, curl),
            "site/content/index.md": page}


def smoke_policy(tmp_path, commits, after, *extra):
    """Commit each tree of `commits` in turn (the last is the base), write `after`, run with --base HEAD."""
    root = tmp_path / "repo"
    r = policy(tmp_path, files=commits[0])
    assert r.returncode == 0, r.stdout
    for files in commits:
        for rel, text in files.items():
            write(root, rel, text)
        subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org",
                        "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "c"], check=True)
    for rel, text in after.items():
        write(root, rel, text)
    return subprocess.run([sys.executable, str(SCRIPTS / "repo_policy.py"), "--render", str(tmp_path / "render"),
                           "--repo-root", str(root), "--base", "HEAD", *extra], capture_output=True, text=True)


FR = "expect 200 https://charts.nedsi.io/fr/"
SMOKE = "deploy/apps/website/job-postsync-smoke.yaml"


def test_smoke_after_image_same_pr_as_sources(tmp_path):
    """#1894: the French pages (image sources) and their smoke case in one PR; auto-rollback reverted it (#1896)."""
    after = site_files(checks=("expect 200 https://charts.nedsi.io/", FR), page="bonjour\n")
    r = smoke_policy(tmp_path, [site_files()], after)
    got = [f for f in fails(r) if "smoke-after-image" in f]
    assert len(got) == 1 and got[0].startswith(f"FAIL smoke-after-image: {SMOKE}: ")
    assert "site/content/index.md" in got[0], r.stdout


@pytest.mark.parametrize("history,after,bad", [
    # The sources are deployed (a digest bump follows them): a new smoke case is free.
    ([site_files(), site_files(page="bonjour\n"), site_files(digest="c", page="bonjour\n")],
     site_files(digest="c", checks=("expect 200 https://charts.nedsi.io/", FR), page="bonjour\n"), False),
    # The sources changed after the last bump: the smoke waits for the next one.
    ([site_files(), site_files(page="bonjour\n")],
     site_files(checks=("expect 200 https://charts.nedsi.io/", FR), page="bonjour\n"), True),
    # ... or comes with it (#1901).
    ([site_files(), site_files(page="bonjour\n")],
     site_files(digest="c", checks=("expect 200 https://charts.nedsi.io/", FR), page="bonjour\n"), False),
    # A Renovate bump of the smoke's own curl image adds no check.
    ([site_files(), site_files(page="bonjour\n")], site_files(curl="d", page="bonjour\n"), False),
])
def test_smoke_after_image_waits_for_the_digest_bump(tmp_path, history, after, bad):
    r = smoke_policy(tmp_path, history, after)
    got = [f for f in fails(r) if "smoke-after-image" in f]
    assert bool(got) == bad, r.stdout
    assert "smoke-after-image" in r.stdout
    if bad:
        assert "after its last digest bump" in got[0]


def test_smoke_after_image_removal_and_reverts(tmp_path):
    before = site_files(checks=("expect 200 https://charts.nedsi.io/", FR))
    removed = site_files(page="bonjour\n")
    assert smoke_policy(tmp_path / "a", [before], removed).returncode == 0
    added = site_files(checks=("expect 200 https://charts.nedsi.io/", FR), page="bonjour\n")
    r = smoke_policy(tmp_path / "b", [site_files()], added, "--pr-branch", "auto-revert/9127b89c")
    assert r.returncode == 0 and "smoke-after-image: skipped" in r.stdout, r.stdout


def test_k8s_version_missing_in_talconfig_fails(tmp_path):
    files = k8s_tree()
    files["talos/talconfig.yaml"] = "clusterName: x\n"
    r = policy(tmp_path, files=files)
    assert fails(r) == ["FAIL k8s-version-match: talos/talconfig.yaml: no kubernetesVersion of the form vX.Y.Z"]


RUNBOOK = "https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/"


def alert_tree(url=RUNBOOK + "DiskGone.md", runbook=True, index=True, extra=None):
    ann = f"            runbook_url: {url}\n" if url else ""
    files = {
        "platform/x/rules.yaml": (
            "apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata:\n  name: x\n"
            "spec:\n  groups:\n    - name: x\n      rules:\n"
            "        - alert: DiskGone\n          expr: up == 0\n"
            "          labels:\n            action: human\n          annotations:\n" + ann +
            "            summary: s\n"
            "        - alert: DiskSlow\n          expr: up == 0\n"
            "          labels:\n            action: auto\n          annotations:\n            summary: s\n"),
    }
    files["tests/prometheus/x_test.yaml"] = (
        "rule_files: [x.yaml]\ntests:\n  - interval: 1m\n    input_series: []\n    alert_rule_test:\n"
        "      - {eval_time: 1m, alertname: DiskGone, exp_alerts: []}\n"
        "      - {eval_time: 1m, alertname: DiskSlow, exp_alerts: []}\n")
    files["tests/alertmanager/routes.txt"] = (
        "# receiver labels\nntfy alertname=DiskGone severity=warning\nnull alertname=DiskSlow\n"
        "ntfy alertname=etcdNoLeader severity=critical\nntfy alertname=Any severity=critical category=security\n")
    if runbook:
        files["docs/runbooks/alerts/DiskGone.md"] = "# DiskGone\n"
    if index:
        files["docs/runbooks/alerts/README.md"] = "- [DiskGone](DiskGone.md)\n\n| `etcdNoLeader` | x |\n"
    files.update(extra or {})
    return files


def runbook_fails(tmp_path, **kw):
    return [x for x in fails(policy(tmp_path, files=alert_tree(**kw))) if "alert-runbooks" in x]


def test_alert_runbooks_pass(tmp_path):
    r = policy(tmp_path, files=alert_tree())
    assert r.returncode == 0, r.stdout
    assert "alert-runbooks" in r.stdout


@pytest.mark.parametrize("kw,needle", [
    ({"url": None}, "DiskGone has no runbook_url"),
    ({"url": RUNBOOK + "Other.md"}, "DiskGone has runbook_url"),
    ({"runbook": False}, "DiskGone.md is missing"),
    ({"index": False}, "README.md does not link DiskGone.md"),
    ({"extra": {"docs/runbooks/alerts/DiskSlow.md": "# DiskSlow\n"}}, "DiskSlow.md names no action: human or review alert"),
    ({"index": False, "extra": {"docs/runbooks/alerts/README.md": "- [DiskGone](DiskGone.md)\n"}},
     "etcdNoLeader pages but has no page and no row"),
])
def test_alert_runbooks_fail(tmp_path, kw, needle):
    assert any(needle in x for x in runbook_fails(tmp_path, **kw))


def test_alert_runbooks_auto_alert_url_must_resolve(tmp_path):
    files = alert_tree()
    files["platform/x/rules.yaml"] = files["platform/x/rules.yaml"].replace(
        "action: auto\n          annotations:\n",
        f"action: auto\n          annotations:\n            runbook_url: {RUNBOOK}DiskSlow.md\n")
    assert any("DiskSlow has runbook_url" in x for x in fails(policy(tmp_path, files=files)))
    files["docs/runbooks/alerts/DiskSlow.md"] = "# DiskSlow\n"
    # A page for an auto alert is still stale: pages are for action: human and review alerts.
    assert [x for x in fails(policy(tmp_path / "b", files=files)) if "alert-runbooks" in x] == [
        "FAIL alert-runbooks: docs/runbooks/alerts/DiskSlow.md names no action: human or review alert"]


def test_alert_runbooks_review_alert_needs_a_page(tmp_path):
    files = alert_tree()
    files["platform/x/rules.yaml"] = files["platform/x/rules.yaml"].replace("action: auto", "action: review")
    assert any("DiskSlow has no runbook_url" in x for x in fails(policy(tmp_path, files=files)))
    files["platform/x/rules.yaml"] = files["platform/x/rules.yaml"].replace(
        "action: review\n          annotations:\n",
        f"action: review\n          annotations:\n            runbook_url: {RUNBOOK}DiskSlow.md\n")
    files["docs/runbooks/alerts/DiskSlow.md"] = "# DiskSlow\n"
    files["docs/runbooks/alerts/README.md"] += "- [DiskSlow](DiskSlow.md)\n"
    r = policy(tmp_path / "b", files=files)
    assert [x for x in fails(r) if "alert-runbooks" in x] == [], r.stdout


GAPS = "ci/pod-hardening-gaps.txt"
APP = "mealie/Deployment/app/app"


def hardened(name="app", ns="mealie", kind="Deployment"):
    c = {"name": name, "image": "x", "readinessProbe": {"tcpSocket": {"port": 8080}},
         "livenessProbe": {"tcpSocket": {"port": 8080}},
         "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}}}
    pod = {"automountServiceAccountToken": False, "containers": [c],
           "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "seccompProfile": {"type": "RuntimeDefault"}}}
    api = "batch/v1" if kind == "Job" else "apps/v1"
    return {"apiVersion": api, "kind": kind, "metadata": {"name": name, "namespace": ns},
            "spec": {"template": {"spec": pod}}}


def binding(sa, ns="mealie", kind="RoleBinding"):
    meta = {"name": "b", "namespace": ns} if kind == "RoleBinding" else {"name": "b"}
    return {"apiVersion": "rbac.authorization.k8s.io/v1", "kind": kind, "metadata": meta,
            "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": "view"},
            "subjects": [{"kind": "ServiceAccount", "name": sa, "namespace": ns}]}


def hardening(tmp_path, docs, gaps="# none\n", files=None):
    f = {"scripts/ci/kyverno.sh": 'EXCLUDED_NAMESPACES="kube-system argo"\n'}
    if gaps is not None:
        f[GAPS] = gaps
    f.update(files or {})
    r = policy(tmp_path, files=f, renders=[("mealie", "2+3", "apps", "mealie", docs)])
    assert "pod-hardening" in r.stdout, r.stdout
    return [x.removeprefix("FAIL pod-hardening: ") for x in fails(r) if x.startswith("FAIL pod-hardening")]


def test_pod_hardening_hardened_passes(tmp_path):
    job = hardened("once", kind="Job")
    del job["spec"]["template"]["spec"]["containers"][0]["livenessProbe"]
    assert hardening(tmp_path, [hardened(), job]) == []


def test_pod_hardening_inactive_without_its_files(tmp_path):
    r = policy(tmp_path, renders=[("mealie", "2+3", "apps", "mealie", [{"apiVersion": "apps/v1", "kind": "Deployment",
                                                                        "metadata": {"name": "a"}, "spec": {}}])])
    assert "pod-hardening" not in r.stdout


def _pod(d):
    return d["spec"]["template"]["spec"]


def _ctr(d):
    return _pod(d)["containers"][0]


@pytest.mark.parametrize("check,mutate,what", [
    ("probes", lambda d: _ctr(d).pop("livenessProbe"), "no livenessProbe"),
    ("seccomp", lambda d: _pod(d)["securityContext"].pop("seccompProfile"), "seccompProfile.type is unset"),
    ("privilege-escalation", lambda d: _ctr(d)["securityContext"].update(allowPrivilegeEscalation=True),
     "allowPrivilegeEscalation is not false"),
    ("capabilities", lambda d: _ctr(d)["securityContext"].update(capabilities={"add": ["NET_BIND_SERVICE"]}),
     "capabilities.drop lacks ALL"),
    ("non-root", lambda d: _pod(d)["securityContext"].pop("runAsNonRoot"), "runAsNonRoot is not true"),
])
def test_pod_hardening_each_check_fails(tmp_path, check, mutate, what):
    d = hardened()
    mutate(d)
    assert hardening(tmp_path, [d]) == [
        f'{APP} fails {check} ({what}); fix it or add "{APP} {check} <reason>" to {GAPS}']
    assert hardening(tmp_path / "b", [d], gaps=f"{APP} {check} #726 task 4\n") == []


def test_pod_hardening_token_of_default_account(tmp_path):
    d = hardened()
    del _pod(d)["automountServiceAccountToken"]
    ref = "mealie/Deployment/app/*"
    assert hardening(tmp_path, [d]) == [
        f'{ref} fails token (runs as ServiceAccount default with its token mounted); '
        f'fix it or add "{ref} token <reason>" to {GAPS}']
    assert hardening(tmp_path / "b", [d], gaps=f"{ref} token #726 task 18\n") == []
    other = copy.deepcopy(d)
    other["metadata"]["namespace"] = "kube-system"
    assert hardening(tmp_path / "c", [other]) == []


def test_pod_hardening_own_account_needs_a_binding_in_app_namespaces(tmp_path):
    d = hardened()
    del _pod(d)["automountServiceAccountToken"]
    _pod(d)["serviceAccountName"] = "app"
    assert hardening(tmp_path, [d]) == [
        "mealie/Deployment/app/* fails token (ServiceAccount app is named by no RoleBinding or ClusterRoleBinding "
        'and its token is mounted); fix it or add "mealie/Deployment/app/* token <reason>" to ' + GAPS]
    assert hardening(tmp_path / "b", [d, binding("app")]) == []
    assert hardening(tmp_path / "c", [d, binding("app", kind="ClusterRoleBinding")]) == []
    platform = copy.deepcopy(d)
    platform["metadata"]["namespace"] = "monitoring"
    assert hardening(tmp_path / "d", [platform]) == []


def test_pod_hardening_default_account_binding_fails(tmp_path):
    assert hardening(tmp_path, [hardened(), binding("default")]) == [
        "RoleBinding mealie/b grants mealie/default; give the Pod its own ServiceAccount"]
    assert hardening(tmp_path / "b", [hardened(), binding("default", ns="argo")]) == []


def root_profile(caps):
    d = hardened()
    del _pod(d)["securityContext"]["runAsNonRoot"]
    del _pod(d)["securityContext"]["runAsUser"]
    _ctr(d)["securityContext"]["capabilities"] = {"drop": ["ALL"], "add": caps}
    return d


def test_pod_hardening_root_profile_needs_its_non_root_line(tmp_path):
    line = f"{APP} non-root root profile: sets UMASK=002\n"
    assert hardening(tmp_path, [root_profile(["CHOWN", "KILL"])], gaps=line) == []
    assert hardening(tmp_path / "b", [root_profile(["CHOWN", "KILL"])]) == [
        f'{APP} fails capabilities (capabilities.add has CHOWN, KILL); fix it or add "{APP} capabilities <reason>" '
        f"to {GAPS}",
        f'{APP} fails non-root (runAsNonRoot is not true); fix it or add "{APP} non-root <reason>" to {GAPS}']
    assert hardening(tmp_path / "c", [root_profile(["CHOWN", "SYS_ADMIN"])], gaps=line) == [
        f'{APP} fails capabilities (capabilities.add has SYS_ADMIN); fix it or add "{APP} capabilities <reason>" '
        f"to {GAPS}"]


def test_pod_hardening_container_seccomp_overrides_the_pod(tmp_path):
    d = hardened()
    _ctr(d)["securityContext"]["seccompProfile"] = {"type": "Unconfined"}
    assert hardening(tmp_path, [d]) == [
        f'{APP} fails seccomp (seccompProfile.type is Unconfined); fix it or add "{APP} seccomp <reason>" to {GAPS}']
    d = hardened()
    del _pod(d)["securityContext"]["seccompProfile"]
    _ctr(d)["securityContext"]["seccompProfile"] = {"type": "RuntimeDefault"}
    assert hardening(tmp_path / "b", [d]) == []


def test_pod_hardening_native_sidecar_is_long_running(tmp_path):
    d = hardened()
    init = copy.deepcopy(_ctr(d))
    del init["readinessProbe"], init["livenessProbe"]
    _pod(d)["initContainers"] = [dict(init, name="wait"), dict(init, name="proxy", restartPolicy="Always")]
    ref = "mealie/Deployment/app/proxy"
    assert hardening(tmp_path, [d]) == [
        f'{ref} fails probes (no readinessProbe, no livenessProbe); fix it or add "{ref} probes <reason>" to {GAPS}']


def test_pod_hardening_stale_lines_fail(tmp_path):
    gaps = f"# comment\n\n{APP} seccomp #726 task 4\nmealie/Deployment/gone/gone probes #726 task 4\n"
    assert hardening(tmp_path, [hardened()], gaps=gaps) == [
        f"{GAPS}:3: {APP} seccomp is no longer a gap; remove the line",
        f"{GAPS}:4: mealie/Deployment/gone/gone probes is no longer a gap; remove the line"]


def test_pod_hardening_malformed_lines_fail(tmp_path):
    d = hardened()
    _ctr(d).pop("livenessProbe")
    gaps = (f"{APP} probes\n"
            f"mealie/app probes #726 task 4\n"
            f"{APP} rootless #726 task 4\n"
            f"{APP} token #726 task 4\n"
            "mealie/Deployment/app/* probes #726 task 4\n"
            f"{APP} probes #726 task 4\n"
            f"{APP} probes #726 task 4\n")
    assert hardening(tmp_path, [d], gaps=gaps) == [
        f"{GAPS}:1: malformed line (want: <namespace>/<kind>/<name>/<container> <check> <reason>)",
        f"{GAPS}:2: malformed reference mealie/app (want <namespace>/<kind>/<name>/<container>)",
        f"{GAPS}:3: unknown check rootless (one of probes, seccomp, privilege-escalation, capabilities, non-root, "
        "token)",
        f"{GAPS}:4: token takes * as container",
        f"{GAPS}:5: probes takes a container name, not *",
        f"{GAPS}:7: duplicate of line 6"]


def test_pod_hardening_missing_gaps_file_refuses(tmp_path):
    assert hardening(tmp_path, [hardened()], gaps=None) == [f"{GAPS} not found; refusing to pass"]


def test_pod_hardening_app_namespace_must_be_listed(tmp_path):
    app = ("apiVersion: argoproj.io/v1alpha1\nkind: Application\nmetadata:\n  name: scratch\n  namespace: argo\n"
           "spec:\n  destination:\n    namespace: scratch\n")
    assert hardening(tmp_path, [hardened()], files={"clusters/homelab/apps/scratch.yaml": app}) == [
        "scratch: namespace scratch is not in APP_NAMESPACES; add it"]
    ok = app.replace("namespace: scratch\n", "namespace: mealie\n")
    assert hardening(tmp_path / "b", [hardened()], files={"clusters/homelab/apps/scratch.yaml": ok}) == []


# -- regression rules: each test reproduces the bug of the PR it names --------

def rule_fails(r, rule):
    return [f for f in fails(r) if f.startswith(f"FAIL {rule}:")]


def route(name, ns, rules, section="https", hostnames=("app.example.org",)):
    return {"apiVersion": "gateway.networking.k8s.io/v1", "kind": "HTTPRoute",
            "metadata": {"name": name, "namespace": ns},
            "spec": {"parentRefs": [{"name": "shared", "sectionName": section}], "hostnames": list(hostnames),
                     "rules": rules}}


def test_rwo_rollout_202(tmp_path):
    # #202: the *arr apps rolled with the default maxSurge; the new pod waited on the old one's RWO volume.
    pvc = {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "metadata": {"name": "sonarr-config", "namespace": "theater"},
           "spec": {"accessModes": ["ReadWriteOnce"]}}
    dep = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "sonarr", "namespace": "theater"},
           "spec": {"template": {"spec": {"volumes": [{"name": "c", "persistentVolumeClaim": {"claimName": "sonarr-config"}}]}}}}
    r = policy(tmp_path, renders=[("theater", "2+3", "apps", "theater", [pvc, dep])])
    assert rule_fails(r, "rwo-rollout") == [
        "FAIL rwo-rollout: theater: Deployment theater/sonarr mounts ReadWriteOnce PVC sonarr-config and rolls with "
        "maxSurge 25%: the new pod cannot attach the volume (#202); use Recreate or maxSurge: 0"]
    for strategy in ({"type": "Recreate"}, {"type": "RollingUpdate", "rollingUpdate": {"maxSurge": 0}}):
        dep["spec"]["strategy"] = strategy
        r = policy(tmp_path / strategy["type"], renders=[("theater", "2+3", "apps", "theater", [pvc, dep])])
        assert rule_fails(r, "rwo-rollout") == []


def test_container_env_unique_1371(tmp_path):
    # #1371: NODE_EXTRA_CA_CERTS set by the chart and by our values; the Deployment failed to sync.
    env = [{"name": "NODE_EXTRA_CA_CERTS", "value": "/a"}, {"name": "X", "value": "1"},
           {"name": "NODE_EXTRA_CA_CERTS", "value": "/b"}]
    dep = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "ctl", "namespace": "democratic-csi"},
           "spec": {"template": {"spec": {"containers": [{"name": "csi-driver", "env": env}]}}}}
    r = policy(tmp_path, renders=[("democratic-csi", "2+3", "infrastructure", "democratic-csi", [dep])])
    assert rule_fails(r, "container-env-unique") == [
        "FAIL container-env-unique: democratic-csi: Deployment democratic-csi/ctl container csi-driver sets env "
        "NODE_EXTRA_CA_CERTS twice"]
    env.pop()
    r = policy(tmp_path / "b", renders=[("democratic-csi", "2+3", "infrastructure", "democratic-csi", [dep])])
    assert rule_fails(r, "container-env-unique") == []


def test_cookieless_backends_1176(tmp_path):
    # #1176: the ~7 KB theater-sso cookies reached Plex, which answers 400 above ~5 KB of headers.
    rule = {"backendRefs": [{"name": "plex", "port": 32400}], "filters": []}
    r = policy(tmp_path, renders=[("theater", "2+3", "apps", "theater", [route("theater", "theater", [rule])])])
    assert len(rule_fails(r, "cookieless-backends")) == 1
    rule["filters"] = [{"type": "RequestHeaderModifier", "requestHeaderModifier": {"remove": ["Cookie"]}}]
    r = policy(tmp_path / "b", renders=[("theater", "2+3", "apps", "theater", [route("theater", "theater", [rule])])])
    assert rule_fails(r, "cookieless-backends") == []


def test_cnpg_full_image_keycloak_db(tmp_path):
    # Postmortem 2026-10-15 (#419): keycloak-db crash-looped on the minimal image, which lacks its locale.
    cl = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": {"name": "keycloak-db", "namespace": "keycloak"},
          "spec": {"imageName": "ghcr.io/cloudnative-pg/postgresql:17.11-minimal-trixie@sha256:" + "a" * 64}}
    r = policy(tmp_path, renders=[("keycloak", "2+3", "platform", "keycloak", [cl])])
    assert len(rule_fails(r, "cnpg-full-image")) == 1
    cl["spec"]["imageName"] = "ghcr.io/cloudnative-pg/postgresql:17.11@sha256:" + "a" * 64
    r = policy(tmp_path / "b", renders=[("keycloak", "2+3", "platform", "keycloak", [cl])])
    assert rule_fails(r, "cnpg-full-image") == []


@pytest.mark.parametrize("value, bad", [
    ("read-only CloudWatch, Cost Explorer and bucket listing for Grafana", True),  # #424
    ("restic writer for ${each.value}/ (namespace ${each.key})", True),  # #1363
    ("restic writer for ${each.value}/, namespace ${each.key}", True),  # #1364
    ("restic writer for ${each.value}/ in namespace ${each.key}", False),
])
def test_aws_tag_values(tmp_path, value, bad):
    tf = f'resource "aws_iam_user" "u" {{\n  name = "u"\n  tags = {{\n    Purpose = "{value}"\n    Managed = "opentofu"\n  }}\n}}\n'
    r = policy(tmp_path, files={"bootstrap/aws-backup/main.tf": tf})
    assert bool(rule_fails(r, "aws-tag-values")) is bad


def test_sso_only_login(tmp_path):
    # #348 Argo CD local admin, #1006 Dex, #1321 Grafana password form (pentest E2), #1181 the *arr own login.
    argocd = "configs:\n  cm:\n    admin.enabled: true\ndex:\n  enabled: true\n"
    kps = "grafana:\n  grafana.ini:\n    auth:\n      login_maximum_lifetime_duration: 24h\n"
    dep = {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "sonarr", "namespace": "theater"},
           "spec": {"template": {"spec": {"containers": [{"name": "sonarr", "env": [{"name": "TZ", "value": "UTC"}]}]}}}}
    files = {"bootstrap/argocd-values.yaml": argocd, "platform/kube-prometheus-stack/values.yaml": kps}
    r = policy(tmp_path, files=files, renders=[("theater", "2+3", "apps", "theater", [dep])])
    got = rule_fails(r, "sso-only-login")
    assert [f for f in got if "(#348)" in f] and [f for f in got if "(#1006)" in f]
    assert [f for f in got if "(#1321)" in f] and [f for f in got if "(#1181)" in f]
    files = {"bootstrap/argocd-values.yaml": 'configs:\n  cm:\n    admin.enabled: "false"\ndex:\n  enabled: false\n',
             "platform/kube-prometheus-stack/values.yaml": kps + "      disable_login_form: true\n"}
    dep["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "SONARR__AUTH__METHOD", "value": "External"})
    r = policy(tmp_path / "b", files=files, renders=[("theater", "2+3", "apps", "theater", [dep])])
    assert rule_fails(r, "sso-only-login") == []


def test_router_forwards_38(tmp_path):
    # #38: LB-IPAM handed out pool addresses in order; the router forwards pointed at the wrong ones.
    def svc(ns, name, ip):
        ann = {"lbipam.cilium.io/ips": ip} if ip else {}
        return {"apiVersion": "v1", "kind": "Service", "metadata": {"name": name, "namespace": ns, "annotations": ann},
                "spec": {"type": "LoadBalancer"}}
    docs = [svc("theater", "qbittorrent-seed", None), svc("syncthing", "syncthing-protocol", "192.168.1.201")]
    r = policy(tmp_path, renders=[("all", "2+3", "apps", "theater", docs)])
    assert rule_fails(r, "router-forwards") == [
        "FAIL router-forwards: Service theater/qbittorrent-seed must be a LoadBalancer with lbipam.cilium.io/ips: "
        "192.168.1.200, the address the router forwards to (#38)"]
    docs[0] = svc("theater", "qbittorrent-seed", "192.168.1.200")
    assert rule_fails(policy(tmp_path / "b", renders=[("all", "2+3", "apps", "theater", docs)]), "router-forwards") == []


def test_route_match_unique_1088(tmp_path):
    # #1088: a second /arr/bazarr rule straight to bazarr, shadowed by the theater-sso one; a reorder skips SSO.
    m = [{"path": {"type": "PathPrefix", "value": "/arr/bazarr"}}]
    sso = {"matches": m, "backendRefs": [{"name": "theater-sso"}]}
    direct = {"matches": m, "backendRefs": [{"name": "bazarr"}]}
    r = policy(tmp_path, renders=[("theater", "2+3", "apps", "theater", [route("theater", "theater", [sso, direct])])])
    assert rule_fails(r, "route-match-unique") == [
        "FAIL route-match-unique: theater: HTTPRoute theater/theater rule 1 repeats a match of theater: HTTPRoute "
        "theater/theater rule 0 on app.example.org: one of them never serves, and a reorder can skip the SSO proxy "
        "(#1088)"]
    other = route("other", "theater", [direct], hostnames=("other.example.org",))
    r = policy(tmp_path / "b", renders=[("theater", "2+3", "apps", "theater", [route("theater", "theater", [sso]), other])])
    assert rule_fails(r, "route-match-unique") == []


def test_sso_proxy_unverified_email(tmp_path):
    # #606 (theater-sso) and #494 (headlamp-sso): callback 500, "email in id_token isn't verified".
    cfg = "providers:\n  - id: keycloak\n    oidcConfig:\n      issuerURL: https://auth.example.org/realms/homelab\n"
    cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "theater-sso", "namespace": "theater"},
          "data": {"oauth2-proxy.yaml": cfg}}
    r = policy(tmp_path, renders=[("theater", "2+3", "apps", "theater", [cm])])
    assert len(rule_fails(r, "sso-proxy-unverified-email")) == 1
    cm["data"]["oauth2-proxy.yaml"] = cfg + "      insecureAllowUnverifiedEmail: true\n"
    r = policy(tmp_path / "b", renders=[("theater", "2+3", "apps", "theater", [cm])])
    assert rule_fails(r, "sso-proxy-unverified-email") == []


def test_https_redirect_scheme_1337(tmp_path):
    # #1337: the watch alias redirect set scheme: https; Cilium never matched it on the https listener (404).
    redirect = {"filters": [{"type": "RequestRedirect", "requestRedirect": {"scheme": "https", "hostname": "x"}}]}
    r = policy(tmp_path, renders=[("theater", "2+3", "apps", "theater", [route("watch", "theater", [redirect])])])
    assert len(rule_fails(r, "https-redirect-scheme")) == 1
    redirect["filters"][0]["requestRedirect"].pop("scheme")
    r = policy(tmp_path / "b", renders=[("theater", "2+3", "apps", "theater", [route("watch", "theater", [redirect])])])
    assert rule_fails(r, "https-redirect-scheme") == []
    # The :80 listener's redirect to https is what scheme is for.
    up = {"filters": [{"type": "RequestRedirect", "requestRedirect": {"scheme": "https"}}]}
    r = policy(tmp_path / "c", renders=[("gw", "2+3", "infrastructure", "gateway", [route("r", "gateway", [up], "http")])])
    assert rule_fails(r, "https-redirect-scheme") == []


def test_tailscale_ingress_backend_1328(tmp_path):
    # #1328: the Tailscale operator rejected keycloak-admin, whose backend `keycloak` is headless.
    ing = {"apiVersion": "networking.k8s.io/v1", "kind": "Ingress", "metadata": {"name": "keycloak-admin", "namespace": "keycloak"},
           "spec": {"ingressClassName": "tailscale", "defaultBackend": {"service": {"name": "keycloak", "port": {"number": 8080}}}}}
    headless = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "keycloak", "namespace": "keycloak"},
                "spec": {"clusterIP": "None"}}
    plain = {"apiVersion": "v1", "kind": "Service", "metadata": {"name": "keycloak-http", "namespace": "keycloak"},
             "spec": {"type": "ClusterIP"}}
    r = policy(tmp_path, renders=[("keycloak", "2+3", "platform", "keycloak", [ing, headless, plain])])
    assert len(rule_fails(r, "tailscale-ingress-backend")) == 1
    ing["spec"]["defaultBackend"]["service"]["name"] = "keycloak-http"
    r = policy(tmp_path / "b", renders=[("keycloak", "2+3", "platform", "keycloak", [ing, headless, plain])])
    assert rule_fails(r, "tailscale-ingress-backend") == []


def test_bootstrap_tracks_main_113(tmp_path):
    # #113: target_revision defaulted to the retired `deployed` tag; a bootstrap failed with revision not found.
    tf = 'variable "target_revision" {\n  description = "x"\n  type        = string\n  default     = "deployed"\n}\n'
    r = policy(tmp_path, files={"bootstrap/variables.tf": tf})
    assert len(rule_fails(r, "bootstrap-tracks-main")) == 1
    r = policy(tmp_path / "b", files={"bootstrap/variables.tf": tf.replace('"deployed"', '"main"')})
    assert rule_fails(r, "bootstrap-tracks-main") == []


def paperless(env, probe_headers=None):
    probe = {"httpGet": {"path": "/", "port": 8000, "httpHeaders": probe_headers or []}}
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "paperless", "namespace": "paperless"},
            "spec": {"template": {"spec": {"containers": [{"name": "paperless", "env": env, "readinessProbe": probe}]}}}}


def test_paperless_env(tmp_path):
    # #194: no PAPERLESS_SECRET_KEY, sessions signed with Django's default key.
    # #1466: Paperless 3.5.0 answered 400 to http://paperless:8000 and to the probe's pod IP.
    url = {"name": "PAPERLESS_URL", "value": "https://archive.example.org"}
    r = policy(tmp_path, renders=[("paperless", "2+3", "apps", "paperless", [paperless([url])])])
    got = rule_fails(r, "paperless-env")
    assert len(got) == 2 and "(#194)" in got[0] and "(#1466)" in got[1]
    env = [url, {"name": "PAPERLESS_SECRET_KEY", "valueFrom": {"secretKeyRef": {"name": "s", "key": "k"}}},
           {"name": "PAPERLESS_ALLOWED_HOSTS", "value": "archive.example.org,paperless"}]
    dep = paperless(env, [{"name": "Host", "value": "localhost"}])
    assert rule_fails(policy(tmp_path / "b", renders=[("paperless", "2+3", "apps", "paperless", [dep])]),
                      "paperless-env") == []


def test_grafana_admin_secret_980(tmp_path):
    # #980: the chart's random admin Secret changed on every render; Grafana restarted on every sync.
    kps = "grafana:\n  admin:\n    userKey: admin-user\n"
    r = policy(tmp_path, files={"platform/kube-prometheus-stack/values.yaml": kps})
    assert len(rule_fails(r, "grafana-admin-secret")) == 1
    r = policy(tmp_path / "b", files={"platform/kube-prometheus-stack/values.yaml": kps + "    existingSecret: grafana-admin\n"})
    assert rule_fails(r, "grafana-admin-secret") == []


def test_argo_stated_defaults(tmp_path):
    # Fields a webhook defaults kept the app OutOfSync: #64 backendRefs, #267 CNPG plugins,
    # #319 CNPG externalClusters plugin, #282 Probe prober.path and relabeling action.
    rt = route("app", "app", [{"backendRefs": [{"name": "app", "port": 80}]}])
    # immich-db has no exemption (#1845).
    cl = {"apiVersion": "postgresql.cnpg.io/v1", "kind": "Cluster", "metadata": {"name": "immich-db", "namespace": "immich"},
          "spec": {"plugins": [{"name": "barman-cloud.cloudnative-pg.io", "isWALArchiver": True}],
                   "externalClusters": [{"name": "origin", "plugin": {"name": "barman-cloud.cloudnative-pg.io"}}]}}
    pr = {"apiVersion": "monitoring.coreos.com/v1", "kind": "Probe", "metadata": {"name": "p", "namespace": "app"},
          "spec": {"prober": {"url": "bb:9115"},
                   "targets": {"staticConfig": {"relabelingConfigs": [{"sourceLabels": ["__param_target"]}]}}}}
    r = policy(tmp_path, renders=[("app", "2+3", "apps", "app", [rt, cl, pr])])
    got = rule_fails(r, "argo-stated-defaults")
    assert [x for x in ("(#64)", "(#267)", "(#319)", "(#282)") if not any(x in f for f in got)] == []
    rt["spec"]["rules"][0]["backendRefs"][0].update(group="", kind="Service", weight=1)
    cl["spec"]["plugins"][0]["enabled"] = True
    cl["spec"]["externalClusters"][0]["plugin"].update(enabled=True, isWALArchiver=False)
    pr["spec"]["prober"]["path"] = "/probe"
    pr["spec"]["targets"]["staticConfig"]["relabelingConfigs"][0]["action"] = "replace"
    r = policy(tmp_path / "b", renders=[("app", "2+3", "apps", "app", [rt, cl, pr])])
    assert rule_fails(r, "argo-stated-defaults") == []


def test_auth_route_timeout_1380(tmp_path):
    # #1380 (pentest 2026-11-10): the Keycloak route had `request: 0s`, so a client could hold a stream.
    rule = {"backendRefs": [{"name": "keycloak", "port": 8080}], "timeouts": {"request": "0s"}}
    r = policy(tmp_path, renders=[("keycloak", "2+3", "platform", "keycloak", [route("keycloak", "keycloak", [rule])])])
    assert len(rule_fails(r, "auth-route-timeout")) == 1
    rule["timeouts"]["request"] = "60s"
    r = policy(tmp_path / "b", renders=[("keycloak", "2+3", "platform", "keycloak", [route("keycloak", "keycloak", [rule])])])
    assert rule_fails(r, "auth-route-timeout") == []


def test_no_lscr_1635(tmp_path):
    # #1635: lscr.io answered 503 for hours; it only redirects to ghcr.io/linuxserver.
    line = "      image: lscr.io/linuxserver/lazylibrarian:4e8f22d9-ls405@sha256:" + "e" * 64 + "\n"
    r = policy(tmp_path, files={"apps/theater/lazylibrarian.yaml": line})
    assert len(rule_fails(r, "no-lscr")) == 1
    r = policy(tmp_path / "b", files={"apps/theater/lazylibrarian.yaml": line.replace("lscr.io", "ghcr.io")})
    assert rule_fails(r, "no-lscr") == []


def test_restic_readonly_root_973(tmp_path):
    # #973: the Paperless backup's restic container had a writable root filesystem (Trivy KSV-0014).
    cj = cronjob(name="paperless-backup", ns="paperless")
    cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["securityContext"] = {}
    r = policy(tmp_path, renders=[("paperless", "2+3", "apps", "paperless", [cj])])
    assert len(rule_fails(r, "restic-readonly-root")) == 1
    cj["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["securityContext"] = {
        "readOnlyRootFilesystem": True}
    r = policy(tmp_path / "b", renders=[("paperless", "2+3", "apps", "paperless", [cj])])
    assert rule_fails(r, "restic-readonly-root") == []


def test_deleting_policy_filters_2517(tmp_path):
    # #2517: the chart's [*/*,kube-system,*] kept delete-shutdown-pods out of kube-system.
    pol = {"apiVersion": "policies.kyverno.io/v1", "kind": "DeletingPolicy", "metadata": {"name": "delete-shutdown-pods"},
           "spec": {"matchConstraints": {"resourceRules": [{"apiGroups": [""], "apiVersions": ["v1"],
                                                            "resources": ["pods"]}]}}}

    def dep(name, ns):
        return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": name, "namespace": ns}}

    def renders(filters, policies=(pol,)):
        cm = {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "kyverno", "namespace": "kyverno"},
              "data": {"resourceFilters": filters}}
        return [("kyverno", "2+3", "infrastructure", "kyverno", [cm, dep("kyverno-admission-controller", "kyverno")]),
                ("kyverno-policies", "2+3", "infrastructure", "kyverno", list(policies)),
                ("helm-releases/cilium", "4", None, "kube-system", [dep("cilium-operator", "kube-system")])]

    chart = ("[*/*,kyverno,*] [Event,*,*] [*/*,kube-system,*] [Node/?*,*,*] [Pod/?*,mealie,*] "
             "[Pod,kyverno,kyverno-admission-controller-*]")
    assert rule_fails(policy(tmp_path, renders=renders(chart)), "deleting-policy-filters") == [
        "FAIL deleting-policy-filters: kyverno: ConfigMap kyverno/kyverno resourceFilters entry [*/*,kube-system,*] "
        "hides every Pod in kube-system from DeletingPolicy delete-shutdown-pods; the cleanup controller skips what "
        "it matches, and NodeShutdown pods stayed 2 days (#2517)"]
    fixed = chart.replace(" [*/*,kube-system,*]", "")
    r = policy(tmp_path / "b", renders=renders(fixed))
    assert rule_fails(r, "deleting-policy-filters") == [] and "deleting-policy-filters" in r.stdout
    r = policy(tmp_path / "c", renders=renders(chart, policies=()))
    assert "deleting-policy-filters" not in r.stdout
OUTSIDE_HOSTS = ["auth", "cinema", "watch", "media", "archive", "cook", "syncthing", "blog", "homelab", "techradar",
                 "charts", "docs"]
PUBLIC_PROBE = """apiVersion: monitoring.coreos.com/v1
kind: Probe
metadata: {{name: {name}}}
spec:
  jobName: blackbox-public
  interval: {interval}
  module: {module}
  targets:
    staticConfig:
      labels: {{probe: public}}
      static: {static}
      relabelingConfigs:
        - action: replace
          sourceLabels: [__param_target]
          regex: "https://([^.]+)\\\\..*"
          targetLabel: app
          replacement: "$1"
"""


def outside_files(targets, interval="30s", extra_static=()):
    static = [f"https://{h}.lilalala.com/" for h in OUTSIDE_HOSTS] + list(extra_static)
    return {"platform/blackbox-exporter/probes/probes.yaml":
            PUBLIC_PROBE.format(name="public-https", interval=interval, module="http_2xx", static=json.dumps(static))
            + "---\n" + PUBLIC_PROBE.format(name="gated", interval="30s", module="http_gated",
                                            static='["https://gated.lilalala.com/"]'),
            "bootstrap/outside-probe/lambda/targets.json": json.dumps(targets)}


OK_TARGETS = [f"https://{h}.lilalala.com/" for h in OUTSIDE_HOSTS]


@pytest.mark.parametrize("targets,interval,extra,want", [
    (OK_TARGETS, "30s", (), []),
    (OK_TARGETS[:11] + ["https://elsewhere.example.org/"], "30s", (),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: entry 11 is not a target of a public "
      "http_2xx Probe in platform/blackbox-exporter/probes"]),
    (OK_TARGETS[:11] + ["https://gated.lilalala.com/"], "30s", (),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: entry 11 is not a target of a public "
      "http_2xx Probe in platform/blackbox-exporter/probes"]),
    (OK_TARGETS + ["https://wishlist.lilalala.com/"], "30s", ("https://wishlist.lilalala.com/",),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: entry 12 is a hidden app or has no "
      "app label"]),
    (OK_TARGETS + ["https://sonarr.lilalala.com/"], "30s", ("https://sonarr.lilalala.com/",),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: entry 12 is a hidden app or has no "
      "app label"]),
    (OK_TARGETS[:11], "30s", (),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: 11 targets, fewer than 12"]),
    (OK_TARGETS + OK_TARGETS[:1], "30s", (),
     ["FAIL outside-probe: bootstrap/outside-probe/lambda/targets.json: a target is listed twice"]),
    (OK_TARGETS, "1m", (),
     ["FAIL outside-probe: platform/blackbox-exporter/probes/probes.yaml: Probe public-https has interval 1m, "
      "not the 30s the SLO rules divide by"]),
])
def test_outside_probe(tmp_path, targets, interval, extra, want):
    r = policy(tmp_path, files=outside_files(targets, interval, extra))
    assert fails(r) == want
    assert "outside-probe" in r.stdout


def test_outside_probe_real_targets():
    assert len(json.loads((REPO / "bootstrap/outside-probe/lambda/targets.json").read_text())) == 12


def sealed(name, ns="home"):
    return (f"apiVersion: v1\nkind: Secret\nmetadata:\n  name: {name}\n  namespace: {ns}\n"
            "stringData:\n  password: ENC[AES256_GCM,data:x,type:str]\nsops:\n  version: 3.11.0\n")


def ha_pod(**ref):
    """A Home Assistant Deployment; `ref` is one of env, envFrom, volume, projected, with the Secret name."""
    (how, secret), = ref.items()
    optional = how.endswith("_optional")
    how = how.removesuffix("_optional")
    c = {"name": "app", "image": "x"}
    pod = {"containers": [c], "volumes": []}
    if how == "env":
        c["env"] = [{"name": "P", "valueFrom": {"secretKeyRef": {"name": secret, "key": "password",
                                                                  "optional": optional}}}]
    elif how == "envFrom":
        c["envFrom"] = [{"secretRef": {"name": secret}}]
    elif how == "volume":
        pod["volumes"] = [{"name": "s", "secret": {"secretName": secret, "optional": optional}}]
    elif how == "projected":
        pod["volumes"] = [{"name": "s", "projected": {"sources": [{"secret": {"name": secret}}]}}]
    return {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "home-assistant", "namespace": "home"},
            "spec": {"template": {"spec": pod}}}


def ha_deploy(pod):
    return {"deploy/apps/home/deployment-home-assistant.yaml": json.dumps(pod) + "\n"}


def secret_policy(tmp_path, before, after, pod, *extra):
    """Commit `before` as the base, write `after`, run with --base HEAD over a render holding `pod`."""
    root = tmp_path / "repo"
    policy(tmp_path, files=before, renders=[("home", "3", "apps", "home", [pod])])
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.org",
                    "-c", "commit.gpgsign=false", "commit", "-q", "-m", "base"], check=True)
    for rel, text in after.items():
        write(root, rel, text)
    r = subprocess.run([sys.executable, str(SCRIPTS / "repo_policy.py"), "--render", str(tmp_path / "render"),
                        "--repo-root", str(root), "--base", "HEAD", *extra], capture_output=True, text=True)
    return [f for f in fails(r) if "secret-before-consumer" in f], r


BASE_SECRETS = {"apps/secrets/seerr.sops.yaml": sealed("seerr")}


@pytest.mark.parametrize("how", ["env", "envFrom", "volume", "projected"])
def test_secret_before_consumer_same_pr(tmp_path, how):
    """#2672 added Secret home/evohome and Home Assistant's use of it in one PR; the pod waited 5 min (#2681)."""
    pod = ha_pod(**{how: "evohome"})
    after = {"apps/secrets/evohome.sops.yaml": sealed("evohome"), **ha_deploy(pod)}
    got, r = secret_policy(tmp_path, BASE_SECRETS, after, pod)
    assert got == ["FAIL secret-before-consumer: home: Deployment home/home-assistant needs Secret home/evohome, "
                   "which apps/secrets/evohome.sops.yaml adds in this pull request; secrets-apps can sync minutes "
                   "after the app, so its pod waits in CreateContainerConfigError. Merge the Secret in its own "
                   "pull request first (#2672, #2681)"], r.stdout


@pytest.mark.parametrize("before,after,pod", [
    # The Secret merged first: the consumer follows in its own PR.
    ({**BASE_SECRETS, "apps/secrets/evohome.sops.yaml": sealed("evohome")}, ha_deploy(ha_pod(env="evohome")),
     ha_pod(env="evohome")),
    # The Secret alone.
    (BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome")}, ha_pod(env="seerr")),
    # An optional reference starts without it.
    (BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome"), **ha_deploy(ha_pod(env_optional="evohome"))},
     ha_pod(env_optional="evohome")),
    (BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome"),
                    **ha_deploy(ha_pod(volume_optional="evohome"))}, ha_pod(volume_optional="evohome")),
    # Same name, other namespace.
    (BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome", ns="evcc"),
                    **ha_deploy(ha_pod(env="evohome"))}, ha_pod(env="evohome")),
    # A Secret moved between sealed files is not new.
    ({"apps/secrets/a.sops.yaml": sealed("evohome")},
     {"apps/secrets/a.sops.yaml": sealed("seerr"), "apps/secrets/b.sops.yaml": sealed("evohome"),
      **ha_deploy(ha_pod(env="evohome"))}, ha_pod(env="evohome")),
    # A deploy/ pod on the base already needed it: the Secret only moves into git.
    ({**BASE_SECRETS, **ha_deploy(ha_pod(envFrom="evohome"))},
     {"apps/secrets/evohome.sops.yaml": sealed("evohome")}, ha_pod(envFrom="evohome")),
    # A Helm chart's pod (not in deploy/) whose base values name it.
    ({**BASE_SECRETS, "apps/home/values.yaml": "existingSecret: evohome\n"},
     {"apps/secrets/evohome.sops.yaml": sealed("evohome")}, ha_pod(env="evohome")),
])
def test_secret_before_consumer_passes(tmp_path, before, after, pod):
    got, r = secret_policy(tmp_path, before, after, pod)
    assert got == [], r.stdout
    assert "secret-before-consumer" in r.stdout


def hook_job(secret):
    """A PostSync Job with an optional env reference to `secret`, like keycloak-realm-settings."""
    job = ha_pod(env_optional=secret)
    job.update(apiVersion="batch/v1", kind="Job")
    job["metadata"] = {"name": "home-setup", "namespace": "home",
                       "annotations": {"argocd.argoproj.io/hook": "PostSync"}}
    return job


def hook_deploy(job):
    return {"deploy/apps/home/job-home-setup.yaml": json.dumps(job) + "\n"}


def test_secret_before_consumer_hook_job_optional_same_pr(tmp_path):
    """#1620: the realm Job ran before secrets-platform created keycloak-smtp and skipped it."""
    job = hook_job("evohome")
    got, r = secret_policy(tmp_path, BASE_SECRETS,
                           {"apps/secrets/evohome.sops.yaml": sealed("evohome"), **hook_deploy(job)}, job)
    assert len(got) == 1 and "Job home/home-setup needs Secret home/evohome" in got[0], r.stdout


@pytest.mark.parametrize("before,after", [
    # The Secret merged first.
    ({**BASE_SECRETS, "apps/secrets/evohome.sops.yaml": sealed("evohome")}, hook_deploy(hook_job("evohome"))),
    # The Job on the base already named it: only the Secret is added.
    ({**BASE_SECRETS, **hook_deploy(hook_job("evohome"))}, {"apps/secrets/evohome.sops.yaml": sealed("evohome")}),
])
def test_secret_before_consumer_hook_job_passes(tmp_path, before, after):
    got, r = secret_policy(tmp_path, before, after, hook_job("evohome"))
    assert got == [], r.stdout


def test_secret_before_consumer_checks_the_base_namespace(tmp_path):
    """A base deploy/ pod in another namespace does not make home/evohome exist."""
    other = ha_pod(env="evohome")
    other["metadata"]["namespace"] = "evcc"
    before = {**BASE_SECRETS, "deploy/apps/evcc/deployment-evcc.yaml": json.dumps(other) + "\n"}
    pod = ha_pod(env="evohome")
    got, r = secret_policy(tmp_path, before, {"apps/secrets/evohome.sops.yaml": sealed("evohome"), **ha_deploy(pod)},
                           pod)
    assert len(got) == 1, r.stdout


def test_secret_before_consumer_helm_pod_without_base_reference(tmp_path):
    got, r = secret_policy(tmp_path, BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome")},
                           ha_pod(env="evohome"))
    assert len(got) == 1, r.stdout


@pytest.mark.parametrize("extra", [["--pr-title", "revert: feat(home): evohome (auto)"],
                                   ["--pr-branch", "auto-revert/2b89d9b8"]])
def test_secret_before_consumer_reverts_are_exempt(tmp_path, extra):
    pod = ha_pod(env="evohome")
    got, r = secret_policy(tmp_path, BASE_SECRETS, {"apps/secrets/evohome.sops.yaml": sealed("evohome"),
                                                    **ha_deploy(pod)}, pod, *extra)
    assert got == [] and "secret-before-consumer: skipped" in r.stdout, r.stdout


def test_secret_before_consumer_needs_base(tmp_path):
    pod = ha_pod(env="evohome")
    r = policy(tmp_path, files={"apps/secrets/evohome.sops.yaml": sealed("evohome"), **ha_deploy(pod)},
               renders=[("home", "3", "apps", "home", [pod])])
    assert "secret-before-consumer" not in r.stdout
