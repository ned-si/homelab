---
kind: change
status: active
created: 2026-12-23
issue: 2963
---

# Requirements: ci-runs-affected-jobs

## Introduction

Every `ci` run starts all 17 jobs, whatever the pull request touches.
Issue #2963 measured the last 200 completed `ci` runs on 2026-12-23
(15:29-20:27Z, 186 pull request runs and 14 pushes):

- Up to 20 `ci` jobs ran at once, the limit of GitHub Free for the whole
  account, and a job waited a median 5 to 11 minutes for a runner.
- The gate time (run start to the `ci` job's end) was 18.6 min median and
  36.3 min p90.
- A docs-only pull request cost the same 31 runner minutes as a manifest
  pull request.
- `site`, `dashboard`, `techradar`, `drumcharts`, `portal`, `jamulus` and
  `esphome` already exit early when their paths did not change (in 56% to
  100% of runs), but only after they waited for and took a runner.

The operator, on 2026-12-23: "CI should definitely only run useful parts,
not everything all the time."

This spec adds a first job, `scope`, that decides from the changed files
which jobs a pull request can affect, and skips the others at the job
level, so they never take a runner. `ci` stays the one required check and
accepts a skipped job only when `scope` ruled it out. Shared inputs,
pushes to `main` and a daily full run on `main` run every job; the
security gates always run; any doubt runs every job. Non-goals are under
[Out of scope](#out-of-scope).

## Glossary

- **Scope**: one of the 13 decisions of `scripts/ci/ci_scope.py`, each
  `true` (run) or `false` (skip): the jobs `tests`, `promtool`,
  `alertmanager`, `talos`, `preprod`, `site`, `dashboard`, `techradar`,
  `drumcharts`, `portal`, `jamulus`, `esphome`, and `manifests` (the
  kubeconform and Kyverno steps of `render`).
- **Scoped job**: one of the 12 jobs above. It needs `scope` and runs
  unless its scope is exactly `false`. `talos-upgrade` follows `talos`.
- **Shared input**: a path whose change can affect any job, so it runs
  every job: `.github/`, `scripts/ci/`, `scripts/lib/`, `ci/`,
  `Taskfile.yml`, `.pre-commit-config.yaml`, the renderers and vendoring
  scripts, the scripts CI runs, and any path no rule names
  ([design, Rules](design.md#rules)).
- **Full run**: a `ci` run in which every scope is `true`: every event
  other than `pull_request`, a pull request that changes a shared input,
  and every fail-closed case.
- **Base rules**: the copy of `scripts/ci/ci_scope.py` at the pull
  request's base commit (`HEAD^1` of GitHub's merge commit), which judges
  the change; the head's copy never does.

## Requirement 1: Path scoping

**User story:** As the operator, I want a pull request to start only the
jobs its change can affect, so that the others never wait for or take a
runner.

1. THE `scope` job SHALL list the files a pull request changes with
   `git diff --no-renames --name-only -z HEAD^1 HEAD` and decide each of
   the 13 scopes, by the base rules. (`tests/test_ci_scope.py`)
2. THE rules SHALL be additive: a file gets the union of every rule it
   matches, and a moved file counts under its old and its new path.
   (`tests/test_ci_scope.py`)
3. THE scope step SHALL run the base's `scripts/ci/ci_scope.py`, never
   the head's. (`tests/test_ci_workflow.py`, the scope step in a
   throwaway repository)
4. Each scoped job SHALL need `scope` and carry
   `if: ${{ !cancelled() && needs.scope.outputs.<job> != 'false' }}`, so
   a skip happens at the job level. (`tests/test_ci_workflow.py`)
5. THE `render` steps "Restore kubeconform schemas", kubeconform and
   Kyverno SHALL run only when the `manifests` scope is not `false`.
   (`tests/test_ci_workflow.py`)

## Requirement 2: Fail closed

**User story:** As the operator, I want any doubt about a change to run
every job, so that a gap in the rules or the detection never lets a
change merge unchecked.

1. WHEN the event is not `pull_request` THEN every scope SHALL be `true`.
   (`tests/test_ci_scope.py`)
2. WHEN a changed path matches no rule, the file list is empty, git fails
   or the script raises THEN every scope SHALL be `true`, the script SHALL
   print a `::warning::` naming the reason and exit 0.
   (`tests/test_ci_scope.py`)
3. THE script SHALL write `$GITHUB_OUTPUT` once, after the decision is
   complete, with `all` and all 13 scopes, so a crash leaves no partial
   outputs. (`tests/test_ci_scope.py`, the CLI cases)
4. WHEN the base has no `scripts/ci/ci_scope.py` or the script fails THEN
   the scope step SHALL write no output, and every scoped job SHALL run:
   a missing output is not `false`. (`tests/test_ci_workflow.py`)
5. WHEN the `scope` job fails THEN every scoped job SHALL still run
   (`!cancelled()`). (`tests/test_ci_workflow.py`)

## Requirement 3: Shared inputs

**User story:** As the operator, I want a change to what CI itself reads
to run everything, so that a CI change is tested by the full CI before it
judges anyone.

1. A change under `.github/`, `scripts/ci/`, `scripts/lib/` or `ci/`, to
   `Taskfile.yml` or `.pre-commit-config.yaml`, to a renderer or
   vendoring script, or to a script CI runs SHALL run every job.
   (`tests/test_ci_scope.py`)
2. Every `scripts/` path named in `.github/workflows/ci.yaml`,
   `.pre-commit-config.yaml` or the files under `scripts/ci/`, followed
   transitively, SHALL run every job or match a rule other than the
   `scripts/**` catch-all. (guard in `tests/test_ci_scope.py`)
3. Every tracked file that matches no rule SHALL be a top-level file or
   under `.zap/`, so a new top-level directory runs everything until it
   gets a rule. (guard in `tests/test_ci_scope.py`)

## Requirement 4: Always

**User story:** As the operator, I want the security and repository gates
on every run, so that no path rule can switch them off.

1. `lint`, `security` and `pr-metadata` SHALL have no dependency on
   `scope`; `lint` and `security` SHALL run on every run and
   `pr-metadata` on every pull request. (`tests/test_ci_workflow.py`)
2. `render` SHALL run on every run (`if: ${{ !cancelled() }}`), with its
   render step and its "Repository policy" step ungated.
   (`tests/test_ci_workflow.py`)

## Requirement 5: Scopes

**User story:** As the operator, I want each kind of change to run the
jobs that check it and no others, so that a docs fix does not wait behind
a Kyverno run.

1. A pull request that changes only docs (`docs/`, `.kiro/`, root
   Markdown) SHALL run no scoped job but `techradar`, plus `tests` for
   `docs/runbooks/` and `docs/pentest/`. (`tests/test_ci_scope.py`)
2. A Go module's job (`dashboard`, `portal`, `techradar`, `drumcharts`)
   SHALL run only for its module's paths and the paths its check reads.
   (`tests/test_ci_scope.py`)
3. `preprod` SHALL run only for `deploy/`. (`tests/test_ci_scope.py`)
4. kubeconform and Kyverno (`manifests`) SHALL run only for `deploy/` and
   the sources that render: `apps/`, `platform/`, `infrastructure/`,
   `clusters/`, `components/`, `bootstrap/`, `policies/` and
   `scripts/nas-canary/`. (`tests/test_ci_scope.py`)
5. `promtool` and `alertmanager` SHALL run only for a file under
   `deploy/`, `platform/` or `apps/` that holds a PrometheusRule at the
   head or the base, their tests (`tests/prometheus/`,
   `tests/alertmanager/`) and the Alertmanager config
   (`platform/kube-prometheus-stack/values.yaml`, `alertmanager` only).
   (`tests/test_ci_scope.py`, the PrometheusRule guard)
6. Every other scope SHALL follow the rules table of
   [design, Rules](design.md#rules). (`tests/test_ci_scope.py`)

## Requirement 6: Never narrower than today

**User story:** As the operator, I want the scope never to skip a check
that today's scripts would have run, so that path scoping removes only
work that could not find anything.

1. Every tracked path that the change filter of a check script
   (`scripts/ci/{site,dashboard,techradar,drumcharts,portal,jamulus,esphome}-check.sh`,
   its `grep -qE '...' <<<"$changed"` line) matches SHALL run that job or
   everything. (guard in `tests/test_ci_scope.py`)
2. Every path in the `git diff --name-only FETCH_HEAD HEAD -- ...` lists
   of `scripts/ci/talos-upgrade-rehearsal.sh` SHALL run `talos` or
   everything. (guard in `tests/test_ci_scope.py`)
3. Every repository-rooted path a test in `tests/` reads SHALL run
   `tests` or everything. (guard in `tests/test_ci_scope.py`)
4. THE 7 check scripts SHALL run with `--all` in `ci.yaml`, so the
   job-level decision is the only one and a full run checks everything.
   (`tests/test_ci_workflow.py`)

## Requirement 7: The aggregate

**User story:** As the operator, I want `ci` to stay the one required
check and to mean "every job this change needs passed", so that branch
protection needs no change.

1. THE aggregate job SHALL keep the id `ci` with no `name:`, so the
   required context stays `ci`, and `if: ${{ always() }}`, so it is never
   skipped. (`tests/test_ci_workflow.py`; `gh api
   repos/ned-si/homelab/branches/main/protection`)
2. `ci` SHALL need every job, `scope` included, and its loop SHALL cover
   exactly its `needs`. (`tests/test_ci_workflow.py`)
3. `ci` SHALL pass only when every job succeeded or was skipped with
   `scope` successful and the job's output `false`, or is `pr-metadata`
   off a pull request, or `talos-upgrade` without a planned rehearsal. A
   failed `scope` SHALL be accepted, with a warning, when every job ran.
   (`tests/test_ci_workflow.py`, the aggregate cases)
4. A job skipped while its output is `true` or missing, `pr-metadata`
   skipped on a pull request, `talos-upgrade` skipped with a planned
   rehearsal, or a job missing from `needs` SHALL fail `ci`.
   (`tests/test_ci_workflow.py`, the aggregate cases)

## Requirement 8: Daily full run

**User story:** As the operator, I want a full `ci` run on `main` at least
once a day, so that what a scoped pull request skipped, and drift on days
without a push, show within 24 hours.

1. WHEN no `push` or `workflow_dispatch` run of `ci` on `main` was created
   in the last 24 hours (any status) THEN `ci-nightly` SHALL dispatch
   `ci.yaml` on `main`; otherwise it SHALL dispatch nothing.
   (`tests/bash/test_ci_nightly.sh`)
2. WHEN `gh` fails THEN the job SHALL fail and dispatch nothing.
   (`tests/bash/test_ci_nightly.sh`)
3. `ci-nightly` SHALL run on a daily schedule, on `workflow_dispatch` and
   after `renovate-next` completes on `main`, skipping without a runner
   the `renovate-next` runs that a `workflow_run` started, with
   `permissions: {}` at the top and only `contents: read` and
   `actions: write` on its job. (`tests/test_ci_workflow.py`)

## Requirement 9: Dry run

**User story:** As anyone changing the repository, I want to see before
pushing which jobs a branch will run and why.

1. `python3 scripts/ci/ci_scope.py --base <rev> --head <rev> --explain`
   SHALL print each scope, run or skip, with up to three files that
   triggered it, or "everything: <reason>". (`tests/test_ci_scope.py`)
2. THE `scope` job SHALL write the same table to the step summary.
   (`tests/test_ci_scope.py`)

## Acceptance

A docs-only, a Go-only, an app manifest and a CI pull request each run
the jobs of Requirement 5 (or every job for the CI one), measured after
the merge of task 3 with the same commands as #2963's measurement.

## Out of scope

- Making a job faster: the 11-minute `tests` job is #2964.
- Changing what any job checks, or splitting a job.
- CodeQL.
- The merge script: the `scripts/pr-merge.sh` change that rebases only on
  a conflict is separate work.
- An alert on a red `main`: #2962.
- Narrowing `tests` per test file, and carving `.github/renovate.json5` or
  `ci/secret-rotation.tsv` out of the shared inputs
  ([design, Alternatives considered](design.md#alternatives-considered)).
