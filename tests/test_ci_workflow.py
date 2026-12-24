"""The `ci` job aggregates every other job of ci.yaml.

`ci` is the only required check: a job missing from its `needs` or from its
result loop could fail without failing `ci`.
"""
from __future__ import annotations

import json
import re
import subprocess

from conftest import REPO

CI = REPO / ".github" / "workflows" / "ci.yaml"
# Jobs that may be skipped by their own `if:`; `ci` accepts them skipped only
# in the cases its loop names.
CONDITIONAL = {"pr-metadata", "talos-upgrade"}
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
