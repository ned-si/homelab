# Tasks: ci-runs-affected-jobs

One PR per task, in order, each `Spec: ci-runs-affected-jobs#<n>`, merged
with `scripts/pr-merge.sh`; CI is the gate. Model and effort per
[agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it. Task n is ticked with its PR number by
the PR of task n+1, task 3 by the closing PR. Task 3 needs task 1 on
`main`: the `scope` job runs the base's `scripts/ci/ci_scope.py`. No task
changes a GitHub setting or the cluster.

- [x] 1. The scope classifier and its tests, not wired (#2977). Areas:
      `scripts/ci/`, `tests/`. Model: claude-opus-5.5 high.
      Files: `scripts/ci/ci_scope.py` (new, mode 755, standard library
      only, its docstring links `docs/testing.md`; `SCOPES` in this
      order: `tests`, `promtool`, `alertmanager`, `talos`, `preprod`,
      `site`, `dashboard`, `techradar`, `drumcharts`, `portal`,
      `jamulus`, `esphome`, `manifests`), `tests/test_ci_scope.py` (new)
      ([design, The scope job](design.md#the-scope-job),
      [Rules](design.md#rules), [Tests and guards](design.md#tests-and-guards)).
      Check: `python3 -m pytest tests/test_ci_scope.py` passes: every
      sample change gives exactly its scopes and `false` for the rest, the
      run-everything cases, the CLI cases and the five guards on the tree;
      the module is at least 80% covered; ruff clean;
      `python3 scripts/ci/ci_scope.py --files docs/testing.md README.md --explain`
      runs only `techradar`; nothing under `.github/` changes, so CI
      behaves as today. [1.1, 1.2, 2.1-2.3, 3, 5, 6.1-6.3, 9]
- [x] 2. The daily full run (#3046). Areas: `.github/`, `scripts/ci/`, `tests/`,
      `docs/`. Model: claude-opus-5.5 high.
      Files: `.github/workflows/ci-nightly.yaml` (new),
      `scripts/ci/ci-nightly.sh` (new, mode 755),
      `tests/bash/test_ci_nightly.sh` (new), the `ci-nightly` test in
      `tests/test_ci_workflow.py`, the daily run in `docs/testing.md`
      section 2 ([design, Daily full run](design.md#daily-full-run)).
      Check: `bash tests/bash/test_ci_nightly.sh` and
      `python3 -m pytest tests/test_ci_workflow.py` pass; actionlint,
      shellcheck, yamllint and `scripts/ci/check-pins.sh` are clean;
      `ci.yaml` is unchanged; after the merge,
      `gh run list --repo ned-si/homelab --workflow ci-nightly.yaml` shows
      `dispatch` skipped for the `renovate-next` runs a `ci` completion
      started and green otherwise. [8]
- [x] 3. The wiring: path-scoped jobs in `ci.yaml` (#3054). Areas: `.github/`,
      `tests/`, `docs/`, `.kiro/steering/`, `.kiro/specs/`, `README.md`.
      Model: claude-opus-5.5 high.
      Files: `.github/workflows/ci.yaml` (the `scope` job, the 12 scoped
      jobs, render's three gated steps, `--all` on the 7 check steps, the
      aggregate), `tests/test_ci_workflow.py`, and the docs of
      [design, Docs](design.md#docs): `docs/testing.md`,
      `.kiro/steering/tech.md`, `README.md`, `docs/homelab-dashboard.md`,
      `.kiro/specs/tech-radar/design.md`
      ([design, The jobs in `ci.yaml`](design.md#the-jobs-in-ciyaml),
      [The aggregate `ci`](design.md#the-aggregate-ci)).
      Check: `python3 -m pytest tests/test_ci_workflow.py tests/test_ci_scope.py`
      passes, the 9 aggregate cases included; actionlint, yamllint and
      `scripts/ci/check-pins.sh` are clean; the job id `ci` and its
      `if: ${{ always() }}` are unchanged; the PR's own CI has `scope`
      report "everything" (`.github/` changed) and every job run and pass;
      no doc says that `ci` needs every job to pass or that a job exits
      early. [1.3-1.5, 2.4, 2.5, 4, 6.4, 7; acceptance]

The spec closes in the PR after task 3: its requirements are folded into
the `gitops-delivery` area spec, its decisions into `docs/testing.md`
("Why it is like this"), the directory is deleted, the index gets its
closed line, and the PR says `Closes #2963`.
