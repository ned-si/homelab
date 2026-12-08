"""scripts/ci/vuln_scan.py, offline: recorded OSV, KEV, govulncheck and GitHub
responses (tests/fixtures/vuln-scan/recorded/), network and subprocess helpers
replaced."""
from __future__ import annotations

import datetime as dt
import io
import json
import re
import shutil
import subprocess
import urllib.error

import pytest
import yaml

import vuln_scan as vs
from conftest import FIXTURES, REPO, git_init, write

REC = FIXTURES / "vuln-scan" / "recorded"
TODAY = dt.date(2026, 12, 7)
NOW = dt.datetime(2026, 12, 7, 12, tzinfo=dt.timezone.utc)
SHA = "a" * 40


def rec(name: str):
    return json.loads((REC / name).read_text())


def ago(days: float) -> str:
    return (NOW - dt.timedelta(days=days)).isoformat().replace("+00:00", "Z")


def fatal(fn, *args) -> str:
    with pytest.raises(vs.Fatal) as e:
        fn(*args)
    return str(e.value)


# ---- inventory parsers


def test_requirements_hash_pinned():
    text = (REPO / "ci" / "requirements-ci.txt").read_text()
    items = vs.parse_requirements("ci/requirements-ci.txt", text, "ci")
    pins = {(i["package"], i["version"]) for i in items}
    assert ("pytest", "9.2.0") in pins
    assert all(i["component"] == "ci" and i["ecosystem"] == "PyPI" for i in items)
    assert items[0]["file"] == "ci/requirements-ci.txt:3"


def test_requirements_fuzz_shape_skips_pip_options():
    text = "# Atheris\n--only-binary :all:\natheris==3.1.0 \\\n    --hash=sha256:ec5e \\\n    --hash=sha256:f8a9\n"
    items = vs.parse_requirements("ci/requirements-fuzz.txt", text, "ci")
    assert [(i["package"], i["version"]) for i in items] == [("atheris", "3.1.0")]


def test_requirements_uv_compiled_with_markers():
    text = ("brotli==1.2.1 ; platform_python_implementation == 'CPython' \\\n"
            "    --hash=sha256:0311 \\\n    --hash=sha256:0aa6\n"
            "    # via aiohttp\nbackports-zstd==1.8.0 ; python_full_version < '3.14' \\\n    --hash=sha256:01\n")
    items = vs.parse_requirements("esphome/requirements.txt", text, "esphome")
    assert [(i["package"], i["version"]) for i in items] == [("brotli", "1.2.1"), ("backports-zstd", "1.8.0")]


@pytest.mark.parametrize("line,reason", [
    ("-r other.txt", "unsupported option -r"),
    ("-c constraints.txt", "unsupported option -c"),
    ("-e .", "unsupported option -e"),
    ("--pre", "unsupported option --pre"),
    ("requests>=2.19", "not a pinned requirement"),
])
def test_requirements_fatal(line, reason):
    msg = fatal(vs.parse_requirements, "ci/requirements-ci.txt", f"pytest==9.2.0\n{line}\n", "ci")
    assert msg == f"ci/requirements-ci.txt:2: {reason}" or msg.startswith(f"ci/requirements-ci.txt:2: {reason}")


def test_uses_forms():
    text = (f"    steps:\n      - uses: github/codeql-action/upload-sarif@{SHA} # v4.39.5\n"
            f"      - uses: \"actions/checkout@{SHA}\" # v7.0.1\n"
            "      - uses: ./.github/actions/local\n"
            f"      - uses: docker://alpine@sha256:{'b' * 64}\n"
            "      # - uses: some/thing@v1\n")
    items = vs.parse_uses(".github/workflows/x.yaml", text, ".github")
    assert [(i["package"], i["version"], i["file"]) for i in items] == [
        ("github/codeql-action", "4.39.5", ".github/workflows/x.yaml:2"),
        ("actions/checkout", "7.0.1", ".github/workflows/x.yaml:3")]


@pytest.mark.parametrize("ref,reason", [
    ("actions/checkout@v7", "not pinned to a 40-hex commit SHA"),
    (f"actions/checkout@{SHA}", "without a '# vX.Y.Z' comment"),
])
def test_uses_fatal(ref, reason):
    assert reason in fatal(vs.parse_uses, "w.yaml", f"steps:\n  - uses: {ref}\n", ".github")


def test_lock_file():
    path = "bootstrap/aws-backup/.terraform.lock.hcl"
    items = vs.parse_lock(path, (REPO / path).read_text(), "bootstrap")
    assert [(i["package"], i["version"], i["osv"]) for i in items] == [
        ("registry.opentofu.org/hashicorp/aws", "6.75.0", ("Go", "github.com/hashicorp/terraform-provider-aws"))]


def test_lock_file_fatal():
    text = 'provider "registry.opentofu.org/hashicorp/aws" {\n  version = "1.0.0"\n  version = "2.0.0"\n}\n'
    assert fatal(vs.parse_lock, "x.lock.hcl", text, "bootstrap").startswith("x.lock.hcl:1: provider")
    assert "not closed" in fatal(vs.parse_lock, "x.lock.hcl", text.rsplit("}", 1)[0], "bootstrap")


def test_required_providers_exact_pins():
    items = vs.parse_required_providers("bootstrap/providers.tf", (REPO / "bootstrap/providers.tf").read_text(),
                                        "bootstrap")
    assert [(i["package"], i["version"], i["osv"][1]) for i in items] == [
        ("hashicorp/kubernetes", "3.6.0", "github.com/hashicorp/terraform-provider-kubernetes"),
        ("hashicorp/helm", "3.3.0", "github.com/hashicorp/terraform-provider-helm")]
    inline = 'terraform {\n  required_providers {\n    aws = { source = "registry.opentofu.org/hashicorp/aws", version = "6.75.0" } # x\n  }\n}\n'
    assert [i["package"] for i in vs.parse_required_providers("m.tf", inline, "bootstrap")] == [
        "registry.opentofu.org/hashicorp/aws"]


@pytest.mark.parametrize("body,reason", [
    ('source = "hashicorp/aws"\n      version = ">= 6.0"', ">= 6.0 is not one exact version"),
    ('source = "hashicorp/aws"\n      version = "~> 6.0"', "~> 6.0 is not one exact version"),
    ('source = "hashicorp/aws"', "no version is not one exact version"),
    ('source = "aws"\n      version = "6.0.0"', "source is not"),
])
def test_required_providers_fatal(body, reason):
    text = f"terraform {{\n  required_providers {{\n    aws = {{\n      {body}\n    }}\n  }}\n}}\n"
    msg = fatal(vs.parse_required_providers, "bootstrap/providers.tf", text, "bootstrap")
    assert msg.startswith("bootstrap/providers.tf:3: provider aws: ") and reason in msg
    bad = "terraform {\n  required_providers {\n    aws\n  }\n}\n"
    assert "cannot read" in fatal(vs.parse_required_providers, "m.tf", bad, "bootstrap")


CI_PINS = """\
env:
  # comment
  K8S_VERSION: "1.37.1"
  KUBE_SCHEMA_SHA: 8df8
  TRIVY_VERSION: 0.70.0
  EXIFTOOL_VERSION: "13.63"
  PYTHONDONTWRITEBYTECODE: "1"

jobs:
  x:
    env:
  NOT_A_PIN_VERSION: 1
"""
TOOLS = {"K8S": {"none": "schema"}, "TRIVY": {"ecosystem": "Go", "package": "github.com/aquasecurity/trivy"},
         "EXIFTOOL": {"none": "perl"}}


def test_tool_pins_quoted_values():
    items, none = vs.parse_tool_pins(".github/workflows/ci.yaml", CI_PINS, TOOLS)
    assert [(i["component"], i["package"], i["version"], i["reachable"]) for i in items] == [
        ("tools", "github.com/aquasecurity/trivy", "0.70.0", False)]
    assert [(n["package"], n["version"]) for n in none] == [("K8S", "1.37.1"), ("EXIFTOOL", "13.63")]


def test_tool_pins_fatal():
    msg = fatal(vs.parse_tool_pins, "ci.yaml", CI_PINS, {"K8S": {"none": "x"}})
    assert msg == "ci.yaml:5: TRIVY_VERSION has no entry under tools in ci/vuln-scan.yaml"
    assert "cannot read" in fatal(vs.parse_tool_pins, "ci.yaml", "env:\n  K8S_VERSION: a b\n", TOOLS)


def fake_run(tool_paths=("golang.org/x/vuln/cmd/govulncheck",), streams=None, rc=0):
    """run(): git for real, `go mod edit -json` and govulncheck faked."""
    streams = streams or {}

    def run(cmd, cwd=None):
        if cmd[0] == "git":
            return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
        if cmd[3:5] == ["mod", "edit"]:
            out = json.dumps({"Tool": [{"Path": p} for p in tool_paths]})
            return subprocess.CompletedProcess(cmd, 0, out, "")
        key = "canary" if cmd.count("-C") == 2 else cmd[2]
        return subprocess.CompletedProcess(cmd, rc, streams.get(key, '{"config": {}}'), "boom\n" * 30)
    return run


def test_real_tree_inventory(monkeypatch):
    """Every dependency file of the repository parses, every tool pin is mapped."""
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(vs, "run", fake_run())
    cfg = vs.load_config(TODAY, str(REPO / "ci" / "vuln-scan.yaml"))
    items, modules, none = vs.inventory(vs.tracked_files(), cfg["tools"])
    components = {i["component"] for i in items} | {m.split("/")[0] for m in modules}
    vs.check_components(cfg["not_exposed"], components)
    assert {"dashboard", "portal", "techradar", "drumcharts"} <= set(modules)
    assert {"ci", "esphome", "bootstrap", ".github", "tools"} <= components
    assert not any(i["file"].startswith("tests/") for i in items)
    assert {n["package"] for n in none} == {"SHELLCHECK", "EXIFTOOL", "CHROME_HEADLESS_SHELL", "K8S"}


def test_go_module_without_tool_directive(monkeypatch):
    monkeypatch.setattr(vs, "run", fake_run(tool_paths=()))
    assert fatal(vs.check_tool_directive, "dashboard") == (
        "dashboard/go.mod:1: no `tool golang.org/x/vuln/cmd/govulncheck` directive")


# ---- scanners


def test_govulncheck_levels_and_aliases(monkeypatch):
    stream = (REC / "govulncheck-canary.json").read_text()
    monkeypatch.setattr(vs, "run", fake_run(streams={"canary": stream}))
    raw = vs.govulncheck(["go", "-C", "dashboard", "tool", "govulncheck", "-C", "/tmp/x"], "canary", "canary")
    got = {(r["id"], r["level"], r["reachable"], r["fixed"]) for r in raw}
    assert got == {("GO-2022-1059", "symbol", True, "v0.3.8"), ("GO-2026-5970", "module", False, "v0.39.0"),
                   ("GO-2026-6629", "module", False, "v0.41.0")}
    one = next(r for r in raw if r["id"] == "GO-2022-1059")
    assert one["aliases"] == ["CVE-2022-32149", "GHSA-69ch-w2m2-3vjp"] and one["package"] == "golang.org/x/text"


def test_govulncheck_failures(monkeypatch):
    monkeypatch.setattr(vs, "run", fake_run(rc=1))
    msg = fatal(vs.govulncheck, ["go", "-C", "portal"], "portal", "portal")
    assert msg.startswith("portal: govulncheck exited 1") and msg.count("boom") == 20
    monkeypatch.setattr(vs, "run", fake_run(streams={"portal": "{not json"}))
    assert "not a JSON stream" in fatal(vs.govulncheck, ["go", "-C", "portal"], "portal", "portal")


def test_alias_merge_ghsa_and_pysec():
    records = rec("osv-vulns.json")
    it = vs.item("ci", "PyPI", "requests", "2.19.1", "r.txt:1")
    raw = vs.osv_findings([it], {("PyPI", "requests", "2.19.1"): [records["GHSA-x84v-xcm2-53pg"],
                                                                  records["PYSEC-2018-28"]]})
    assert len(raw) == 2
    merged = vs.merge(raw)
    assert len(merged) == 1
    f = merged[0]
    assert f["advisory"] == "GHSA-x84v-xcm2-53pg" and f["fixed"] == "2.20.0"
    assert {"PYSEC-2018-28", "CVE-2018-18074"} <= set(f["aliases"])


def test_actions_range():
    tj = next(v for v in rec("osv-tj-actions.json")["vulns"] if v["id"] == "GHSA-mrrh-fwg8-r2c3")
    assert vs.affected(tj, "GitHub Actions", "tj-actions/changed-files", "45.0.7") == (True, "46.0.1")
    assert vs.affected(tj, "GitHub Actions", "tj-actions/changed-files", "46.0.1") == (False, None)
    assert vs.affected(tj, "GitHub Actions", "other/action", "45.0.7") == (False, None)


def test_provider_aws_bare_version():
    aws = rec("osv-vulns.json")["GHSA-r48h-jr2j-9g78"]
    module = "github.com/hashicorp/terraform-provider-aws"
    assert vs.affected(aws, "Go", module, "1.13.9") == (True, "1.14.0")
    assert vs.affected(aws, "Go", module, "6.75.0") == (False, None)
    assert [r["vulns"] for r in rec("osv-provider-aws.json")["results"]] == [[{"id": "GHSA-r48h-jr2j-9g78"}], []]


def test_ranges_last_affected_and_versions():
    r = {"affected": [{"package": {"ecosystem": "PyPI", "name": "Foo_Bar"}, "versions": ["0.9"],
                       "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "1.0"}, {"last_affected": "1.2"}]},
                                  {"type": "GIT", "events": [{"introduced": "0"}]},
                                  {"type": "SEMVER", "events": [{"introduced": "2.0"}]}]}]}
    assert vs.affected(r, "PyPI", "foo-bar", "1.2") == (True, None)
    assert vs.affected(r, "PyPI", "foo-bar", "1.3") == (False, None)
    assert vs.affected(r, "PyPI", "foo-bar", "0.9") == (True, None)
    assert vs.affected(r, "PyPI", "foo-bar", "2.5") == (True, None)
    assert vs.vkey("v1.10.0") == (1, 10) and vs.vkey("1.9") < vs.vkey("1.10")


# ---- classes


KEV = {"CVE-2025-30066": ["CWE-506"], "CVE-2099-0001": ["CWE-79"]}
NOT_EXPOSED = vs.load_config(TODAY, str(REPO / "ci" / "vuln-scan.yaml"))["not_exposed"]


def F(**kw) -> dict:
    f = {"component": "dashboard", "ecosystem": "Go", "package": "golang.org/x/text", "version": "v0.3.7",
         "advisory": "GO-2022-1059", "aliases": ["CVE-2022-32149", "GHSA-69ch-w2m2-3vjp"], "fixed": "v0.3.8",
         "level": "symbol", "reachable": True, "cwes": []}
    f.update(kw)
    return f


def cls(f, updates=(), waivers=(), kev=KEV):
    return vs.classify(f, kev, NOT_EXPOSED, list(updates), list(waivers), TODAY)["class"]


def test_class_page_kev_exposed():
    c = vs.classify(F(aliases=["CVE-2099-0001"]), KEV, NOT_EXPOSED, [], [], TODAY)
    assert (c["class"], c["kev"], c["malicious"], c["exposed"]) == ("page", True, False, True)


def test_class_malicious_anywhere():
    tj = F(component=".github", ecosystem="GitHub Actions", package="tj-actions/changed-files", version="45.0.7",
           advisory="GHSA-mrrh-fwg8-r2c3", aliases=["CVE-2025-30066"], fixed="46.0.1", level=None)
    assert cls(tj) == "page"
    assert cls(F(component="ci", advisory="MAL-2026-1", aliases=[], fixed=None)) == "page"
    assert cls(F(component="esphome", aliases=[], cwes=["CWE-506"], fixed=None)) == "page"


def test_class_kev_not_exposed_is_review():
    assert cls(F(component="ci", aliases=["CVE-2099-0001"])) == "review"
    tracked = [{"name": "golang.org/x/text", "version": "v0.3.8", "by": "#1"}]
    assert cls(F(component="ci", aliases=["CVE-2099-0001"]), tracked) == "review"


def test_class_tools():
    tool = dict(component="tools", package="github.com/aquasecurity/trivy", version="0.70.0", level="module",
                reachable=False)
    assert cls(F(**tool)) == "listed"
    assert cls(F(**tool, cwes=["CWE-506"])) == "page"
    assert cls(F(**tool, aliases=["CVE-2099-0001"])) == "review"


def test_class_go_module_level_listed():
    assert cls(F(level="module", reachable=False)) == "listed"
    assert cls(F(level="package", reachable=False, aliases=["CVE-2099-0001"])) == "page"


def applicable(f, updates=(), waivers=()):
    return vs.classify(f, KEV, NOT_EXPOSED, list(updates), list(waivers), TODAY)["applicable"]


def test_applicable():
    assert applicable(F())
    assert applicable(F(aliases=["CVE-2099-0001"], level="module", reachable=False))
    assert applicable(F(component="esphome", aliases=[], cwes=["CWE-506"], fixed=None))
    assert applicable(F(), [{"name": "golang.org/x/text", "version": "v0.3.8", "by": "#1"}])
    assert not applicable(F(component="esphome"))
    assert not applicable(F(component="ci", aliases=["CVE-2099-0001"]))
    assert not applicable(F(level="module", reachable=False))
    assert not applicable(F(fixed=None))
    waiver = {"id": "GO-2022-1059", "component": "dashboard", "reason": "r", "expires": TODAY}
    assert not applicable(F(), waivers=[waiver])


def test_class_fixable_and_listed():
    assert cls(F()) == "review"
    assert cls(F(fixed=None)) == "listed"
    assert cls(F(fixed="v0.3.7")) == "listed"


def test_waivers():
    w = {"id": "CVE-2022-32149", "component": "dashboard", "reason": "not called", "expires": TODAY}
    c = vs.classify(F(), KEV, NOT_EXPOSED, [], [w], TODAY)
    assert c["class"] == "waived" and c["waiver"]["expires"] == "2026-12-07"
    assert cls(F(), waivers=[{**w, "expires": TODAY - dt.timedelta(days=1)}]) == "review"
    assert cls(F(), waivers=[{**w, "component": "portal"}]) == "review"


def pr(number=1, title="chore(deps): update module golang.org/x/text to v0.3.8", days=1, author="renovate[bot]",
       labels=("dependencies",), body=""):
    return {"number": number, "title": title, "created_at": ago(days), "user": {"login": author},
            "labels": [{"name": lb} for lb in labels], "body": body}


def tracked(pulls, dashboard=None, finding=None):
    c = vs.classify(finding or F(), KEV, NOT_EXPOSED, vs.renovate_updates(pulls, dashboard, NOW), [], TODAY)
    return c["class"], c["tracked_by"]


def test_renovate_pr_tracks():
    assert tracked([pr()]) == ("info", "#1")
    link = pr(title="[fix(deps): update golang.org/x/text to v0.4.0](../pull/1)")
    assert tracked([link]) == ("info", "#1")


def test_renovate_pr_target_below_fix():
    assert tracked([pr(title="chore(deps): update module golang.org/x/text to v0.3.7.1")]) == ("review", None)


def test_renovate_pr_open_8_days_also_under_dashboard_open():
    dash = {"body": "## Open\n\n - [ ] <!-- rebase-branch=x -->[chore(deps): update module golang.org/x/text "
                    "to v0.3.8](../pull/1)\n"}
    assert tracked([pr(days=8)], dash) == ("review", None)


def test_renovate_pr_no_automerge_and_other_author():
    assert tracked([pr(labels=("no-automerge",))]) == ("review", None)
    assert tracked([pr(author="ned-si")]) == ("review", None)
    assert tracked([pr(), "junk", {**pr(), "created_at": "yesterday"}][1:]) == ("review", None)


def test_renovate_group_pr_table():
    group = rec("pr-group.json")
    group["created_at"] = ago(1)
    f = F(component=".github", ecosystem="GitHub Actions", package="renovatebot/pre-commit-hooks/sub",
          version="45.6.3", advisory="GHSA-xxxx-xxxx-xxxx", aliases=[], fixed="45.10.0", level=None)
    assert tracked([group], finding=f) == ("info", "#2248")
    single = rec("pr-single.json")
    single["created_at"] = ago(1)
    filelock = F(component="ci", ecosystem="PyPI", package="FileLock", version="4.2.6", advisory="GHSA-22wc-j8c9-7gxg",
                 aliases=[], fixed="4.3.0", level=None)
    assert tracked([single], finding=filelock) == ("info", "#2230")


def test_renovate_digest_untracked():
    assert vs.title_update("chore(deps): update ghcr.io/hotio/bazarr digest to 45e7ce0") is None
    assert vs.title_update("chore(deps): update keycloak/keycloak to b12c63c") is None
    body = "| [ghcr.io/hotio/bazarr](https://x) | digest | `f2ded23` → `45e7ce0` |\n"
    updates = vs.renovate_updates([pr(title="chore(deps): update theater stack", body=body)], None, NOW)
    assert updates == [{"name": "ghcr.io/hotio/bazarr", "version": "45e7ce0", "by": "#1"}]
    assert vs.target("45e7ce0") is None
    f = F(ecosystem="Docker", package="ghcr.io/hotio/bazarr", version="1.0.0", fixed="1.0.1", level=None)
    assert vs.classify(f, KEV, NOT_EXPOSED, updates, [], TODAY)["class"] == "review"


def dashboard(section: str, line: str) -> dict:
    d = rec("dependency-dashboard.json")
    d["body"] = d["body"].replace("## Detected Dependencies", f"## {section}\n\n - [ ] {line}\n\n## Detected Dependencies")
    return d


@pytest.mark.parametrize("section", ["Awaiting Schedule", "Rate-Limited", "Pending Status Checks"])
def test_dashboard_tracking_sections(section):
    d = dashboard(section, "<!-- unschedule-branch=x -->chore(deps): update module golang.org/x/text to v0.3.8")
    assert tracked([], d) == ("info", "dashboard")


def test_dashboard_recorded_awaiting_schedule():
    d = rec("dependency-dashboard.json")
    d["body"] = d["body"].replace("chore(deps): refresh pip-compile outputs",
                                  "chore(deps): update dependency requests to v2.20.0")
    f = F(component="ci", ecosystem="PyPI", package="requests", version="2.19.1", advisory="GHSA-x84v-xcm2-53pg",
          aliases=["CVE-2018-18074"], fixed="2.20.0", level=None)
    assert tracked([], d, f) == ("info", "dashboard")


@pytest.mark.parametrize("section", ["Other Branches", "PR Closed (Blocked)", "Open", "Pending Approval"])
def test_dashboard_untracked_sections(section):
    d = dashboard(section, "<!-- x -->[chore(deps): update module golang.org/x/text to v0.3.8](../pull/9)")
    assert tracked([], d) == ("review", None)


def test_dashboard_recorded_other_branches_untracked():
    """The recorded Dashboard lists `filelock to v4.3.0 [security]` under Other Branches."""
    f = F(component="esphome", ecosystem="PyPI", package="filelock", version="4.2.6", advisory="GHSA-22wc-j8c9-7gxg",
          aliases=[], fixed="4.3.0", level=None)
    assert "update filelock to v4.3.0 [security]" in rec("dependency-dashboard.json")["body"]
    assert tracked([], rec("dependency-dashboard.json"), f) == ("review", None)


def test_renovate_names():
    assert vs.renovate_names(F(package="stdlib")) >= {"go", "golang", "stdlib"}
    prov = F(ecosystem="OpenTofu", package="registry.opentofu.org/hashicorp/aws")
    assert vs.renovate_names(prov) >= {"aws", "hashicorp/aws"}
    assert vs.renovate_names(F(component="tools")) == set()


# ---- config


CONFIG = """\
not_exposed:
  - component: ci
    reason: CI only
tools:
  TRIVY: {ecosystem: Go, package: github.com/aquasecurity/trivy}
  K8S: {none: schema}
waivers:
  - id: GHSA-r48h-jr2j-9g78
    component: bootstrap
    reason: not used
    expires: 2027-01-01
"""


def test_config_valid(tmp_path):
    p = write(tmp_path, "c.yaml", CONFIG)
    cfg = vs.load_config(TODAY, str(p))
    assert cfg["not_exposed"] == {"ci": "CI only"}
    assert cfg["waivers"][0]["expires"] == dt.date(2027, 1, 1)


@pytest.mark.parametrize("old,new,reason", [
    ("waivers:", "extra: 1\nwaivers:", "unknown key extra"),
    ("  - component: ci\n    reason: CI only\n", "  - component: ci\n", "exactly a component"),
    ("{none: schema}", "{none: schema, x: 1}", "tools K8S needs"),
    ("{ecosystem: Go,", "{ecosystem: npm,", "tools TRIVY needs"),
    ("  K8S:", "  K8S_VERSION:", "without _VERSION"),
    ("id: GHSA-r48h-jr2j-9g78", "id: RHSA-1", "not an advisory ID"),
    ("reason: not used", "reason: " + "x" * 201, "1-200 characters"),
    ("expires: 2027-01-01", "expires: 2027-12-01", "more than 183 days ahead"),
    ("expires: 2027-01-01", "expires: soon", "not an ISO date"),
    ("    component: bootstrap\n", "", "exactly id, component"),
    ("    component: bootstrap\n", "    component: ''\n", "component missing"),
    ("not_exposed:\n  - component: ci\n    reason: CI only\n", "not_exposed: {}\n", "not a list"),
    ("tools:\n", "tools: []\nx:\n", "unknown key x"),
])
def test_config_fatal(tmp_path, old, new, reason):
    p = write(tmp_path, "c.yaml", CONFIG.replace(old, new))
    msg = fatal(vs.load_config, TODAY, str(p))
    assert msg.startswith(f"{p}:") and reason in msg


def test_config_not_yaml_or_missing(tmp_path):
    assert "not valid YAML" in fatal(vs.load_config, TODAY, str(write(tmp_path, "a.yaml", "a: [\n")))
    assert "not a mapping" in fatal(vs.load_config, TODAY, str(write(tmp_path, "b.yaml", "- 1\n")))
    assert "missing key waivers" in fatal(vs.load_config, TODAY, str(write(tmp_path, "c.yaml", "not_exposed: []\ntools: {}\n")))
    assert fatal(vs.load_config, TODAY, str(tmp_path / "none.yaml")).endswith("No such file or directory")


def test_check_components(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    write(tmp_path, "ci/vuln-scan.yaml", CONFIG)
    assert fatal(vs.check_components, {"ci": "x"}, {"dashboard"}) == (
        "ci/vuln-scan.yaml:2: not_exposed component ci is not a component of the inventory")


# ---- criteria 2 and 13: the files that must agree


def test_every_ci_pin_has_a_tools_entry():
    cfg = vs.load_config(TODAY, str(REPO / "ci" / "vuln-scan.yaml"))
    text = (REPO / ".github" / "workflows" / "ci.yaml").read_text()
    env = text.split("\nenv:\n", 1)[1].split("\njobs:", 1)[0]
    names = {line.split("_VERSION:")[0].strip() for line in env.splitlines() if vs.PIN.match(line)}
    assert len(names) >= 22
    assert names <= set(cfg["tools"])
    items, none = vs.parse_tool_pins(vs.CI_WORKFLOW, text, cfg["tools"])
    assert len(items) + len(none) == len(names)


def test_class_steps_match_the_workflow():
    wf = yaml.safe_load((REPO / ".github" / "workflows" / "vuln-scan.yaml").read_text())
    steps = {s.get("name"): s for s in wf["jobs"]["scan"]["steps"]}
    for c, name in vs.CLASS_STEPS.items():
        assert name in steps
        assert f"steps.classify.outputs.{c} != '0'" in steps[name]["if"]
    for c in ("page", "review"):
        assert "github.event_name != 'pull_request'" in steps[vs.CLASS_STEPS[c]]["if"]
    assert "pull_request" not in steps[vs.CLASS_STEPS["info"]]["if"]
    assert "Scan" in steps and steps["Classify"]["id"] == "classify"


def test_class_steps_match_the_alert_rules():
    doc = yaml.safe_load((REPO / "platform/kube-prometheus-stack/routes/vuln-scan-alerts.yaml").read_text())
    exprs = {r["alert"]: r["expr"] for g in doc["spec"]["groups"] for r in g["rules"] if "alert" in r}
    for c, alert in (("page", "VulnScanKnownExploited"), ("review", "VulnScanFindings"),
                     ("info", "VulnScanTrackedByRenovate")):
        assert re.findall(r'\bstep="([^"]*)"', exprs[alert]) == [vs.CLASS_STEPS[c]]
    excluded = re.findall(r'\bstep!~"([^"]*)"', exprs["VulnScanFailed"])
    assert len(excluded) == 1
    assert set(excluded[0].split("|")) == {vs.CLASS_STEPS["page"], vs.CLASS_STEPS["review"]}


def test_overview_ci_on_main_excludes_vuln_scan():
    dash = json.loads((REPO / "platform/kube-prometheus-stack/dashboards/homelab-overview.json").read_text())

    def panels(ps):
        for p in ps:
            yield p
            yield from panels(p.get("panels") or [])
    panel = next(p for p in panels(dash["panels"]) if p.get("title") == "CI on main")
    assert all('workflow!="vuln-scan"' in t["expr"] for t in panel["targets"])


# ---- the network helper


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_json_retries(monkeypatch):
    calls, sleeps = [], []
    answers = [urllib.error.HTTPError("u", 503, "busy", {}, None), TimeoutError("timed out"), Resp(b'{"ok": 1}')]

    def urlopen(req, timeout):
        calls.append((req.get_method(), req.full_url, timeout))
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a
    monkeypatch.setattr(vs.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(vs.time, "sleep", sleeps.append)
    assert vs.http_json("https://api.osv.dev/v1/querybatch?x=1", {"q": 1}) == {"ok": 1}
    assert sleeps == [2, 4] and calls[0] == ("POST", "https://api.osv.dev/v1/querybatch?x=1", 30)


def test_http_json_fatal(monkeypatch, capsys):
    monkeypatch.setattr(vs.time, "sleep", lambda s: None)

    def gone(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    monkeypatch.setattr(vs.urllib.request, "urlopen", gone)
    assert fatal(vs.http_json, "https://api.github.com/x?token=secret") == "https://api.github.com/x: HTTP 404"

    def down(req, timeout):
        raise urllib.error.URLError("no route")
    monkeypatch.setattr(vs.urllib.request, "urlopen", down)
    assert fatal(vs.http_json, "https://x/y?q=1") == "https://x/y: no route after 3 retries"
    assert "q=1" not in capsys.readouterr().err
    monkeypatch.setattr(vs.urllib.request, "urlopen", lambda req, timeout: Resp(b"<html>"))
    assert fatal(vs.http_json, "https://x/y") == "https://x/y: response is not JSON"


# ---- end to end: scan and classify on a temporary repository


def kev_feed(drop: str = "") -> dict:
    k = rec("kev.json")
    vulns = [v for v in k["vulnerabilities"] if v["cveID"] != drop]
    vulns += [{"cveID": f"CVE-2000-{i:05d}", "cwes": []} for i in range(vs.KEV_MIN)]
    return {"vulnerabilities": vulns}


STDLIB = ('{"osv": {"id": "GO-2099-0001", "aliases": ["CVE-2099-0002"]}}\n'
          '{"finding": {"osv": "GO-2099-0001", "fixed_version": "v1.27.5", "trace": [{"module": "stdlib", '
          '"version": "v1.27.4", "package": "net/http", "function": "Serve"}, {"function": "main"}]}}\n')


def fake_http(kev=None, pulls=None, issues=None, calls=None):
    batch = {(r["ecosystem"], r["name"], r["version"]): r["vulns"] for r in rec("osv-querybatch.json")["results"]}
    records = rec("osv-vulns.json")
    queries = {"tj-actions/changed-files": rec("osv-tj-actions.json"),
               "github/codeql-action": rec("osv-codeql-action.json")}

    def http(url, body=None, headers=None):
        if calls is not None:
            calls.append(url)
        if url.endswith("/querybatch"):
            out = []
            for q in body["queries"]:
                ids = batch.get((q["package"]["ecosystem"], q["package"]["name"], q["version"]), [])
                page = q.get("page_token")
                if not page and len(ids) > 2:
                    out.append({"vulns": [{"id": i} for i in ids[:2]], "next_page_token": "p2"})
                else:
                    out.append({"vulns": [{"id": i} for i in (ids[2:] if page else ids)]})
            return {"results": out}
        if url.endswith("/query"):
            return queries.get(body["package"]["name"], {})
        if "/vulns/" in url:
            return records[url.rsplit("/", 1)[1]]
        if url == vs.KEV_URL:
            return kev or kev_feed()
        if "/pulls?" in url:
            return pulls if pulls is not None else []
        if "/issues?" in url:
            return issues if issues is not None else [rec("dependency-dashboard.json")]
        raise AssertionError(url)
    return http


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    write(root, "ci/vuln-scan.yaml", """\
        not_exposed:
          - {component: ci, reason: CI only}
          - {component: .github, reason: CI}
          - {component: tools, reason: CI}
          - {component: bootstrap, reason: the Mac}
        tools:
          TRIVY: {ecosystem: Go, package: github.com/aquasecurity/trivy}
          K8S: {none: schema version}
        waivers:
          - {id: GHSA-vqf5-2xx6-9wfm, component: .github, reason: expired, expires: 2026-01-01}
        """)
    write(root, "ci/requirements-ci.txt", "filelock==4.2.6 \\\n    --hash=sha256:00\npytest==9.2.0\n")
    write(root, ".github/workflows/ci.yaml", f"""\
        env:
          K8S_VERSION: "1.37.1"
          TRIVY_VERSION: 0.70.0
        jobs:
          a:
            steps:
              - uses: actions/checkout@{SHA} # v7.0.1
              - uses: github/codeql-action/init@{SHA} # v4.39.5
        """)
    write(root, "bootstrap/providers.tf", """\
        terraform {
          required_providers {
            aws = {
              source  = "hashicorp/aws"
              version = "1.13.9"
            }
          }
        }
        """)
    write(root, "bootstrap/mod/main.tf", "")
    write(root, "bootstrap/mod/.terraform.lock.hcl",
          'provider "registry.opentofu.org/hashicorp/aws" {\n  version     = "6.75.0"\n}\n')
    write(root, "dashboard/go.mod", "module x\n")
    write(root, "tests/fixtures/other/requirements.txt", "not a requirement\n")
    shutil.copytree(REPO / vs.CANARY, root / vs.CANARY)
    git_init(root)
    monkeypatch.chdir(root)
    monkeypatch.setattr(vs, "utcnow", lambda: NOW)
    stream = (REC / "govulncheck-canary.json").read_text()
    monkeypatch.setattr(vs, "run", fake_run(streams={"canary": stream, "dashboard": STDLIB}))
    for k in ("GITHUB_ACTIONS", "GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GH_REPO", "ned-si/homelab")
    return root


def renovate_pulls():
    single = {**rec("pr-single.json"), "created_at": ago(1)}
    go = pr(number=7, title="chore(deps): update dependency go to v1.27.5")
    return [single, go]


def test_scan_and_classify(repo, tmp_path, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(vs, "http_json", fake_http(pulls=renovate_pulls(), calls=calls))
    out = tmp_path / "out"
    assert vs.main(["scan", "--out", str(out)]) == 0
    doc = json.loads((out / "findings.json").read_text())
    assert doc["schema"] == 1 and "commit" in doc
    assert doc["components"] == [".github", "bootstrap", "ci", "dashboard", "tools"]
    assert doc["not_scanned"] == [{"component": "tools", "package": "K8S", "version": "1.37.1",
                                   "reason": "schema version"}]
    assert {(f["advisory"], f["package"]) for f in doc["canary"]} >= {
        ("GHSA-x84v-xcm2-53pg", "requests"), ("GO-2022-1059", "golang.org/x/text"),
        ("GHSA-mrrh-fwg8-r2c3", "tj-actions/changed-files")}
    assert not any(f["component"] == "canary" for f in doc["findings"])
    assert sum(u.endswith("/querybatch") for u in calls) == 2

    summary, output = tmp_path / "summary.md", tmp_path / "output"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    capsys.readouterr()
    assert vs.main(["classify", "--dir", str(out)]) == 0
    notice = next(x for x in capsys.readouterr().err.splitlines() if x.startswith(f"::notice title={vs.COUNTS_TITLE}::"))
    got = json.loads((out / "classified.json").read_text())
    by = {}
    for f in got["findings"]:
        by.setdefault(f["class"], set()).add((f["component"], f["package"]))
    assert by["review"] == {("bootstrap", "hashicorp/aws")}
    assert by["info"] == {("ci", "filelock"), ("dashboard", "stdlib")}
    assert ("tools", "github.com/aquasecurity/trivy") in by["listed"]
    assert (".github", "github/codeql-action") in by["listed"]
    assert "page" not in by and "waived" not in by
    tj = next(f for f in got["canary"] if f["advisory"] == "GHSA-mrrh-fwg8-r2c3")
    assert tj["kev"] and tj["malicious"]
    counts = dict(line.split("=") for line in output.read_text().split())
    assert {c: counts[c] for c in vs.CLASSES} == {
        c: str(sum(f["class"] == c for f in got["findings"])) for c in vs.CLASSES}
    assert (counts["page"], counts["review"], counts["waived"]) == ("0", "1", "0")
    applicable = {(f["component"], f["package"]) for f in got["findings"] if f["applicable"]}
    assert applicable == {("dashboard", "stdlib")}
    assert (counts["applicable"], counts["all"]) == ("1", str(len(got["findings"])))
    assert notice.split("::")[2] == " ".join(f"{k}={v}" for k, v in counts.items())
    text = (out / "summary.md").read_text()
    assert f"**Applicable: 1.** All findings, incl. not applicable: {counts['all']} (page 0, review 1," in text
    assert summary.read_text() == text
    assert "## Expired waivers" in text and "`GHSA-vqf5-2xx6-9wfm` in `.github`" in text
    assert "[GHSA-r48h-jr2j-9g78](https://osv.dev/vulnerability/GHSA-r48h-jr2j-9g78)" in text
    assert "tracked by #2230" in text and "tracked by #7" in text
    assert "`K8S` 1.37.1 (tools): schema version" in text


def test_scan_canary_missing_fails(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vs, "http_json", fake_http())
    p = repo / vs.CANARY / "expected.yaml"
    p.write_text(p.read_text() + "  - advisory: GHSA-0000-0000-0000\n    package: requests\n")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert vs.main(["scan", "--out", str(tmp_path / "o")]) == 2
    err = capsys.readouterr().err
    assert err.startswith("::error::vuln-scan: tests/fixtures/vuln-scan/canary/expected.yaml:13: the canary did "
                          "not report GHSA-0000-0000-0000 for requests")


def test_scan_inventory_error_before_network(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(vs, "http_json", None)
    write(repo, "ci/requirements-ci.txt", "-r other.txt\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    assert vs.main(["scan", "--out", str(tmp_path / "o")]) == 2
    assert capsys.readouterr().err == "vuln-scan: ci/requirements-ci.txt:1: unsupported option -r\n"


def test_classify_failures(repo, tmp_path, monkeypatch, capsys):
    out = tmp_path / "out"
    monkeypatch.setattr(vs, "http_json", fake_http())
    assert vs.main(["scan", "--out", str(out)]) == 0
    monkeypatch.setattr(vs, "http_json", fake_http(issues=[]))
    assert vs.main(["classify", "--dir", str(out)]) == 0
    assert "no Dependency Dashboard issue" in (out / "summary.md").read_text()
    monkeypatch.setattr(vs, "http_json", fake_http(kev=kev_feed(drop="CVE-2025-30066")))
    assert vs.main(["classify", "--dir", str(out)]) == 2
    assert "canary GHSA-mrrh-fwg8-r2c3 is not classed kev" in capsys.readouterr().err
    monkeypatch.setattr(vs, "http_json", fake_http(kev={"vulnerabilities": rec("kev.json")["vulnerabilities"]}))
    assert vs.main(["classify", "--dir", str(out)]) == 2
    assert "3 entries, expected at least 1000" in capsys.readouterr().err
    monkeypatch.delenv("GH_REPO")
    assert vs.main(["classify", "--dir", str(out)]) == 2
    assert vs.main(["classify", "--dir", str(tmp_path / "missing")]) == 2
    assert "run scan first" in capsys.readouterr().err
