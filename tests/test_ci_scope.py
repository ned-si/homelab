"""scripts/ci/ci_scope.py: sample changes, fail closed, the CLI, and guards that
keep the rules in step with what the checks read."""
import os
import re
import subprocess
import sys
from collections import deque

import pytest

import ci_scope
from conftest import REPO, SCRIPTS

SCRIPT = SCRIPTS / "ci_scope.py"
RULE = "apiVersion: monitoring.coreos.com/v1\nkind: PrometheusRule\nmetadata:\n  name: x\n"


def scopes(paths, texts=None):
    texts = texts or {}
    d = ci_scope.classify(paths, lambda p: texts.get(p, []))
    assert not d.all, d.reason
    return {s for s in ci_scope.SCOPES if d.runs(s)}


@pytest.mark.parametrize("paths,texts,expected", [
    (["docs/testing.md", "README.md"], {}, {"techradar"}),
    ([".kiro" + "/specs/x/tasks.md"], {}, {"techradar", "tests"}),
    (["docs/runbooks/x.md"], {}, {"techradar", "tests"}),
    (["dashboard/internal/collector/github.go"], {}, {"dashboard"}),
    (["dashboard/internal/web/render.go"], {}, {"dashboard", "site"}),
    (["dashboard/go.mod"], {}, {"dashboard", "drumcharts", "tests"}),
    (["apps/mealie/deployment.yaml", "deploy/apps/mealie/deployment-mealie.yaml"], {},
     {"manifests", "preprod", "tests"}),
    (["platform/tetragon/values.yaml"], {}, {"manifests", "tests"}),
    (["platform/x/rules.yaml", "deploy/platform/x/prometheusrule-x.yaml"],
     {"platform/x/rules.yaml": [RULE], "deploy/platform/x/prometheusrule-x.yaml": [RULE]},
     {"promtool", "alertmanager", "manifests", "preprod", "tests"}),
    # Deleted: only the base text carries the kind.
    (["deploy/apps/x/prometheusrule-x.yaml"], {"deploy/apps/x/prometheusrule-x.yaml": [RULE]},
     {"promtool", "alertmanager", "manifests", "preprod", "tests"}),
    (["tests/prometheus/x_test.yaml"], {}, {"promtool", "tests"}),
    (["talos/talconfig.yaml", "platform/tuppr/upgrades/talos-upgrade.yaml",
      "deploy/platform/tuppr/talosupgrade-talos.yaml"], {}, {"talos", "manifests", "preprod", "tests"}),
    (["talos/talconfig.yaml"], {}, {"talos", "preprod", "tests"}),
    (["infrastructure/cilium/values.yaml"], {}, {"talos", "preprod", "manifests", "tests"}),
    (["esphome/x.yaml"], {}, {"esphome", "tests"}),
    (["scripts/check-indexers.sh"], {}, {"tests"}),
])
def test_sample_changes(paths, texts, expected):
    assert scopes(paths, texts) == expected


@pytest.mark.parametrize("paths", [
    [".github/workflows/ci.yaml"],
    ["scripts/ci/repo_policy.py"],
    ["ci/helm-releases.yaml"],
    ["Taskfile.yml"],
    ["scripts/render-deploy.sh"],
    ["LICENSE"],
    ["newdir/file"],
    ["docs/testing.md", "scripts/lib/pins.sh"],
    [],
])
def test_runs_everything(paths):
    d = ci_scope.classify(paths, lambda p: [])
    assert d.all and d.reason
    assert all(d.runs(s) for s in ci_scope.SCOPES)


def test_unknown_and_empty_warn_shared_does_not():
    assert ci_scope.classify(["LICENSE"], lambda p: []).warn
    assert ci_scope.classify([], lambda p: []).warn
    assert not ci_scope.classify(["ci/x"], lambda p: []).warn


def test_reader_that_raises_runs_everything():
    def boom(path):
        raise OSError("unreadable")
    d = ci_scope.classify(["deploy/apps/x/a.yaml"], boom)
    assert d.all and d.warn and "unreadable" in d.reason


@pytest.mark.parametrize("event", ["push", "workflow_dispatch", "schedule", "merge_group"])
def test_other_events_run_everything(event, tmp_path, capsys):
    out = tmp_path / "out"
    assert ci_scope.main(["--event", event, "--files", "docs/testing.md", "--github-output", str(out)]) == 0
    assert set(out.read_text().splitlines()) == {"all=true"} | {f"{s}=true" for s in ci_scope.SCOPES}
    assert "::warning::" not in capsys.readouterr().out


def test_matches_only_exact_and_dir():
    assert ci_scope.matches("docs/**", "docs/a/b.md")
    assert not ci_scope.matches("docs/**", "docsx/a.md")
    assert not ci_scope.matches("docs/**", "docs")
    assert ci_scope.matches("Taskfile.yml", "Taskfile.yml")
    assert not ci_scope.matches("*.yml", "Taskfile.yml")


# The CLI in a throwaway repository.

def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, env=env)


def run(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True,
                          text=True, env=env)


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    for rel, text in {"apps/x/a.yaml": "kind: ConfigMap\n", "deploy/apps/x/prometheusrule-x.yaml": RULE,
                      "docs/b.md": "b\n"}.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "base")
    return root


def read_outputs(path):
    lines = path.read_text().splitlines()
    keys = [line.split("=", 1)[0] for line in lines]
    assert len(lines) == 14 and sorted(keys) == sorted(["all", *ci_scope.SCOPES])
    return dict(line.split("=", 1) for line in lines)


def test_cli_rename_counts_both_paths(repo, tmp_path):
    git(repo, "mv", "apps/x/a.yaml", "docs/a.yaml")
    git(repo, "commit", "-q", "-m", "move")
    out = tmp_path / "out"
    r = run(repo, "--base", "HEAD^1", "--head", "HEAD", "--github-output", str(out))
    assert r.returncode == 0, r.stderr
    o = read_outputs(out)
    assert o["all"] == "false"
    assert {k for k, v in o.items() if v == "true"} == {"manifests", "tests", "techradar"}


def test_cli_deleted_prometheusrule_from_base(repo, tmp_path):
    git(repo, "rm", "-q", "deploy/apps/x/prometheusrule-x.yaml")
    git(repo, "commit", "-q", "-m", "delete")
    out, summary = tmp_path / "out", tmp_path / "summary"
    r = run(repo, "--base", "HEAD^1", "--github-output", str(out), "--summary", str(summary))
    assert r.returncode == 0, r.stderr
    o = read_outputs(out)
    assert {k for k, v in o.items() if v == "true"} == {"promtool", "alertmanager", "manifests", "preprod",
                                                        "tests"}
    s = summary.read_text()
    assert "| promtool | run | `deploy/apps/x/prometheusrule-x.yaml` |" in s
    assert "| site | skip |  |" in s


def test_cli_git_error_runs_everything(repo, tmp_path):
    out = tmp_path / "out"
    r = run(repo, "--base", "no-such-rev", "--github-output", str(out), "--explain")
    assert r.returncode == 0, r.stderr
    assert set(read_outputs(out).values()) == {"true"}
    assert "::warning::ci_scope: every job runs: error: git diff" in r.stdout
    assert "| tests | run | everything: error: git diff" in r.stdout


def test_cli_exception_writes_every_scope_true(monkeypatch, tmp_path, capsys):
    def boom(*a):
        raise RuntimeError("forced")
    monkeypatch.setattr(ci_scope, "changed", boom)
    out = tmp_path / "out"
    assert ci_scope.main(["--base", "HEAD^1", "--github-output", str(out)]) == 0
    assert set(read_outputs(out).values()) == {"true"}
    assert "::warning::ci_scope: every job runs: error: forced" in capsys.readouterr().out


def test_cli_files_mode_and_explain(repo):
    r = run(repo, "--files", "docs/b.md", "deploy/apps/x/prometheusrule-x.yaml", "--explain")
    assert r.returncode == 0, r.stderr
    rows = {line.split("|")[1].strip(): line.split("|")[2].strip()
            for line in r.stdout.splitlines()[2:]}
    assert {s for s, v in rows.items() if v == "run"} == {"techradar", "promtool", "alertmanager", "manifests",
                                                          "preprod", "tests"}


def test_cli_explain_lists_at_most_three_files():
    d = ci_scope.classify([f"docs/{i}.md" for i in range(5)], lambda p: [])
    assert "| techradar | run | `docs/0.md`, `docs/1.md`, `docs/2.md` (+2 more) |" in ci_scope.table(d)


# Guards over the real tree.

def tracked():
    out = subprocess.run(["git", "-C", str(REPO), "ls-files", "-z"], check=True, capture_output=True).stdout
    return [p for p in out.decode().split("\0") if p]


TRACKED = tracked()


def tree_read(path):
    return ci_scope.tree_reader(str(REPO / path))


def gives(path, scope):
    return ci_scope.classify([path], tree_read).runs(scope)


def under(path):
    """Tracked files at path or under it."""
    path = path.rstrip("/")
    return [f for f in TRACKED if f == path or f.startswith(path + "/")]


CHECK_JOBS = ("site", "dashboard", "techradar", "drumcharts", "portal", "jamulus", "esphome")
FILTER = re.compile(r"""grep -qE '([^']+)' <<<"\$changed\"""")


@pytest.mark.parametrize("job", CHECK_JOBS)
def test_guard_check_script_filters(job):
    text = (SCRIPTS / f"{job}-check.sh").read_text()
    m = FILTER.search(text)
    assert m, f"{job}-check.sh: no change filter found"
    rx = re.compile(m.group(1))
    hits = [f for f in TRACKED if rx.search(f)]
    assert hits
    assert [f for f in hits if not gives(f, job)] == []


def test_guard_talos_plan_paths():
    text = (SCRIPTS / "talos-upgrade-rehearsal.sh").read_text()
    lists = re.findall(r"git diff --name-only FETCH_HEAD HEAD -- ([^)]+)\)", text)
    assert len(lists) >= 2
    for path in " ".join(lists).split():
        files = under(path)
        assert files, path
        assert [f for f in files if not gives(f, "talos")] == []


def test_guard_talos_preprod_reads():
    text = (SCRIPTS / "talos-preprod.sh").read_text()
    m = re.search(r"^READS=\(([^)]*)\)", text, re.M)
    assert m, "talos-preprod.sh: no READS=(...) array"
    paths = m.group(1).split()
    assert paths
    for path in paths:
        files = under(path)
        assert files, path
        assert [f for f in files if not gives(f, "preprod")] == [], path


def own_rule(path):
    return ci_scope.is_shared(path) or any(ci_scope.matches(p, path) for p, _ in ci_scope.RULES
                                           if p != "scripts/**")


# sops-age.sh names age-key.sh in an error message; CI never runs it.
NOT_RUNS = {("scripts/lib/sops-age.sh", "scripts/age-key.sh")}


def test_guard_scripts_ci_runs():
    ref = re.compile(r"scripts/[A-Za-z0-9_./-]*[A-Za-z0-9_-]")
    queue = deque([".github/workflows/ci.yaml", ".pre-commit-config.yaml",
                   *(f for f in TRACKED if f.startswith("scripts/ci/"))])
    seen, found = set(queue), set()
    while queue:
        src = queue.popleft()
        for m in ref.finditer((REPO / src).read_text(errors="replace")):
            p = m.group(0).rstrip("/")
            if not (REPO / p).exists() or (src, p) in NOT_RUNS:
                continue
            found.add(p)
            if (REPO / p).is_file() and p not in seen:
                seen.add(p)
                queue.append(p)
    outside = {p for p in found if not p.startswith(("scripts/ci/", "scripts/lib/"))}
    assert "scripts/render-deploy.sh" in outside
    bad = sorted(f for p in outside for f in under(p) if not own_rule(f))
    assert bad == []


PY_PATH = re.compile(r'\b(?:REPO|ROOT|root)\s*/\s*f?"([^"]*)"((?:\s*/\s*f?"[^"]*")*)')
PY_SEGMENT = re.compile(r'/\s*f?"([^"]*)"')
SH_PATH = re.compile(r"\$\{?REPO_ROOT\}?/([A-Za-z0-9_./-]+)")
# test_o11y_compare.py names docs/ as an output directory the script must refuse.
NOT_READS = {("tests/test_o11y_compare.py", "docs")}


def reads_in(text, suffix):
    """Repository-rooted paths in a test file; a path cut at `{` ends with `*`."""
    if suffix == ".sh":
        return [m.group(1).rstrip("/") for m in SH_PATH.finditer(text)]
    paths = []
    for m in PY_PATH.finditer(text):
        parts = [m.group(1), *PY_SEGMENT.findall(m.group(2))]
        path = ""
        for part in parts:
            if "{" in part:
                path += part.split("{", 1)[0] + "*"
                break
            path += part.strip("/") + "/"
        paths.append(path.rstrip("/"))
    return paths


def test_guard_tests_reads():
    checked, bad = 0, []
    for t in TRACKED:
        if not t.startswith("tests/") or not t.endswith((".py", ".sh")):
            continue
        for p in reads_in((REPO / t).read_text(errors="replace"), t[-3:]):
            if p in ("", "*") or (t, p) in NOT_READS:
                continue
            files = ([f for f in TRACKED if f.startswith(p[:-1])] if p.endswith("*") else under(p))
            checked += bool(files)
            bad += [(t, p, f) for f in files if not gives(f, "tests")]
    assert checked > 100
    assert bad == []


def test_guard_prometheusrules():
    rules = [f for f in TRACKED if f.startswith(ci_scope.PROMRULE_DIRS)
             and re.search(r"(?m)^kind: PrometheusRule", (REPO / f).read_text(errors="replace"))]
    assert rules
    assert [f for f in rules if not (gives(f, "promtool") and gives(f, "alertmanager"))] == []


def test_guard_unmatched_paths_are_top_level_or_zap():
    unmatched = [f for f in TRACKED if not ci_scope.is_shared(f) and ci_scope.rule_scopes(f) is None]
    assert [f for f in unmatched if "/" in f and not f.startswith(".zap/")] == []
