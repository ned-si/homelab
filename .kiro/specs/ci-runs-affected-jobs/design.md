# Design: ci-runs-affected-jobs

## Overview

```
scope ──┬─> render (always; kubeconform + Kyverno only for manifests)
        ├─> tests, promtool, alertmanager, talos (-> talos-upgrade), preprod,
        │   site, dashboard, techradar, drumcharts, portal, jamulus, esphome
        │   (each: unless scope says false)
lint, security, pr-metadata (always, no dependency)
                                       └──> ci (always(): the aggregate)
```

1. A new first job, `scope`, lists the files the pull request changes and
   decides, from a rule table in `scripts/ci/ci_scope.py`, which jobs can be
   affected. It writes one output per scope, `true` or `false`.
2. Each scoped job needs `scope` and runs unless its output is exactly
   `false`: `if: ${{ !cancelled() && needs.scope.outputs.<job> != 'false' }}`.
   A missing or empty output (the `scope` job failed, or the rules do not
   know the job) runs the job.
3. `lint`, `security` and `pr-metadata` keep running on every event with
   no dependency on `scope`. `render` needs `scope` and always runs; its
   kubeconform and Kyverno steps run only when the `manifests` scope is not
   `false`. Its render and repository-policy steps always run.
4. `ci` accepts a skipped job only when `scope` succeeded and said `false`
   for that job (plus today's two exceptions). Everything else must
   succeed.
5. On every event other than `pull_request` the scope is "everything".
   A new workflow, `ci-nightly`, dispatches a full `ci` run on `main` when
   no full run started in the last 24 hours.

## The required check

`gh api repos/ned-si/homelab/branches/main/protection`:
`required_status_checks.checks = [{"context": "ci", "app_id": 15368}]`,
`strict: false`; no rulesets. The context comes from the job id `ci` (no
`name:`). The design keeps that job id and adds no `name:`. The aggregate
keeps `if: ${{ always() }}`, so it is never skipped: a skipped required
check counts as passed on GitHub, and the aggregate must always decide.
No operator step is needed.

## The scope job

```yaml
scope:
  runs-on: ubuntu-26.04
  timeout-minutes: 5
  permissions:
    contents: read
  outputs:                       # one per scope, all 13
    tests: ${{ steps.scope.outputs.tests }}
    ...
    manifests: ${{ steps.scope.outputs.manifests }}
  steps:
    - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
      with:
        persist-credentials: false
        # HEAD^1 is the base (main for a pull request's merge commit).
        fetch-depth: 2
    - name: Decide which jobs the change needs
      id: scope
      env:
        EVENT: ${{ github.event_name }}
      run: |
        set -uo pipefail
        # The base's rules judge the change, so a pull request cannot loosen
        # the rules it is judged by. No output at all runs every job.
        if git show HEAD^1:scripts/ci/ci_scope.py > "$RUNNER_TEMP/ci_scope.py" 2>/dev/null; then
          python3 "$RUNNER_TEMP/ci_scope.py" --event "$EVENT" --base HEAD^1 --head HEAD \
            --github-output "$GITHUB_OUTPUT" --summary "$GITHUB_STEP_SUMMARY" \
            || echo "::warning::ci_scope.py failed: every job runs"
        else
          echo "::warning::the base has no scripts/ci/ci_scope.py: every job runs"
        fi
```

Decisions:

- Changed files: `git diff --no-renames --name-only -z HEAD^1 HEAD`. On a
  `pull_request` run the checkout is GitHub's merge commit, so this is
  exactly what the merge brings onto the base; the 7 check scripts already
  diff the same two commits. `--no-renames` lists a moved file under both
  paths, so a move out of `apps/` into `docs/` still counts as an `apps/`
  change.
- The rules come from the base commit. A pull request that edits
  `ci_scope.py` is judged by `main`'s copy, whose rules say
  `scripts/ci/` runs everything, so the new rules are tested by the full CI
  before they judge anyone. The first pull request that adds the file runs
  everything (no base copy). The script is standard library only, so it
  runs on its own from `$RUNNER_TEMP`.
- Events: only `pull_request` is scoped. `push`, `workflow_dispatch`,
  `schedule` and any other event run everything.
- Fail closed inside the script: an empty file list, a path no rule
  matches, a git error, or any exception sets every scope to `true`
  (exit 0, a `::warning::` naming the reason). The script writes
  `$GITHUB_OUTPUT` once, after the decision is complete, so a crash leaves
  no partial outputs; no outputs run every job.
- The step summary gets a table: each scope, run or skip, and up to three
  files that triggered it, or "everything: <reason>".

### `scripts/ci/ci_scope.py`

Standard library only, Python 3.11+.

```
ci_scope.py [--event NAME] (--base REV --head REV | --files PATH...)
            [--github-output FILE] [--summary FILE] [--explain]
```

- `SCOPES`: `tests`, `promtool`, `alertmanager`, `talos`, `preprod`,
  `site`, `dashboard`, `techradar`, `drumcharts`, `portal`, `jamulus`,
  `esphome` (job names) and `manifests` (render's kubeconform and Kyverno
  steps).
- `SHARED`: patterns that run everything.
- `RULES`: `(pattern, scopes)` pairs, additive: a file gets the union of
  every rule it matches; a file that matches no rule and no `SHARED`
  pattern runs everything.
- Patterns: an exact path, `dir/**` (everything under `dir/`), or the root
  Markdown rule (a path without `/` ending in `.md`). No other syntax.
- The PrometheusRule content rule: a changed `.yaml`/`.yml` file under
  `deploy/`, `platform/` or `apps/` whose version at the head or at the
  base has a line `kind: PrometheusRule` adds `promtool` and
  `alertmanager`. That is the files `promtool-check.sh`
  (`grep -rl '^kind: PrometheusRule' deploy`) and `alertmanager-test.sh`
  (`grep -rl '^kind: PrometheusRule' platform apps`) read, including a
  deleted one.
- `classify(paths, read) -> Decision` (`all`, `reason`, `scopes`: scope ->
  triggering paths). `read(path)` returns the texts the content rule looks
  at (head and base); git mode uses `git cat-file -e` then `git show`, the
  `--files` mode the working tree.
- `--explain` prints the decision table, so anyone can see what a branch
  would run: `python3 scripts/ci/ci_scope.py --base origin/main --head HEAD --explain`.
- Outputs: `all=true|false` and `<scope>=true|false` for every scope.

## Rules

Everything below is additive; "+" adds to what other rules give the file.

Runs everything (`SHARED`):

| Pattern | Why |
|---|---|
| `.github/**` | workflows, actions, Renovate config, CODEOWNERS (#2963 names `.github/` as a whole) |
| `scripts/ci/**`, `scripts/lib/**` | CI entry points and the pins they source |
| `ci/**` | lists CI reads, vendored schemas, hash-pinned requirements |
| `Taskfile.yml`, `.pre-commit-config.yaml` | tasks and hook pins |
| `scripts/render-deploy.sh`, `scripts/vendor-upstream.sh`, `scripts/kyverno-vendor.sh` | renderers and vendoring |
| `scripts/check-restic-repos.sh`, `scripts/dast-zap.sh`, `scripts/leak-check.sh`, `scripts/nas-maintenance.sh`, `scripts/pentest-scope-check.sh`, `scripts/placeholder-allowlist.tsv`, `scripts/placeholder-check.sh`, `scripts/published-hostnames.sh`, `scripts/renovate-dryrun.js`, `scripts/restic-rekey.sh`, `scripts/secrets-check.sh`, `scripts/secrets-inventory.sh`, `scripts/site-denylist.sh`, `scripts/site.sh`, `scripts/tls-check.sh`, `scripts/tofu.sh`, `scripts/trivy-gate.sh`, `scripts/trivy-waivers.sh`, `scripts/zap_sarif.py` | the checks `lint`, `render` and `security` run, and every other `scripts/` path the guard below finds referenced from CI |
| any path no rule matches | root dotfiles (`.yamllint.yaml`, `ruff.toml`, `.gitignore`, `.gitattributes`, `.sops.yaml`, `.trivyignore.yaml`, `.kube-linter.yaml`, `.gitleaks.toml`, `.coveragerc`), `LICENSE`, `.zap/`, any new top-level directory |

Per scope (jobs that always run are not listed):

| Pattern | Scopes |
|---|---|
| `docs/**`, `.kiro/specs/**` | `techradar` (the radar's links into them, as `techradar-check.sh` today) |
| `docs/pentest/**`, `docs/runbooks/**` | + `tests` (`test_pentest_scope.py`, `test_vuln_enrich.py`, `scripts/triage.sh` under `test_triage.sh` read them) |
| `.kiro/steering/**`, root `*.md` | none (lint, render's repo policy and security only) |
| `dashboard/**` | `dashboard` |
| `dashboard/internal/web/**` | + `site` |
| `dashboard/go.mod` | + `drumcharts` (same go line), `tests` |
| `dashboard/internal/web/testdata/**`, `dashboard/internal/telemetry/**`, `dashboard/internal/collector/testdata/**` | + `tests` (`test_site_markup.py`, `test_security_controls.py`, `test_o11y_compare.py`, `test_dashboard_dora_check.sh`) |
| `portal/**` | `portal` |
| `portal/internal/web/**` | + `site` (its layout and palette copies, #2949) |
| `techradar/**` | `techradar` |
| `drumcharts/**` | `drumcharts`, `site` |
| `portal/go.mod`, `techradar/go.mod`, `drumcharts/go.mod` | + `tests` (`test_vuln_scan.py` lists the modules) |
| `site/**` | `site`, `tests` |
| `site/assets/css/**` | + `drumcharts` |
| `apps/website/**` | `site` (+ the manifest rule) |
| `apps/website/techradar/**` | + `techradar` |
| `jamulus/**` | `jamulus`, `tests` |
| `platform/jamulus-probe/**` | + `jamulus` |
| `esphome/**`, `scripts/esphome.sh` | `esphome`, `tests` |
| `talos/**`, `scripts/talos-genconfig.sh` | `talos`, `tests` |
| `platform/tuppr/**` | + `talos` (tuppr's versions equal talconfig's) |
| `infrastructure/cilium/**`, `infrastructure/gateway-api/**` | + `talos` (its plan rehearses a Cilium or Gateway API change, [gitops-delivery](../gitops-delivery/requirements.md) 5.2) |
| `platform/keycloak/realm/access.conf`, `platform/keycloak/realm/groups.conf` | + `portal` |
| `platform/kube-prometheus-stack/values.yaml` | + `alertmanager` |
| PrometheusRule content rule | + `promtool`, `alertmanager` |
| `tests/**` | `tests` |
| `tests/prometheus/**` | + `promtool` |
| `tests/alertmanager/**` | + `alertmanager` |
| `deploy/**` | `manifests`, `preprod`, `tests` |
| `apps/**`, `platform/**`, `infrastructure/**`, `clusters/**`, `components/**`, `bootstrap/**`, `policies/**`, `scripts/nas-canary/**` | `manifests`, `tests` |
| `scripts/**` (not in `SHARED`) | `tests` |

Notes:

- `preprod` reads only `deploy/` (and `ci/`, which runs everything).
  repo-policy's `render-deploy --check`, which always runs, fails a pull
  request whose sources and `deploy/` disagree, so a source change that
  matters to `preprod` always comes with a `deploy/` change. A values file
  of an upstream chart (not rendered into `deploy/`) runs `manifests`,
  which renders the chart for kubeconform and Kyverno, and not `preprod`.
- The 7 check scripts' own filters and the talos plan's `git diff` lists
  are all covered by these rules; a guard test proves it (below).
- `tests` is skipped only for docs (outside `docs/pentest/` and
  `docs/runbooks/`), `.kiro/`, root Markdown and Go sources outside the
  test data that pytest and the bash tests read. Every other path runs it.
- What a docs-only pull request runs: `scope`, `lint`, `render` (render
  and repository policy with spec-lifecycle, alert-runbooks and the pentest
  rules; no kubeconform, no Kyverno), `security`, `pr-metadata`,
  `techradar`, `ci`.

## The jobs in `ci.yaml`

- Scoped jobs (`tests`, `promtool`, `alertmanager`, `talos`, `preprod`,
  `site`, `dashboard`, `techradar`, `drumcharts`, `portal`, `jamulus`,
  `esphome`): `needs: scope` and
  `if: ${{ !cancelled() && needs.scope.outputs.<job> != 'false' }}`.
  `!cancelled()` makes them run when `scope` failed.
- `talos-upgrade` keeps `needs: talos` and its `if:` on the plan; when
  `talos` is skipped, so is the rehearsal, and `ci` accepts it as today
  (`rehearse` is not `true`).
- The 7 check scripts run with `--all`: the job-level decision is the only
  one, so a shared-input change really checks everything. Their own
  filters stay for local use. Their `fetch-depth: 2` and its comment go:
  with `--all` nothing reads `HEAD^1` (the scripts only call
  `git rev-parse --show-toplevel`).
- `render`: `needs: scope`, `if: ${{ !cancelled() }}`. The steps "Restore
  kubeconform schemas", "kubeconform (...)" and "Kyverno policies (...)"
  add `&& needs.scope.outputs.manifests != 'false'` to their `if:`; "Save
  kubeconform schemas" already depends on the kubeconform step's outcome.
  The render step, the chart cache and "Repository policy" are unchanged.
- `lint`, `security`, `pr-metadata`: unchanged.
- Caches keep one saver each; a skipped saver leaves main's newest entry
  in place, and every restore falls back to its prefix.

## The aggregate `ci`

`needs` all jobs including `scope`; `if: ${{ always() }}`; the loop gains
`scope`. Per job, in order:

| Result | Accepted when | Printed |
|---|---|---|
| success | always | `ok <job>` |
| anything, job `scope` | always: everything had to run instead | `::warning::scope: <result>, every job had to run` |
| skipped, `pr-metadata` | the event is not `pull_request` | `skipped pr-metadata (not a pull request)` |
| skipped, `talos-upgrade` | `needs.talos.outputs.rehearse` is not `true` | `skipped talos-upgrade (no rehearsal planned)` |
| skipped, any other job | `needs.scope.result == 'success'` and `needs.scope.outputs.<job> == 'false'` | `skipped <job> (the change cannot affect it)` |
| anything else | never | `::error::<job>: <result>`, exit 1 |

The scope outputs are read from `toJSON(needs)` (`.scope.outputs[$j]`),
so the aggregate needs no new input. A job skipped while `scope` said
`true`, or said nothing, fails `ci`.

## Daily full run

`.github/workflows/ci-nightly.yaml`:

- Triggers: `schedule` (`41 1 * * *`), `workflow_dispatch`, and
  `workflow_run` of `renovate-next` (completed, branch `main`), because
  GitHub drops many scheduled runs (the fallback `site-publish` uses).
- Job `dispatch`: `if: ${{ github.event_name != 'workflow_run' ||
  github.event.workflow_run.event != 'workflow_run' }}`, so the
  `renovate-next` runs that a `ci` or `renovate-render` completion started
  (the bulk) skip without a runner; its push- and schedule-started runs
  still check. Permissions `contents: read`, `actions: write`;
  concurrency group `ci-nightly`, no cancel.
- `scripts/ci/ci-nightly.sh`: lists `repos/<repo>/actions/workflows/ci.yaml/runs?branch=main&per_page=30`;
  counts the runs with event `push` or `workflow_dispatch` created in the
  last 24 hours (any status: a queued or running one counts); when there
  are none, dispatches `ci.yaml` on `main` with `gh api --method POST -f
  ref=main repos/<repo>/actions/workflows/ci.yaml/dispatches` and prints
  `dispatched`, else `not due (<n> full runs since <time>)`. `NOW`
  (epoch seconds) overrides the clock for tests; jq does the time
  arithmetic. A `gh` error fails the job; the next trigger retries.
- A `workflow_dispatch` made with `GITHUB_TOKEN` starts a run (the
  documented exception), as `ci` on `main` with every job, the
  `talos-upgrade` rehearsal included (a manual run always rehearses).
- A separate workflow keeps the `ci` run list free of runs that do
  nothing: the dashboard's CI median counts every successful `ci` run
  (`dashboard/internal/collector/github.go`, `ciWalls`).
- Until #2962 lands, a red full run on `main` shows in the Actions list
  and on the next pull requests' main-based checks, not as a page.

## Tests and guards

`tests/test_ci_scope.py` (pytest, imports `ci_scope` through
`tests/conftest.py`'s `sys.path`):

- Sample changes and the scopes they run, every other scope `false`:
  docs only (`docs/testing.md`, `.kiro/specs/gitops-delivery/tasks.md`,
  `README.md`) -> `techradar`; a runbook -> `techradar`, `tests`; a
  dashboard Go file -> `dashboard`; `dashboard/internal/web/render.go` ->
  `dashboard`, `site`; `dashboard/go.mod` -> `dashboard`, `drumcharts`,
  `tests`; an app manifest (`apps/mealie/deployment.yaml` +
  `deploy/apps/mealie/deployment-mealie.yaml`) -> `manifests`, `preprod`,
  `tests`; an upstream chart's values -> `manifests`, `tests`; a
  PrometheusRule source and its render -> `promtool`, `alertmanager`,
  `manifests`, `preprod`, `tests`; a deleted PrometheusRule (base content
  only) -> `promtool`, `alertmanager`, ...; `tests/prometheus/x_test.yaml`
  -> `promtool`, `tests`; a Talos bump (`talos/talconfig.yaml`,
  `platform/tuppr/upgrades/talos-upgrade.yaml`, its `deploy/` file) ->
  `talos`, `manifests`, `preprod`, `tests`;
  `infrastructure/cilium/values.yaml` -> `talos`, `manifests`, `tests`;
  `esphome/x.yaml` -> `esphome`, `tests`; `scripts/check-indexers.sh` ->
  `tests`. A sample path under `.kiro/specs/` names a spec in the tree:
  repo-policy's `spec-lifecycle` fails on any other.
- Everything: `.github/workflows/ci.yaml`, `scripts/ci/repo_policy.py`,
  `ci/helm-releases.yaml`, `Taskfile.yml`, `scripts/render-deploy.sh`,
  `LICENSE`, `newdir/file`, an empty list, events `push`,
  `workflow_dispatch`, `schedule` and an unknown one, a reader that raises.
- The CLI in a throwaway git repository (base and head commits): the
  `$GITHUB_OUTPUT` lines (`all` and all 13 scopes, written once), a rename
  from `apps/` to `docs/` counts both paths, `--files` mode, `--explain`,
  and an exception path still writes every scope `true` and exits 0.
- Guard, the scripts' own filters: for each of the 7 check scripts, the
  regex of its `grep -qE '...' <<<"$changed"` line, applied to `git
  ls-files`; every match must give that job (or everything). For
  `talos-upgrade-rehearsal.sh`, every path in its `git diff --name-only
  FETCH_HEAD HEAD -- ...` lists must give `talos` (or everything). So the
  scope never runs a job less often than its script would have checked.
- Guard, what CI runs from `scripts/`: every `scripts/...` path named in
  `.github/workflows/ci.yaml`, `.pre-commit-config.yaml` and the files
  under `scripts/ci/`, followed transitively through the files it names,
  that exists and is outside `scripts/ci/` and `scripts/lib/`, must run
  everything or match a rule other than the `scripts/**` catch-all.
- Guard, what the tests read: every repository-rooted path in `tests/`
  (Python `REPO / "a/b"` and `REPO / "a" / "b"` chains, the same with
  `ROOT` or `root`, f-string prefixes up to the first `{`; bash
  `$REPO_ROOT/...`) must give `tests` (or everything). A new test reading a
  docs or Go path then fails until the rule names it.
- Guard, PrometheusRules: every tracked file under `deploy/`, `platform/`
  or `apps/` with a line `kind: PrometheusRule` gives `promtool` and
  `alertmanager`.
- Guard, unmatched paths: every tracked file that matches no rule and no
  `SHARED` pattern is a top-level file or under `.zap/`, so a new
  top-level directory gets a rule decision.

`tests/test_ci_workflow.py` (the wiring task):

- `scope`'s outputs are exactly `ci_scope.SCOPES`, each
  `${{ steps.scope.outputs.<scope> }}`.
- Every scope but `manifests` is a job with `needs` containing `scope` and
  exactly the `if:` above; the jobs with an `if:` are those plus `render`,
  `pr-metadata`, `talos-upgrade` and `ci`.
- `render` needs `scope`; the three gated steps carry the `manifests`
  condition and the render and repository-policy steps do not.
- The 7 check steps run `scripts/ci/<job>-check.sh --all`.
- The scope step, run in a throwaway repository: with `ci_scope.py` in the
  base commit and a docs change, `$GITHUB_OUTPUT` has `tests=false`; with
  no `ci_scope.py` in the base, it is empty.
- The aggregate, run with bash and a synthetic `NEEDS`: all success -> 0;
  docs-only skips with `false` outputs -> 0; a job skipped while its
  output is `true` -> 1; a job skipped with no output -> 1; `scope` failed
  and every job succeeded -> 0 with the warning; `scope` failed and a job
  skipped -> 1; `pr-metadata` skipped on `pull_request` -> 1;
  `talos-upgrade` skipped with `REHEARSE=true` -> 1; a job missing from
  `NEEDS` -> 1.

`tests/test_ci_workflow.py` also pins `ci-nightly` (the nightly task):
its three triggers, `permissions: {}` at the top, one job with exactly
`contents: read` and `actions: write` and the `if:` above, and the step
that runs `scripts/ci/ci-nightly.sh`.

`tests/bash/test_ci_nightly.sh` (the nightly task), with
`install_fake_gh` and `api_resp` from `tests/bash/lib.sh`: no run in 24 h
-> dispatches (the POST in `calls.log`); a push run 2 h ago -> not due; a
`workflow_dispatch` run in progress -> not due; only PR runs and a push
run 25 h ago -> dispatches; `gh` failing -> exit 1, no dispatch.

## Docs

The wiring task updates, in the same pull request:

- `docs/testing.md`: the layer table (rows 2 and 3, "Runs"), section 2's
  opening ("`ci` needs every job and fails unless each one passed"), a new
  "Path scoping" subsection (the rules table, fail closed, the base's rules,
  the daily run, the `--explain` dry run), the `site`, `dashboard` and
  `jamulus` bullets ("Skipped when nothing under ... changed"), the
  coverage table ("when its change filter runs it", "`tests`, every run"),
  and "Why it is like this" (the reasons and the rejected options below).
- `.kiro/steering/tech.md` "Checks", item 2: each job only when the change
  can affect it; shared inputs, pushes to `main` and the daily run run all;
  `ci` accepts a skip only when the scope ruled the job out.
- `README.md` (the `ci` paragraph, "needs all of them and fails unless
  each one passed"), `docs/homelab-dashboard.md` ("CI on pull requests":
  "It always runs and exits early"), `.kiro/specs/tech-radar/design.md`
  ("which exits early unless the diff"), the comments at the top of
  `ci.yaml` and above each changed job.

The nightly task adds the daily run to `docs/testing.md` section 2 and to
any list of workflows in `docs/` (`grep -rn "site-publish.yaml" docs`).
The closing task folds the requirements into the `gitops-delivery` area
spec (Requirement 2.2 says `ci` aggregates every job) and checks that the
decisions are in `docs/testing.md` "Why it is like this".

## Alternatives considered

- `on.pull_request.paths` on the workflow: a path-filtered workflow does
  not report at all, so the required `ci` check would stay pending; and it
  works per workflow, not per job. Rejected.
- `dorny/paths-filter` or a similar action: one more third-party action
  with the token in reach, YAML filter lists that cannot express "unknown
  path runs everything" or the base's rules, and no unit tests in this
  repository. Rejected for a 200-line standard library script with tests.
- Keep the in-script early exits and add more: an early exit still waits
  for and holds a runner (median 9-11 min wait in #2963's measurement),
  the cost this change removes. Rejected.
- Run the head's `ci_scope.py`: a pull request could then narrow the
  rules it is judged by. Rejected for the base's copy.
- Read the scope inside every job (a step that exits): no runner saved.
  Rejected.
- `schedule` and `workflow_run` directly on `ci.yaml`: every
  `renovate-next` completion would add a `ci` run that does nothing,
  skewing the dashboard's CI median and the run list. Rejected for a
  dispatcher.
- Carving `.github/renovate.json5` or `ci/secret-rotation.tsv` out of
  "everything" (about 4% of pull requests): #2963 names `.github/` and
  `ci/` as shared inputs. Not done.
- Narrowing `tests` per test file: too easy to get wrong without file
  access tracing. Not done; the guards keep the coarse rule honest.

## Risks and residual gaps

- A check reads a path its rule does not name and a pull request breaks
  it: caught by the next full run (push to `main` or the daily run), not
  before the merge. The guards cover the scripts' filters, CI-referenced
  scripts, repository-rooted reads in tests and PrometheusRules; a script
  that reads a file at run time under a test (as `scripts/triage.sh` reads
  `docs/runbooks/`) is covered only by the rule table, which is why
  `docs/runbooks/` and `docs/pentest/` run `tests`.
- Two pull requests that pass apart and fail together (now that branches
  need not be up to date) also show first on `main`'s full run; #2962
  handles a red `main`.
- The `scope` job adds one queued job before the scoped ones (about 15 s
  of work). Under load its wait adds to the gate time of `tests`; a
  manifest run starts 8 jobs instead of 17, which shortens every wait.
- Runs that run everything cost more than today (about 47 runner minutes
  instead of 31), because the 7 path-gated jobs then check fully: pull
  requests that touch shared inputs (6 of 47 in #2963's measurement),
  pushes to `main` and the daily run.

## Rollback

Revert the wiring pull request: `ci.yaml` and `test_ci_workflow.py` go
back to every job on every run. The revert changes `.github/`, so its own
CI runs everything. The classifier and the daily run can stay. No GitHub
setting is involved.

## Coordination

- The `scripts/pr-merge.sh` change that rebases only on a conflict (it
  edits `scripts/pr-merge.sh` and `scripts/lib/merge_lock.sh`): this work
  touches neither file nor their tests. Under the new rules its pull
  request runs everything (`scripts/lib/`). No ordering dependency; both
  merge through whichever `pr-merge.sh` is on `main`.
- Open #2949 (`scripts/ci/site-check.sh` byte-checks the portal's
  copies): the rules give `portal/internal/web/**` the `site` scope either
  way; without #2949 that runs today's checks, which pass.
- Open #2952 edits `docs/testing.md` (the render section) and
  `scripts/ci/render_apps.py`; the nightly and wiring tasks edit other
  sections of `docs/testing.md`; rebase on conflict.
- The closing task edits `.kiro/specs/gitops-delivery/requirements.md`
  Requirement 2.2; the `scripts/pr-merge.sh` change may edit 2.1
  ("strict") or 2.6 in the same file; rebase on conflict.
