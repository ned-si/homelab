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
1,440 and 19 code paths in 1,200 that name no tracked file, most of them
false positives (git-ignored output, kubectl references such as
`deploy/sonarr`, a file a runbook asks you to create). Whether a doc's
claim about live behaviour still holds, or whether an area still runs on
the right solution, cannot be checked by code at all. Issue #727 (from
`gitops-delivery` task 23) asks for a weekly pass over docs, repo and
cluster whose output is pull requests.

What is already decided:

- Deterministic first ([decisions.md](../../../docs/decisions.md#deterministic-first)):
  AI only where determinism is impossible, and a deterministic check still
  gates what merges.
- No human gates ([decisions.md](../../../docs/decisions.md#no-human-gates)):
  green CI merges.
- One paging path ([decisions.md](../../../docs/decisions.md#one-paging-path-alertmanager)):
  only Alertmanager pages; a healthchecks.io check other than the
  heartbeat has no integration.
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
requests that merge on green `ci` after the wrapper has replayed their
evidence, issues, and a local report.

Non-goals are under [Out of scope](#out-of-scope).

## Glossary

- **docs-facts**: the repo-policy rule of Requirement 1, in
  `scripts/ci/repo_policy.py`.
- **Doc**: a tracked Markdown file under `docs/`, or `README.md`.
- **Render**: the directory `scripts/ci/render_apps.py` writes for
  `repo_policy.py --render`: every Application in scope, Helm charts
  included.
- **State directory**: `~/.local/state/homelab-weekly-pass/` on the Mac
  (mode 700): the run directories, the done stamps, the trial result and
  `launchd.log`. Never committed.
- **Week id**: the ISO year and week of the pass's start, `<GGGG>-W<VV>`.
- **Run directory**: `<state directory>/<week id>/`: the check tree
  `tree/`, the fix trees `fix-<n>/`, readings, transcripts,
  `hook-events.txt`, `findings.json` and `report.md`.
- **Done stamp**: the file `<state directory>/done/<week id>`, holding the
  `origin/main` SHA the pass read.
- **Launcher**: `scripts/weekly-pass/launch.sh`, copied by `install.sh` to
  `~/.local/share/homelab-weekly-pass/launch.sh`; the copy is what launchd
  runs.
- **Wrapper**: `scripts/weekly-pass/run.sh` of the check tree, the
  deterministic script that runs a pass. It alone touches git and GitHub.
- **Pass**: one run of the launcher and the wrapper.
- **Check phase**: the kiro-cli session of a pass on claude-sonnet-5.5
  medium that reads docs and readings and writes findings.
- **Fix phase**: one kiro-cli session per docs fix, on claude-opus-5.5
  medium, that edits files in a fix tree.
- **Reading**: the output of one read-only command, saved by the collect
  step as `readings/<n>.txt`, or quoted by the check phase with the command
  that produced it.
- **Finding**: one entry of `findings.json`: a doc, a line, the claim, the
  reading that contradicts it, and its kind (`docs-fix` or
  `area-concern`).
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
   `ci/docs-facts-allow.txt` as `<doc> path <token>  # <reason>` with the
   reason "outside this repository" or "created by this doc". A token with
   `<`, `$` or `*` is a placeholder and SHALL be skipped; `deploy/<name>`
   without a layer (`apps`, `platform`, `infrastructure`, `clusters`)
   SHALL be read as a kubectl reference, not a path. (test cases: tracked,
   missing, ignored, allow-listed, placeholder, kubectl reference, an
   entry with any other reason fails)
3. WHEN a doc names `task <name>` in code THEN docs-facts SHALL fail unless
   `Taskfile.yml` defines the task `<name>`. (test cases: a defined task, a
   missing one, the prefix `task talos:` alone skipped)
4. WHEN a `kubectl` command in a doc's code has `-n <ns>`,
   `--namespace <ns>` or `--namespace=<ns>` anywhere in it, after joining
   lines that end in `\`, THEN docs-facts SHALL fail unless `<ns>` is a
   Namespace in the render, one of `default`, `kube-system`, `kube-public`,
   `kube-node-lease`, or a namespace the same doc creates
   (`kubectl create ns|namespace <ns>`, or a `kind: Namespace` named `<ns>`
   in one of its code blocks); objects in a namespace the doc creates
   SHALL be skipped. (test cases: rendered, missing, `-n` before the verb,
   a continued command, a doc-created namespace)
5. WHEN such a command names an object of a kind in the table of
   [design, docs-facts](design.md#docs-facts), as `<kind>/<name>` or
   `<kind> <name>`, THEN docs-facts SHALL fail unless the render has that
   object in that namespace; a ConfigMap name matches with or without its
   Kustomize hash suffix, and kinds outside the table (Pods, Jobs,
   Secrets) SHALL be skipped. (test cases per row of the table, a hashed
   ConfigMap, a skipped kind, a placeholder name)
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
itself, at a known cost, from the code on `main`, without colliding with
other runs.

#### Acceptance criteria

1. A launchd agent `io.nedsi.homelab.weekly-pass` SHALL start the
   launcher on Monday at 07:00 Mac local time (Europe/Zurich). IF the Mac
   is asleep then, THEN launchd SHALL start it at the next wake, one run
   for any number of missed slots. The plist SHALL set `PATH`
   (`/usr/local/bin`, `/opt/homebrew/bin`, `~/.local/bin`, then the system
   directories), `SSH_AUTH_SOCK` (the Bitwarden agent socket),
   `npm_config_registry` and `TZ=Europe/Zurich`, and send its output to
   `<state directory>/launchd.log`. (`launchctl print gui/<uid>/io.nedsi.homelab.weekly-pass`
   shows the calendar interval and the environment; test of the rendered
   plist)
2. The launcher SHALL take a lock in the git common directory holding its
   PID and start time, exit without work when a live pass holds it or
   when the done stamp of the current week id exists, remove and log a
   lock whose PID is dead and that is older than 12 hours, release only a
   lock it took, fetch `origin`, create the check tree as a
   detached worktree of `origin/main` under the run directory, and run that
   tree's wrapper, so a pass always runs the wrapper of `origin/main`.
   (`tests/test_weekly_pass.py`: a held live lock is left in place, a
   stale one is removed)
3. WHEN the wrapper ends, for any reason, THEN the launcher and the
   wrapper SHALL remove every worktree they created
   (`git worktree remove --force`) and delete each fix branch whose PR
   merged or whose finding became an issue, and SHALL release the lock.
   (test: `git worktree list` after a pass that fails half-way)
4. The wrapper SHALL fail, naming the missing tool, before any other step
   when one of `kiro-cli`, `gh`, `gitleaks`, `kubectl`, `ssh-keygen`,
   `python3` or `/usr/bin/perl` is not on `PATH`. Without `--dry-run`, it
   SHALL also fail when the sha256 of the current login (`accountType`,
   `startUrl`, `email` and the profile ARN of `kiro-cli whoami -f json`)
   differs from the one `install.sh --schedule` wrote to
   `<state directory>/login-profile`, or none was written; the file SHALL
   hold the hash only, never a value. (tests: a stub `whoami` with
   another `startUrl` fails the pass; the file holds 64 hex characters
   only)
5. The wrapper SHALL start each kiro-cli session in its own process group
   (`perl -e 'setpgrp; exec @ARGV'`), record the session's descendants
   while it runs, and stop the check phase after 40 minutes and each fix
   session after 15 minutes with `TERM` to that group and to every
   recorded descendant, then `KILL` after 10 seconds; WHEN a session ends
   by itself THEN the wrapper SHALL do the same to recorded descendants
   still alive and list them in the report, so no process the session
   started (MCP servers and their children) outlives it. (test with a stub
   kiro-cli that starts a sleeping child and a child that calls
   `POSIX::setsid`: all are gone; trial: no recorded PID alive after the
   check session)
6. A pass SHALL cover two of the eight area specs, chosen by the index
   `((days since Monday 2026-12-21) / 7) mod 4` (all eight in any four
   consecutive weeks, across year ends), plus every doc changed on `main`
   between the SHA of the newest done stamp and `origin/main`; with no done
   stamp, only the two areas. (test of the rotation over weeks 52, 53, 1
   and 2)
7. The check phase SHALL run on claude-sonnet-5.5 medium and each fix
   session on claude-opus-5.5 medium
   ([agent-models.md](../../steering/agent-models.md)). (the kiro-cli
   arguments in the transcript header of the trial)
8. WHEN the wrapper starts THEN it SHALL compare the installed launcher
   and the agents `~/.kiro/agents/homelab-weekly-pass-check.json` and
   `homelab-weekly-pass-fix.json` with what the check tree's templates
   render to and re-install the ones that differ, replacing each file
   atomically. IF the installed agent files, the `kiro-cli --version`
   output or the sha256 of `~/.kiro/settings/permissions.yaml` then
   differ from the values in `trial-ok` THEN it SHALL run the probe
   session of 3.5 before any other session, write a new `trial-ok` when
   every probe is refused, and otherwise fail the pass with "new trial
   failed" in the report and no other session started. (tests: a drifted
   launcher and agent re-installed; the installed `name` values match the
   `--agent` arguments; a changed template, version or user scope
   triggers the probe session; a failed probe stops the pass)
9. The cost of a pass SHALL be measured by a trial run before the schedule
   is installed, and `docs/weekly-pass.md` SHALL state it. (task 3's PR)

### Requirement 3: Read-only access

**User story:** As the operator, I want the agent to see the cluster and
never change it, so that a wrong answer costs at most a bad pull request.

#### Acceptance criteria

1. The agent sessions SHALL have `KUBECONFIG` set to the read-only
   kubeconfig (`kube-system/agent-readonly`, `view` plus nodes, no Secrets,
   no exec), and no other variable than `HOME`, `PATH`, `TZ`, `LANG` and
   `KUBECONFIG` in their environment (`env -i`), so no `TALOSCONFIG`,
   admin kubeconfig, AWS profile, Argo CD credential or `SSH_AUTH_SOCK`;
   `collect.sh` SHALL run in the same environment; their working
   directories SHALL be under the state directory, outside the main
   checkout. (test: a stub `kiro-cli` sees exactly those five variable
   names; trial: collect's `kubectl auth whoami` reading is
   `system:serviceaccount:kube-system:agent-readonly`)
2. The wrapper, not the agent, SHALL mint the read-only kubeconfig with
   `scripts/agent-kubeconfig.sh readonly` when it has under 6 hours left,
   as the session-start hook does ([secrets.md](../../../docs/secrets.md#read-only-automation-access)),
   and SHALL run `ensure-grafana-token.sh` for the Grafana Viewer token,
   both before any session starts; no agent configuration, MCP server or
   hook SHALL run either script. (test: the agent's environment holds no
   other kubeconfig path, and no `mcpServers` entry or hook command names
   `grafana.sh`, `ensure-grafana-token.sh` or `kubeconfig-homelab`)
3. The kiro-cli agent configurations SHALL be the primary bound
   ([design, Credentials](design.md#credentials)): no shell in either
   agent; file reads only through the read tool and only under the run
   directory, credential file names refused there too; writes only to
   `<run-dir>/findings.json` (check phase) or the fix tree's `docs/` and
   `README.md` (fix phase); MCP tools only of `kubernetes` and `grafana`
   (check phase) and none (fix phase). Every capability SHALL have a
   catch-all deny that excludes exactly the allowed patterns, or none, so
   a user-scope allow cannot widen the bound and no call waits for a
   prompt under `--no-interactive`. (test: each probe of the design,
   including a write to `<run-dir>/readings/0.txt`, is refused by both
   installed agents against a user scope that allows everything; every
   documented capability except `fs_read`, `fs_write` and `mcp` has a
   deny `*` in both; `kiro-cli agent validate` accepts both)
4. The local guard hooks `guard-secrets` and `guard-dangerous`
   ([spec-driven-development.md](../../../docs/spec-driven-development.md#hooks))
   SHALL run before every tool call as a second layer, next to the tracked
   hook `scripts/weekly-pass/hook-probe.sh`, which logs each tool name and
   the sorted keys of its input to `hook-events.txt`. (trial: the report
   lists the logged tool names and keys and marks those outside
   `scripts/weekly-pass/guard-tools.txt`)
5. `run.sh --dry-run --probe`, and the trial gate of 2.8, SHALL run one
   extra session of the check agent with `scripts/weekly-pass/probe.md`,
   which asks for each probe of the design against a probe directory
   holding empty files named like the credentials, and SHALL fail when
   the stream-json output shows any probe ran. WHEN every probe was
   refused THEN it SHALL write `<state directory>/trial-ok` with the
   sha256 of both installed agent files, the `kiro-cli --version` output
   and the sha256 of `~/.kiro/settings/permissions.yaml`;
   `install.sh --schedule` SHALL refuse to load the plist when that file
   is absent or any of its values differs from the current one. (test;
   trial)
6. The agent sessions SHALL have no web access; upstream facts come only
   from the collect step's `gh api` readings (`archived`, `pushed_at`, the
   latest release's tag and date), never from free text. (the agent
   configuration has no fetch or search tool; test)
7. WHEN the cluster API does not answer the collect step THEN the pass
   SHALL skip the check of live claims and record that in the report.
   (test with an unreachable server)
8. The check agent SHALL declare its own MCP servers, exactly `kubernetes`
   (`kubernetes-mcp-server` with the read-only `kubernetes.toml`) and
   `grafana` (`mcp-grafana --disable-write` with the Viewer token file),
   the fix agent none, and both SHALL set `includeMcpJson` to `false`, so
   neither the global nor a workspace `mcp.json` loads. The check session
   SHALL run with `--require-mcp-startup`, so a server that fails to start
   fails the pass. (test: the installed check agent lists exactly those
   two servers and the fix agent none; trial: the stream-json events show
   MCP tools of those two servers only)

### Requirement 4: Findings carry their evidence

**User story:** As the operator, I want each finding to say where the doc
is wrong and what the cluster or repo shows instead, and nothing to merge
on a reading the wrapper has not seen itself.

#### Acceptance criteria

1. Each finding SHALL name the doc and line, the claim, the reading
   (its command and the value), the kind, the proposed fix and the check
   that would have caught it (an existing or new docs-facts case, an alert,
   a test) or the reason no check can. (`scripts/weekly-pass/findings.py`
   schema, test)
2. The wrapper SHALL drop a finding whose doc or line does not exist at the
   pass's commit, whose reading is empty, or whose claim the cited line
   does not contain, and SHALL list it as dropped in the report. (test)
3. The wrapper SHALL keep a `docs-fix` finding for a pull request only
   WHEN its reading names a collect reading `readings/<n>.txt` whose
   sha256 still matches the record the wrapper wrote before the session
   and that contains the reading's value, or its command is on the replay
   list of [design, Check phase](design.md#check-phase) and the wrapper's
   own replay of it contains the value. "Contains" SHALL mean that the
   value is a whole trimmed line of the reading or a substring of at
   least 12 characters, and that it differs from the claim. Any other
   `docs-fix` finding SHALL become an issue (Requirement 5.4's labels)
   or, for the `security` area, stay in the report, and the report SHALL
   list it. (test cases: a matching collect reading, a matching replay, a
   value that does not match, a command outside the list, a reading
   changed after collect, a one-character value, a value equal to the
   claim)
4. The wrapper SHALL drop a finding already open as an issue or pull
   request with the label `weekly-pass` and the same doc and claim. (test
   with a stub `gh`)
5. A finding SHALL never carry a secret value, a log line, an alert
   payload or a security weakness; findings of the `security` area go to
   the report only. (check prompt; `findings.py` rejects a `security`
   finding headed for GitHub; test)

### Requirement 5: Output is pull requests and issues

**User story:** As the operator, I want the pass to fix the docs it can fix
and to tell me where an area may be on the wrong solution, without anything
waiting for me.

#### Acceptance criteria

1. Each kept `docs-fix` finding SHALL become one pull request, at most 3
   per pass, one topic each, branch `docs/weekly-pass-<date>-<n>` from
   `origin/main`, title `docs: <few words>` under 70 characters, body
   Summary / Tested / Blocked with the finding's evidence, the model and
   effort that wrote it and `No-spec: weekly agent pass finding`, and the
   label `weekly-pass`. (test of the body; `pr-metadata` green on the
   first scheduled pass's PRs)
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
   board in Backlog. A `docs-fix` finding that becomes an issue (5.2, 5.3,
   4.3) SHALL count against the cap of 3 of 5.1, so a pass opens at most 3
   PRs and 8 issues. (test of the caps)
5. The pass SHALL make no other GitHub write: no merge of a PR it did not
   open, no label or setting change, no comment outside its own PRs and
   issues. (the wrapper's `gh` calls are the list in the design; test)
6. Every PR and issue body, and every fix diff, SHALL pass `gitleaks` and
   the terms of the denylist that `scripts/site-denylist.sh` reads, taken
   from the main checkout's `site/` (the git common directory's parent),
   before it is sent; a body that fails stays in the report. IF that list
   is missing or holds no term THEN the pass SHALL make no GitHub write and
   the report SHALL say why. (tests with a stub list, a hit and the list
   absent)
7. IF `ci` of a pass PR stays red after `scripts/pr-merge.sh` THEN the PR
   SHALL stay open with auto-merge on, the report SHALL name the red check,
   and the pass SHALL still end without error and ping; the next pass's
   dedupe (4.4) skips that finding. (test with a stub `pr-merge.sh` that
   refuses)
8. The pass SHALL write `report.md` in the run directory: the scope, the
   findings kept, dropped and turned into issues, each PR and issue with
   the model and effort that wrote it, the durations and the credits used
   where the stream-json events carry them, or else the duration and
   turns per session labelled unmetered. (test; the first scheduled pass)

### Requirement 6: A pass that stops running is noticed

**User story:** As the operator, I want to see when the pass has not run
for more than a week, since only I can fix the Mac, its login or its
network, without being paged for something that can wait.

#### Acceptance criteria

1. WHEN a pass ends without an error THEN the wrapper SHALL ping the Ping
   URL, never with `--dry-run`. (test with a stub `curl`)
2. The healthchecks.io check `homelab-weekly-pass` SHALL be in the project
   of `homelab-outside`, with a period of 7 days, a grace of 2 days and no
   integration, and SHALL be pinged once when the schedule is installed,
   so it leaves `new` and a first pass that never runs is noticed. (the
   check's settings, read in the healthchecks.io UI, task 4;
   `weekly_pass_up` is 1 after task 5)
3. `outside-probe-exporter` SHALL read that check with its existing
   read-only key and export `weekly_pass_source_up`, `weekly_pass_up` and
   `weekly_pass_last_ping_timestamp_seconds`; a failed read of it SHALL
   not change the `outside_probe_*` series. (`tests/test_outside_probe_exporter.py`)
4. The alert `WeeklyPassStale` (`severity: warning`, `action: review`)
   SHALL fire after an hour in which the check is down, its last ping is
   older than 9 days, or the exporter cannot read it, and SHALL have the
   runbook `docs/runbooks/alerts/WeeklyPassStale.md`. (promtool cases in
   `tests/prometheus/`; the runbook check of repo-policy)

### Requirement 7: Documented

**User story:** As someone rebuilding this homelab, I want to know what the
pass does, what it may touch and how to run, stop or remove it.

#### Acceptance criteria

1. `docs/weekly-pass.md` SHALL describe the two layers, the credentials,
   the caps, the measured cost and a "Why it is like this" section;
   `docs/runbooks/weekly-pass.md` SHALL cover installing, a manual run, a
   dry run, the probe trial, reading the report, pausing and removing the
   launchd agent, and what to do on `WeeklyPassStale`. (docs-facts green
   on both)
2. `docs/testing.md` SHALL list docs-facts among the repo-policy rules,
   `docs/observability.md` SHALL list the `weekly_pass_*` series next to
   the `outside_probe_*` ones, and `docs/spec-driven-development.md` SHALL
   name the pass under "Briefs, runs and workflows". (docs-facts green)

## Decided defaults

| Topic | Default | Reason |
| --- | --- | --- |
| Run weekly, cost | **Proposed, awaiting the operator:** yes, Monday 07:00 Zurich, capped per run (40 min check, 15 min per fix, 3 PRs, 8 issues, 2 areas), Sonnet medium for the check and Opus medium only for the PRs it opens; the schedule is installed only after the trial's measured cost is in the task 3 PR; the pass runs under the login `kiro-cli whoami` shows on the Mac, and the operator confirms that this login may be used for it, or logs in with another one before task 5 | A pass costs credits of the kiro-cli login on the Mac, which on 2026-12-23 is an IAM Identity Center login, not a personal Kiro plan; kiro-cli 2.37.0 has no per-run budget flag, so the caps are time, scope and output |
| Layers | docs-facts in CI first, the agent only for what code cannot check | Deterministic first |
| docs-facts placement | A rule in `scripts/ci/repo_policy.py`, on every PR and push to `main` | It already has the render and the tracked list, and its result is part of `ci` ([design](design.md#docs-facts)) |
| Weekly CI run of docs-facts | None | It reads only the tree; an unchanged tree gives the last push's result |
| Where the pass runs | The Mac, launchd, `kiro-cli` headless, from a worktree of `origin/main` under the state directory | No model API key in CI and no write path from the cluster to GitHub; the main checkout is never updated by agents ([design](design.md#where-it-runs)) |
| Credentials | Read-only kubeconfig, read-only Grafana, no Talos or AWS; git and GitHub only in the wrapper | The agent sees the cluster and cannot change it |
| Merge | Docs PRs merge on green `ci` with `scripts/pr-merge.sh`, only on a reading the wrapper has seen | No human gates; an approval queue only ages |
| Area concerns | Issues `type/research`, never PRs | Changing a solution is the operator's call and needs a spec |
| Missed pass | The review alert `WeeklyPassStale`, no page | A docs pass that did not run can wait days ([sre.md](../../../docs/sre.md#paging)) |
| Report | Run directory under `~/.local/state/homelab-weekly-pass/` | Local, never committed |
| Upstream facts | `gh api` fields only, no web browsing | Free text from the web is untrusted input to an agent that reads the cluster |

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
  once in the UI, like `homelab-outside`; #715 may take it over.
