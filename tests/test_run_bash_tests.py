"""tests/run-bash-tests.sh: parallel runs, output in list order, fail closed."""
from __future__ import annotations

import os
import shutil
import subprocess

from conftest import REPO

RUNNER = REPO / "tests" / "run-bash-tests.sh"


def tree(tmp_path, files):
    """Copy the runner under tmp_path/tests and write {relpath: body} test files."""
    tests = tmp_path / "tests"
    for sub in ("bash", "smoke"):
        (tests / sub).mkdir(parents=True)
    shutil.copy(RUNNER, tests / "run-bash-tests.sh")
    for rel, body in files.items():
        (tests / rel).write_text("#!/bin/bash\n" + body + "\n")
    return tests / "run-bash-tests.sh"


def run(runner, **env):
    return subprocess.run(
        ["bash", str(runner)],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        check=False,
    )


ALL_PASS = {
    "bash/test_b.sh": "echo '  ok b'",
    "bash/test_a.sh": "echo '  ok a'",
    "smoke/test_s.sh": "echo '  ok s'",
}


def test_all_pass_in_list_order(tmp_path):
    res = run(tree(tmp_path, ALL_PASS))
    assert res.returncode == 0, res.stdout + res.stderr
    lines = res.stdout.splitlines()
    assert lines == [
        "== test_s.sh",
        "  ok s",
        "== test_a.sh",
        "  ok a",
        "== test_b.sh",
        "  ok b",
        "bash tests: all passed",
    ]


def test_one_fails(tmp_path):
    files = {**ALL_PASS, "bash/test_b.sh": "echo '  not ok b'; exit 1"}
    res = run(tree(tmp_path, files))
    assert res.returncode == 1
    assert "FAILED: test_b.sh" in res.stdout
    assert "  ok a" in res.stdout
    assert "  ok s" in res.stdout
    assert "  not ok b" in res.stdout
    assert "all passed" not in res.stdout


def test_killed_test_fails(tmp_path):
    files = {**ALL_PASS, "bash/test_a.sh": "kill -9 $$"}
    res = run(tree(tmp_path, files))
    assert res.returncode == 1
    assert "FAILED: test_a.sh" in res.stdout
    assert "all passed" not in res.stdout


def test_runs_in_parallel(tmp_path):
    # Each test waits for the other's marker: both pass only when they overlap.
    wait = (
        'touch "$MARKS/{me}"\n'
        "for i in $(seq 50); do "
        '[ -e "$MARKS/{other}" ] && exit 0; sleep 0.2; done; exit 1'
    )
    files = {
        "bash/test_x.sh": wait.format(me="x", other="y"),
        "bash/test_y.sh": wait.format(me="y", other="x"),
    }
    marks = tmp_path / "marks"
    marks.mkdir()
    res = run(tree(tmp_path, files), BASH_TESTS_JOBS="2", MARKS=str(marks))
    assert res.returncode == 0, res.stdout + res.stderr


def test_output_independent_of_jobs(tmp_path):
    runner = tree(tmp_path, ALL_PASS)
    serial = run(runner, BASH_TESTS_JOBS="1")
    parallel = run(runner, BASH_TESTS_JOBS="3")
    assert serial.returncode == parallel.returncode == 0
    assert serial.stdout == parallel.stdout


def test_no_tests(tmp_path):
    res = run(tree(tmp_path, {}))
    assert res.returncode == 0
    assert res.stdout == "bash tests: all passed\n"
