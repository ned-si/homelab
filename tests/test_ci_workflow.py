"""The `ci` job aggregates every other job of ci.yaml; `scope` decides which run.

`ci` is the only required check: a job missing from its `needs` or from its
result loop could fail without failing `ci`, and a job skipped without `scope`
ruling it out must fail it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import ci_scope
import pytest
from conftest import REPO

CI = REPO / ".github" / "workflows" / "ci.yaml"
# The jobs `scope` can rule out (every scope but render's `manifests` steps).
SCOPED = tuple(s for s in ci_scope.SCOPES if s != "manifests")
CHECK_SCRIPTS = ("site", "dashboard", "techradar", "drumcharts", "portal", "jamulus", "esphome")
# Jobs that may be skipped by their own `if:`; `ci` accepts them skipped only
# in the cases its loop names. render's `if:` only keeps it running.
CONDITIONAL = {*SCOPED, "render", "pr-metadata", "talos-upgrade", "preprod-kind"}
ALWAYS = ("lint", "security", "pr-metadata")
GATED = ("Restore kubeconform schemas", "kubeconform (strict, pinned core schemas, vendored CRD schemas)",
         "Kyverno policies (policies/kyverno over deploy/ and the Helm renders)")
MANIFESTS = "needs.scope.outputs.manifests != 'false'"
SPLIT = ("render", "tests")
INSTALL = re.compile(r"scripts/ci/install-tool\.sh ([a-z -]+)")
VERSION_REF = re.compile(r"\$\{\{ env\.([A-Z_]+)_VERSION \}\}")


def yaml_json(path):
    out = subprocess.run(["yq", "-o=json", ".", str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def jobs():
    return yaml_json(CI)["jobs"]


def loop_jobs(js):
    run = "\n".join(s.get("run", "") for s in js["ci"]["steps"])
    m = re.search(r"for j in ([^;]+); do", run)
    assert m, "ci job has no `for j in ...; do` loop"
    return m.group(1).replace("\\\n", " ").split()


def test_ci_needs_every_job():
    js = jobs()
    assert set(js["ci"]["needs"]) == set(js) - {"ci"}


def test_ci_loop_matches_needs():
    js = jobs()
    loop = loop_jobs(js)
    assert len(loop) == len(set(loop))
    assert set(loop) == set(js["ci"]["needs"])


def test_only_known_jobs_are_conditional():
    js = jobs()
    assert {name for name, job in js.items() if "if" in job} - {"ci"} == CONDITIONAL


def test_split_jobs_install_the_same_tools():
    js = jobs()

    def install(name):
        steps = [s for s in js[name]["steps"] if s.get("name") == "Install pinned tools"]
        assert len(steps) == 1, name
        return steps[0]["run"]

    assert {install(name) for name in SPLIT} == {install("render")}


def tool_cache(job):
    """(installed tools, restore key, saves) of a job that runs install-tool.sh."""
    steps = job.get("steps", [])
    installs = [m.group(1).split() for s in steps for m in [INSTALL.search(s.get("run", ""))] if m]
    keys = [s["with"]["key"] for s in steps if s.get("name") == "Restore tool archives"]
    saves = [s for s in steps if s.get("name") == "Save tool archives"]
    return installs, keys, saves


def test_tool_cache_key_names_every_installed_tool():
    installers = {name: job for name, job in jobs().items()
                  if any("install-tool.sh" in s.get("run", "") for s in job.get("steps", []))}
    assert installers
    for name, job in installers.items():
        installs, keys, _ = tool_cache(job)
        assert len(installs) == 1 and len(keys) == 1, name
        assert "\\" not in keys[0] and "\n" not in keys[0] and "}} " not in keys[0] and "- " not in keys[0], name
        assert VERSION_REF.findall(keys[0]) == [t.upper().replace("-", "_") for t in installs[0]], name


def test_image_provenance_workflow_is_read_only_and_triggered():
    wf = yaml_json(REPO / ".github" / "workflows" / "image-provenance.yaml")
    on = wf["on"]
    assert set(on) == {"schedule", "workflow_dispatch", "pull_request"}
    assert set(on["pull_request"]["paths"]) == {
        "scripts/ci/image_provenance.py", "ci/image-signers.yaml", ".github/workflows/image-provenance.yaml"}
    assert wf["permissions"] == {}
    (job,) = wf["jobs"].values()
    assert job["permissions"] == {"contents": "read"}
    run = "\n".join(s.get("run", "") for s in job["steps"])
    assert "GITHUB_STEP_SUMMARY" in run and "--json" in run
    uploads = [s for s in job["steps"] if "actions/upload-artifact@" in s.get("uses", "")]
    assert uploads and uploads[0]["with"]["name"] == "image-provenance"


def test_ci_nightly_workflow_dispatches_ci_only():
    wf = yaml_json(REPO / ".github" / "workflows" / "ci-nightly.yaml")
    on = wf["on"]
    assert set(on) == {"schedule", "workflow_dispatch", "workflow_run"}
    assert on["workflow_run"] == {"workflows": ["renovate-next"], "types": ["completed"], "branches": ["main"]}
    assert wf["permissions"] == {}
    (job,) = wf["jobs"].values()
    assert job["permissions"] == {"contents": "read", "actions": "write"}
    assert "github.event.workflow_run.event != 'workflow_run'" in job["if"]
    assert any(s.get("run", "").strip() == "scripts/ci/ci-nightly.sh" for s in job["steps"])


def test_each_cache_key_has_one_saving_job():
    """Every restored key is saved by one job, from its own restore step.

    One saver per key prefix, so two jobs cannot fill one cache family.
    """
    restored, savers = set(), {}
    for name, job in jobs().items():
        steps = job.get("steps", [])
        restored |= {s["with"]["key"] for s in steps if "actions/cache/restore@" in s.get("uses", "")}
        restores = {s["id"]: s["with"] for s in steps if "actions/cache/restore@" in s.get("uses", "") and "id" in s}
        for s in steps:
            if "actions/cache/save@" not in s.get("uses", ""):
                continue
            m = re.fullmatch(r"\$\{\{ steps\.([\w-]+)\.outputs\.cache-primary-key \}\}", s["with"]["key"])
            assert m and m.group(1) in restores, f"{name}: {s.get('name')}"
            saved = restores[m.group(1)]
            assert s["with"]["path"] == saved["path"], f"{name}: {s.get('name')}"
            prefix = saved["key"].split("${{", 1)[0]
            assert prefix not in savers, f"{name} and {savers[prefix][0]} both save {prefix}"
            savers[prefix] = (name, saved["key"])
    assert restored == {key for _, key in savers.values()}
    assert savers["tools-render-"][0] == "render"


def needs(job):
    n = job.get("needs", [])
    return [n] if isinstance(n, str) else n


def test_scope_outputs_are_the_classifier_scopes():
    outputs = jobs()["scope"]["outputs"]
    assert list(outputs) == list(ci_scope.SCOPES)
    assert outputs == {s: f"${{{{ steps.scope.outputs.{s} }}}}" for s in ci_scope.SCOPES}


def test_scoped_jobs_run_unless_scope_rules_them_out():
    js = jobs()
    for j in SCOPED:
        assert "scope" in needs(js[j]), j
        assert js[j]["if"] == f"${{{{ !cancelled() && needs.scope.outputs.{j} != 'false' }}}}", j
    for j in ALWAYS:
        assert "scope" not in needs(js[j]), j
    # The kind stage shares the preprod scope while the Talos stage is on trial.
    assert js["preprod-kind"]["if"] == js["preprod"]["if"]


def test_preprod_runs_on_arm64_without_credentials():
    job = jobs()["preprod"]
    assert job["runs-on"] == "ubuntu-26.04-arm"
    assert job["continue-on-error"] is True
    assert job["permissions"] == {"contents": "read"}
    assert job["env"] == {"PREPROD_KUBERNETES": "${{ inputs.preprod_kubernetes }}"}
    _, keys, _ = tool_cache(job)
    assert keys and keys[0].startswith("tools-arm64-preprod-")
    text = json.dumps(job)
    assert "secrets." not in text
    runs = [st.get("run", "") for st in job["steps"]]
    assert not [r for r in runs if "inputs." in r or "preprod_kubernetes" in r]


def test_render_always_runs_and_gates_kubeconform_and_kyverno():
    render = jobs()["render"]
    assert needs(render) == ["scope"] and render["if"] == "${{ !cancelled() }}"
    steps = {s.get("name"): s for s in render["steps"]}
    for name in GATED:
        assert MANIFESTS in steps[name]["if"], name
    for name in ("Render every Application in scope", "Repository policy"):
        assert "needs.scope" not in steps[name]["if"], name


def test_check_scripts_check_everything():
    """The job-level decision is the only one: no script filters on its own diff."""
    js = jobs()
    for j in CHECK_SCRIPTS:
        runs = [s["run"] for s in js[j]["steps"] if f"scripts/ci/{j}-check.sh" in s.get("run", "")]
        assert runs == [f"scripts/ci/{j}-check.sh --all"], j
        checkout = [s for s in js[j]["steps"] if s.get("uses", "").startswith("actions/checkout@")]
        assert "fetch-depth" not in checkout[0].get("with", {}), j


def step_run(job, name):
    (step,) = [s for s in jobs()[job]["steps"] if s.get("name") == name]
    return step["run"]


def tmp_git(work, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, env=env)


@pytest.mark.parametrize("base_has_script", [True, False])
def test_scope_step_runs_the_base_rules(tmp_path, base_has_script):
    work = tmp_path / "repo"
    (work / "README.md").parent.mkdir(parents=True)
    (work / "README.md").write_text("r\n")
    if base_has_script:
        (work / "scripts" / "ci").mkdir(parents=True)
        shutil.copy(REPO / "scripts" / "ci" / "ci_scope.py", work / "scripts" / "ci" / "ci_scope.py")
    tmp_git(work, "init", "-q")
    tmp_git(work, "add", "-A")
    tmp_git(work, "commit", "-q", "-m", "base")
    (work / "docs").mkdir()
    (work / "docs" / "x.md").write_text("x\n")
    tmp_git(work, "add", "-A")
    tmp_git(work, "commit", "-q", "-m", "head")
    out, summary, temp = tmp_path / "output", tmp_path / "summary", tmp_path / "temp"
    out.touch()
    temp.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"EVENT": "pull_request", "RUNNER_TEMP": str(temp), "GITHUB_OUTPUT": str(out),
            "GITHUB_STEP_SUMMARY": str(summary)}
    r = subprocess.run(["bash", "-c", step_run("scope", "Decide which jobs the change needs")], cwd=work,
                       env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    got = dict(line.split("=", 1) for line in out.read_text().splitlines())
    if base_has_script:
        assert got["tests"] == "false" and got["techradar"] == "true" and got["all"] == "false"
    else:
        assert got == {}
        assert "::warning::the base has no scripts/ci/ci_scope.py" in r.stdout


def aggregate(needs_json, event="pull_request", rehearse=""):
    env = {"PATH": os.environ["PATH"], "NEEDS": json.dumps(needs_json), "EVENT": event, "REHEARSE": rehearse}
    return subprocess.run(["bash", "-c", step_run("ci", "Every job passed or was ruled out")], env=env,
                          capture_output=True, text=True)


def all_success():
    scope_out = {s: "true" for s in ci_scope.SCOPES} | {"all": "true"}
    return {j: {"result": "success", "outputs": scope_out if j == "scope" else {}} for j in needs(jobs()["ci"])}


def docs_only():
    n = all_success()
    n["scope"]["outputs"] = {s: "false" for s in ci_scope.SCOPES} | {"all": "false", "techradar": "true"}
    for j in SCOPED:
        if j != "techradar":
            n[j]["result"] = "skipped"
    n["talos-upgrade"]["result"] = "skipped"
    n["preprod-kind"]["result"] = "skipped"
    return n


def scope_failed(skip=None):
    n = all_success()
    n["scope"] = {"result": "failure", "outputs": {}}
    if skip:
        n[skip]["result"] = "skipped"
    return n


def tweak(n, **changes):
    for j, result in changes.items():
        n[j.replace("_", "-")]["result"] = result
    return n


def without(n, j):
    del n[j]
    return n


def no_output(n, j):
    del n["scope"]["outputs"][j]
    return n


AGGREGATE_CASES = [
    ("all success", all_success(), "", 0),
    ("docs only", docs_only(), "", 0),
    ("skipped while scope said true", tweak(all_success(), dashboard="skipped"), "", 1),
    ("skipped with no output", tweak(no_output(docs_only(), "dashboard"), dashboard="skipped"), "", 1),
    ("scope failed, every job ran", scope_failed(), "", 0),
    ("scope failed, a job skipped", scope_failed(skip="tests"), "", 1),
    ("pr-metadata skipped on a pull request", tweak(all_success(), pr_metadata="skipped"), "", 1),
    ("talos-upgrade skipped with a rehearsal planned", tweak(all_success(), talos_upgrade="skipped"), "true", 1),
    ("a job missing from NEEDS", without(all_success(), "portal"), "", 1),
    ("preprod failed on trial", tweak(all_success(), preprod="failure"), "", 0),
    ("preprod cancelled on trial", tweak(all_success(), preprod="cancelled"), "", 0),
    ("preprod skipped while scope said true", tweak(all_success(), preprod="skipped"), "", 1),
    ("preprod-kind skipped while scope said true", tweak(all_success(), preprod_kind="skipped"), "", 1),
    ("preprod-kind failed", tweak(all_success(), preprod_kind="failure"), "", 1),
    ("preprod-kind and preprod failed", tweak(all_success(), preprod_kind="failure", preprod="failure"), "", 1),
]


@pytest.mark.parametrize("case,needs_json,rehearse,rc", AGGREGATE_CASES, ids=[c[0] for c in AGGREGATE_CASES])
def test_ci_accepts_a_skip_only_when_scope_ruled_it_out(case, needs_json, rehearse, rc):
    r = aggregate(needs_json, rehearse=rehearse)
    assert r.returncode == rc, f"{case}: {r.stdout}{r.stderr}"
    assert ("::error::" in r.stdout) == bool(rc), case
    if case == "scope failed, every job ran":
        assert "::warning::scope: failure, every job had to run" in r.stdout
    if case == "docs only":
        assert "skipped tests (the change cannot affect it)" in r.stdout
        assert "skipped preprod-kind (the change cannot affect it)" in r.stdout
    if case.endswith("on trial"):
        result = needs_json["preprod"]["result"]
        assert f"::warning::preprod: {result} (the Talos stage is on trial" in r.stdout, case
