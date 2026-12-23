---
kind: change
status: active
created: 2026-12-23
issue: 727
---
# Requirements: weekly-agent-pass

## Introduction

The docs describe the repo and the live cluster, and nothing checks them
against either. Repo-policy `spec-lifecycle` checks spec paths and
`scripts/ci/site-check.sh` checks the links of the blog; no check reads
`docs/`. A read of the tree on 2026-12-23 found 2 broken relative links in
1,440 and 19 code paths in 1,200 that name no tracked file, some of them
false positives (git-ignored output, kubectl references such as
`deploy/sonarr`). Whether a doc's claim about live behaviour still holds,
or whether an area still runs on the right solution, cannot be checked by
code at all. Issue #727 (from `gitops-delivery` task 23) asks for a weekly
pass over docs, repo and cluster whose output is pull requests.

What is already decided:

- Deterministic first ([decisions.md](../../../docs/decisions.md#deterministic-first)):
  AI only where determinism is impossible, and a deterministic check still
  gates what merges.
- No human gates ([decisions.md](../../../docs/decisions.md#no-human-gates)):
  green CI merges.
- AI is manual for alert triage
  ([alert-triage](../alert-triage/requirements.md#introduction)): free
  hosted models train on their input, and incident data stays out of public
  places.
- Model and effort per kind of work:
  [agent-models.md](../../steering/agent-models.md).

This spec adds two layers. The first is a repo-policy rule, `docs-facts`,
that checks in `ci` what code can check: links, paths, task names,
namespaces and object names cited in the docs. The second is a weekly
agent run on the operator's Mac, started by launchd, that judges what code
cannot: claims about live behaviour and the choice of solution per area.
It reads with read-only credentials, and its only writes are docs pull
requests that merge on green `ci`, issues, and a local report.

Non-goals are under [Out of scope](#out-of-scope).

## Glossary

- **docs-facts**: the repo-policy rule of Requirement 1, in
  `scripts/ci/repo_policy.py`.
- **Doc**: a tracked Markdown file under `docs/`, or `README.md`.
- **Render**: the directory `scripts/ci/render_apps.py` writes for
  `repo_policy.py --render`: every Application in scope, Helm charts
  included.
- **Pass**: one weekly run of `scripts/weekly-pass/run.sh` on the Mac.
- **Wrapper**: `scripts/weekly-pass/run.sh`, the deterministic script that
  runs a pass. It alone touches git and GitHub.
- **Check phase**: the kiro-cli session of a pass on claude-sonnet-5.5
  medium that reads docs and readings and writes findings.
- **Fix phase**: one kiro-cli session per docs fix, on claude-opus-5.5
  medium, that edits files in a worktree.
- **Reading**: the output of one read-only command, saved by the collect
  step or quoted by the check phase with the command that produced it.
- **Finding**: one entry of `findings.json`: a doc, a line, the claim, the
  reading that contradicts it, and its kind (`docs-fix` or
  `area-concern`).
- **Run directory**: `~/.local/state/homelab-weekly-pass/<date>/` on the
  Mac (mode 700): readings, transcripts, `findings.json` and `report.md`.
  Never committed.
- **Ping URL**: the healthchecks.io ping URL of the check
  `homelab-weekly-pass`, in `~/homelab-backups/agent/weekly-pass-ping-url`
  (mode 600).

## Requirements

### Requirement 1: Docs facts are checked in CI

**User story:** As the operator, I want every fact in the docs that code can
check to be checked on every pull request, so that a rename or a deletion
cannot leave a doc pointing at nothing.

#### Acceptance criteria

1. WHEN a doc has a relative Markdown link THEN docs-facts SHALL fail
   unless the target is a tracked file or directory and, for a link to a
   tracked Markdown file with an anchor, a heading of that file has that
   GitHub anchor. (`tests/test_repo_policy.py` cases: a good link, a
   missing file, a missing anchor, a duplicate heading's `-1` anchor)
2. WHEN a doc names a repository path in inline code or a fenced code block
   (a token that starts with a top-level tracked directory and a `/`)
   THEN docs-facts SHALL fail unless the path is tracked, is a tracked
   directory, is git-ignored output (`git check-ignore`), or is listed in
   `ci/docs-facts-allow.txt` with a reason. A token with `<`, `$` or `*`
   is a placeholder and SHALL be skipped; `deploy/<name>` without a layer
   (`apps`, `platform`, `infrastructure`, `clusters`) SHALL be read as a
   kubectl reference, not a path. (test cases: tracked, missing, ignored,
   allow-listed, placeholder, kubectl reference)
3. WHEN a doc names `task <name>` in code THEN docs-facts SHALL fail unless
   `Taskfile.yml` defines the task `<name>`. (test cases: a defined task, a
   missing one, the prefix `task talos:` alone skipped)
4. WHEN a `kubectl` command in a doc's code has `-n <ns>` or
   `--namespace <ns>` THEN docs-facts SHALL fail unless `<ns>` is a
   Namespace in the render or one of `default`, `kube-system`,
   `kube-public`, `kube-node-lease`. (test cases)
5. WHEN such a command names an object of a checked kind (Deployment,
   StatefulSet, DaemonSet, CronJob, Service, PersistentVolumeClaim,
   HTTPRoute, CNPG Cluster, Argo CD Application), as `<kind>/<name>` or
   `<kind> <name>`, THEN docs-facts SHALL fail unless the render has that
   object in that namespace; a ConfigMap name matches with or without its
   Kustomize hash suffix, and other kinds (Pods, Jobs, Secrets) SHALL be
   skipped. (test cases per kind, a skipped kind, a placeholder name)
6. IF an entry of `ci/docs-facts-allow.txt` matches nothing in the docs
   THEN docs-facts SHALL fail on the stale entry. (test case)
7. docs-facts SHALL run inside `scripts/ci/repo-policy.sh`, so it gates
   every pull request and every push to `main` through the required `ci`
   check, and SHALL pass on `main` when its PR merges: the same PR fixes
   every finding it reports on the tree. (`repo-policy.sh` lists
   `docs-facts` among the active rules with 0 failures; `ci` green on the
   PR)

### Requirement 2: A bounded weekly run on the Mac

**User story:** As the operator, I want the pass to run once a week by
itself, at a known cost, without colliding with other runs.

#### Acceptance criteria

1. A launchd agent `io.nedsi.homelab.weekly-pass` SHALL start the wrapper
   on Monday at 07:00 Mac local time (Europe/Zurich). IF the Mac is asleep
   then, THEN launchd SHALL start it at the next wake, one run for any
   number of missed slots. (`launchctl print gui/<uid>/io.nedsi.homelab.weekly-pass`
   shows the calendar interval; the first scheduled run's report)
2. The wrapper SHALL take a lock in the git common directory and exit
   without work when another pass holds it or when a pass already finished
   in the same ISO week. (`tests/test_weekly_pass.py`)
3. The wrapper SHALL stop the check phase after 40 minutes and each fix
   session after 15 minutes, killing only the PIDs it started. (test with
   a stub kiro-cli that sleeps)
4. A pass SHALL cover two of the eight area specs, chosen by the ISO week
   number (all eight in four weeks), plus every doc changed on `main` since
   the previous pass's commit. (test of the rotation table)
5. The check phase SHALL run on claude-sonnet-5.5 medium and each fix
   session on claude-opus-5.5 medium
   ([agent-models.md](../../steering/agent-models.md)). (the kiro-cli
   arguments in the transcript header of the trial)
6. The cost of a pass SHALL be measured by a trial run before the schedule
   is installed, and `docs/weekly-pass.md` SHALL state it. (task 3's PR)

### Requirement 3: Read-only access

**User story:** As the operator, I want the agent to see the cluster and
never change it, so that a wrong answer costs at most a bad pull request.

#### Acceptance criteria

1. The agent sessions SHALL have `KUBECONFIG` set to the read-only
   kubeconfig (`kube-system/agent-readonly`, `view` plus nodes, no Secrets,
   no exec), the read-only Grafana and Kubernetes MCP servers, and no
   `TALOSCONFIG`, admin kubeconfig, AWS profile or Argo CD admin
   credential. (trial: `kubectl auth whoami` in the check transcript is
   `system:serviceaccount:kube-system:agent-readonly`)
2. The wrapper, not the agent, SHALL mint the read-only token with
   `scripts/agent-kubeconfig.sh readonly` when it has under 6 hours left,
   as the session-start hook does ([secrets.md](../../../docs/secrets.md#read-only-automation-access)).
   (test: the agent's environment holds no other kubeconfig path)
3. The kiro-cli agent configuration SHALL deny shell commands outside a
   read-only list, deny `gh`, `git push`, `git commit`, `talosctl`, `aws`
   and `tofu`, deny reads under `~/homelab-backups/` except through
   kubectl, deny writes outside the run directory (check phase) and the
   fix worktree's `docs/` and `README.md` (fix phase), and run the local
   guard hooks `guard-secrets` and `guard-dangerous` before every tool call
   ([spec-driven-development.md](../../../docs/spec-driven-development.md#hooks)).
   (trial: `gh api user`, `git push --dry-run` and a read of an empty probe
   file named `secrets.local.env` are refused, with the refusal in the
   transcript)
4. The agent sessions SHALL have no web access; upstream facts come only
   from the collect step's `gh api` readings (`archived`, `pushed_at`, the
   latest release's tag and date), never from free text. (the agent
   configuration has no fetch or search tool; test)
5. WHEN the cluster API does not answer the collect step THEN the pass
   SHALL skip the check of live claims and record that in the report.
   (test with an unreachable server)

### Requirement 4: Findings carry their evidence

**User story:** As the operator, I want each finding to say where the doc
is wrong and what the cluster or repo shows instead, so that I can trust or
reject it in a minute.

#### Acceptance criteria

1. Each finding SHALL name the doc and line, the claim, the reading
   (its command and the value), the kind, the proposed fix and the check
   that would have caught it (an existing or new docs-facts case, an alert,
   a test) or the reason no check can. (`scripts/weekly-pass/findings.py`
   schema, test)
2. The wrapper SHALL drop a finding whose doc or line does not exist at the
   pass's commit, whose reading is empty, or whose claim the cited line
   does not contain, and SHALL list it as dropped in the report. (test)
3. The wrapper SHALL drop a finding already open as an issue or pull
   request with the label `weekly-pass` and the same doc and claim. (test
   with a stub `gh`)
4. A finding SHALL never carry a secret value, a log line, an alert
   payload or a security weakness; findings of the `security` area go to
   the report only. (check prompt; `findings.py` rejects a `security`
   finding headed for GitHub; test)

### Requirement 5: Output is pull requests and issues

**User story:** As the operator, I want the pass to fix the docs it can fix
and to tell me where an area may be on the wrong solution, without anything
waiting for me.

#### Acceptance criteria

1. Each `docs-fix` finding SHALL become one pull request, at most 3 per
   pass, one topic each, branch `docs/weekly-pass-<date>-<n>` from
   `origin/main`, title `docs: <few words>` under 70 characters, body
   Summary / Tested / Blocked with the finding's evidence and
   `No-spec: weekly agent pass finding`, and the label `weekly-pass`.
   (the first scheduled pass's PRs; `pr-metadata` green)
2. IF a fix session's diff touches a path outside `docs/` and `README.md`
   THEN the wrapper SHALL discard it and open an issue with the finding
   instead. (test)
3. The wrapper SHALL commit signed as `nedsi <nedsi@pm.me>` and merge each
   PR with `scripts/pr-merge.sh`; `ci` is the gate. IF signing is
   unavailable (Bitwarden locked) THEN it SHALL retry every 10 minutes for
   3 hours, then open the fixes as issues with the proposed diff. (test
   with a failing signer stub)
4. Each `area-concern` finding SHALL become one issue, at most 5 per pass,
   labelled `area/<area>`, `type/research` and `weekly-pass`, added to the
   board in Backlog. (the first scheduled pass's issues on the board)
5. The pass SHALL make no other GitHub write: no merge of a PR it did not
   open, no label or setting change, no comment outside its own PRs and
   issues. (the wrapper's `gh` calls are the list in the design; test)
6. Every PR and issue body, and every fix diff, SHALL pass `gitleaks` and
   the terms of the site's local denylist (the list
   `scripts/site-denylist.sh` reads) before it is sent; a body that fails
   stays in the report. (test with a stub denylist)
7. The pass SHALL write `report.md` in the run directory: the scope, the
   findings kept and dropped, the PRs and issues, the durations and the
   credits used where kiro-cli reports them. (the first scheduled pass)

### Requirement 6: A pass that stops running is noticed

**User story:** As the operator, I want to know when the pass has not run
for more than a week, since only I can fix the Mac, its login or its
network.

#### Acceptance criteria

1. WHEN a pass ends without an error THEN the wrapper SHALL ping the Ping
   URL. (test with a stub `curl`)
2. The healthchecks.io check `homelab-weekly-pass` SHALL have a period of
   7 days, a grace of 2 days and the ntfy integration, so a missed or
   failed Monday pages by Wednesday. (the check's settings, read in the
   healthchecks.io UI; task 4)

### Requirement 7: Documented

**User story:** As someone rebuilding this homelab, I want to know what the
pass does, what it may touch and how to run, stop or remove it.

#### Acceptance criteria

1. `docs/weekly-pass.md` SHALL describe the two layers, the credentials,
   the caps, the measured cost and a "Why it is like this" section;
   `docs/runbooks/weekly-pass.md` SHALL cover installing, a manual run, a
   dry run, reading the report, pausing and removing the launchd agent,
   and the `homelab-weekly-pass` page. (docs-facts green on both)
2. `docs/testing.md` SHALL list docs-facts among the repo-policy rules,
   and `docs/spec-driven-development.md` SHALL name the pass under
   "Briefs, runs and workflows". (docs-facts green)

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Run weekly, cost | **Proposed, awaiting the operator:** yes, Monday 07:00 Zurich, capped per run (40 min check, 15 min per fix, 3 PRs, 5 issues, 2 areas), Sonnet medium for the check and Opus medium only for the PRs it opens; the schedule is installed only after the trial's measured cost is in the task 3 PR | A pass costs credits on the operator's plan; kiro-cli 2.37.0 has no per-run budget flag, so the caps are time, scope and output |
| Layers | docs-facts in CI first, the agent only for what code cannot check | Deterministic first |
| docs-facts placement | A rule in `scripts/ci/repo_policy.py`, on every PR and push to `main` | It already has the render and the tracked list, and its result is part of `ci` ([design](design.md#docs-facts)) |
| Weekly CI run of docs-facts | None | It reads only the tree; an unchanged tree gives the last push's result |
| Where the pass runs | The Mac, launchd, `kiro-cli` headless | No model API key in CI and no write path from the cluster to GitHub ([design](design.md#where-it-runs)) |
| Credentials | Read-only kubeconfig, read-only Grafana, no Talos or AWS; git and GitHub only in the wrapper | The agent sees the cluster and cannot change it |
| Merge | Docs PRs merge on green `ci` with `scripts/pr-merge.sh` | No human gates; an approval queue only ages |
| Area concerns | Issues `type/research`, never PRs | Changing a solution is the operator's call and needs a spec |
| Report | Run directory under `~/.local/state/homelab-weekly-pass/` | Local, never committed |
| Upstream facts | `gh api` fields only, no web browsing | Free text from the web is untrusted input to an agent with a shell |

## Out of scope

- An agent in CI or in the cluster ([design](design.md#where-it-runs)).
- Fixes to code, manifests or CI from the pass: those are issues for a
  normal run.
- Checking the blog under `site/`: `site-check.sh` already does.
- Checking spec files: `spec-lifecycle` covers their paths; their content
  is reviewed when they close.
- External links in the docs: a network check that fails on someone
  else's outage.
- A second macOS user for the pass ([design](design.md#credentials)).
- Creating the healthchecks.io check through an API: a person creates it
  once in the UI, like the Alertmanager heartbeat; #715 may take it over.
