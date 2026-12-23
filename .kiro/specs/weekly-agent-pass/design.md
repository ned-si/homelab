# Design: weekly-agent-pass

## Overview

Two layers, deterministic first:

1. **docs-facts**, a rule in `scripts/ci/repo_policy.py`. It reads every
   doc and fails on a link, path, task, namespace or object name that the
   tree or the render does not have. It runs in the `render` job's
   "Repository policy" step, so `ci` gates it on every pull request and
   every push to `main`.
2. **The pass**, `scripts/weekly-pass/run.sh`, started by launchd on the
   operator's Mac every Monday at 07:00. A deterministic collect step saves
   readings; a kiro-cli session on claude-sonnet-5.5 medium compares two
   areas' docs with the readings and writes findings; the wrapper validates
   them; one kiro-cli session per docs fix on claude-opus-5.5 medium edits
   files in a worktree; the wrapper commits, opens the PRs and issues,
   merges with `scripts/pr-merge.sh` and pings healthchecks.io.

Technology locked by this design: Python 3 in `repo_policy.py` (no new
dependency), bash 3.2 for the wrapper (macOS), launchd, kiro-cli headless
with the V3 engine (`kiro-cli chat --v3 --no-interactive`, 2.37.0 on the
Mac on 2026-12-23), `gh` and `gitleaks` 8.30.1 from Homebrew, and the
existing read-only credentials of
[secrets.md](../../../docs/secrets.md#read-only-automation-access).

```
launchd (Mon 07:00) -> run.sh
  lock, week stamp, scope (2 areas + docs changed since last pass)
  mint read-only token -> collect.sh -> readings/
  kiro-cli check (Sonnet medium, read-only) -> findings.json
  findings.py: schema, line and claim exist, dedupe, caps, security filter
  per docs-fix (max 3): worktree -> kiro-cli fix (Opus medium, writes docs/)
     -> path filter, gitleaks, denylist -> signed commit -> PR -> pr-merge.sh
  per area-concern (max 5): gitleaks, denylist -> issue -> board Backlog
  report.md -> ping homelab-weekly-pass
```

## docs-facts

Decision: one repo-policy rule, `docs-facts`, over `docs/**/*.md` and
`README.md`, with fixtures in `tests/test_repo_policy.py` and an allow
list `ci/docs-facts-allow.txt` (`<doc> <token>  # <reason>`, a stale entry
fails, like the other lists under `ci/`).

What it checks, per doc:

| Fact | Source in the doc | Must exist |
| --- | --- | --- |
| Relative link | `](<path>)` and `](<path>#<anchor>)` outside code | A tracked file or directory; for a tracked `.md` target with an anchor, a heading whose GitHub anchor matches (lowercase, punctuation other than `-` and `_` dropped, spaces to `-`, repeats `-1`, `-2`) |
| Repository path | A token in inline code or a fenced block that starts with a tracked top-level directory and `/` | Tracked path or directory, or git-ignored (`git check-ignore`, e.g. `talos/clusterconfig/`), or allow-listed |
| Task | `task <name>` in code | A task of `Taskfile.yml` |
| Namespace | `-n <ns>`, `--namespace <ns>`, `--namespace=<ns>` in a `kubectl` command | A rendered Namespace or `default`, `kube-system`, `kube-public`, `kube-node-lease` |
| Object | `<kind>/<name>` or `<kind> <name>` after the verb of such a command | An object of that kind, namespace and name in the render (ConfigMaps with or without their hash suffix) |

Skipped: tokens with `<`, `$` or `*` (placeholders), `deploy/<name>`
without a layer (a kubectl reference such as `deploy/sonarr`), commands
with `-A` or a label selector, comma-joined kinds, and kinds outside
Deployment, StatefulSet, DaemonSet, CronJob, Service,
PersistentVolumeClaim, HTTPRoute, CNPG Cluster and Argo CD Application:
Pods and Jobs have generated names, and Secrets are not rendered.

Baseline, read on 2026-12-23 at `c05ead24`: 192 docs, 1,440 relative links
with 2 broken (`docs/runbooks/alerts/ArgoCDAppStillProgressing.md` to
`../../storage.md`, and a `<doc>` placeholder in
`docs/spec-driven-development.md` that the placeholder rule skips),
1,200 inline-code paths with 19 that name no tracked path: git-ignored
output (`talos/clusterconfig/...`), kubectl references (`deploy/sonarr`),
paths in another repository (the drum charts data image) and real misses
(`apps/paperless/database.yaml`, `scripts/restic-targets.txt`). Task 1
measures again with the rule itself, fixes the real misses and
allow-lists only what names something outside this repository.

Reason: `repo_policy.py` already holds the tracked list and the render
(Helm charts included), and its result is part of the required `ci` check;
a new rule costs no job and no tool.

Rejected:

- A separate script and CI job: one more job in the `ci` needs list for
  the same inputs.
- lychee or markdown-link-check: links only, no paths, tasks or objects,
  and one more pinned tool.
- External links: a network check fails on someone else's outage.
- A weekly scheduled `ci` run: docs-facts reads only the tree, and an
  unchanged tree gives the result of the last push to `main`. The weekly
  part is the agent pass, which reads the live cluster.

## Where it runs

Decision: on the operator's Mac, a launchd agent
`io.nedsi.homelab.weekly-pass` (`StartCalendarInterval` Weekday 1, Hour 7,
Minute 0, Mac local time Europe/Zurich) that runs the wrapper. launchd
starts a job missed during sleep at the next wake and coalesces missed
slots into one run; a Mac that is off skips the slot, which the
healthchecks.io grace covers ([Requirement 6](requirements.md#requirement-6-a-pass-that-stops-running-is-noticed)).
The job runs without a terminal (`kiro-cli --no-interactive`), so it takes
no pseudo-terminal.

Reason: the Mac already holds the read-only credentials, the tailnet path
to the cluster API, the kiro-cli login of the operator's plan and the
signing key; nothing new is exposed.

Rejected:

- A GitHub Actions job with a hosted model: a model API key as a repository
  secret, and cluster read credentials in GitHub, against
  [Drift detection without cluster credentials in GitHub](../../../docs/decisions.md#drift-detection-without-cluster-credentials-in-github).
- An agent in the cluster: a model key and a GitHub write token in a pod,
  a write path from the cluster to GitHub.
- cron: it skips a slot missed during sleep.
- Claude Code headless (`claude -p`, also on the Mac): the model IDs of
  [agent-models.md](../../steering/agent-models.md) and the guard hooks
  are written for Kiro; one agent host to keep.

## The wrapper

`scripts/weekly-pass/run.sh [--dry-run]`, bash 3.2. Steps:

1. Lock with `mkdir` in the git common directory
   (`weekly-pass.lock`, like `pr-merge.lock`); exit 0 if held. Exit 0 if
   the run directory of the current ISO week has a `done` stamp.
2. `git fetch origin`; a worktree from `origin/main` for the check
   (read-only use), per run-conventions.
3. Scope: the two areas of the week (table below) and the docs changed
   between the commit of the last `done` pass and `origin/main`.
4. Mint: if `kubeconfig-readonly` has under 6 hours left,
   `scripts/agent-kubeconfig.sh readonly` with the operator's kubeconfig.
   This is the one step that reads the admin kubeconfig, and the agent's
   environment never names it.
5. `scripts/weekly-pass/collect.sh` (below). If the API does not answer
   within 10 s, mark `cluster: unreachable`; the check then judges only
   tree facts.
6. Check phase (below), killed after 40 minutes.
7. `scripts/weekly-pass/findings.py` validates and caps the findings.
8. Fix phase per kept `docs-fix`, then GitHub writes (below). Skipped with
   `--dry-run`.
9. `report.md`, the `done` stamp, the ping. A step that fails ends the
   pass with an error, a report and no ping.

Timeouts use a background `sleep` and `kill` of the PID the wrapper
started (macOS has no `timeout`; never `pkill`). Test seams: the commands
`kiro-cli`, `gh`, `curl` and the signer are read from `KIRO_CLI`, `GH`,
`CURL` and `SIGN_PROBE`, so `tests/test_weekly_pass.py` runs the wrapper
with stubs.

| ISO week mod 4 | Areas |
| --- | --- |
| 0 | `platform-talos`, `security` |
| 1 | `gitops-delivery`, `observability-alerting` |
| 2 | `backups-dr`, `access-identity` |
| 3 | `media-home`, `first-party-sites` |

`scripts/weekly-pass/areas.yaml` maps each area spec to its docs (globs
under `docs/`, plus `README.md` for `gitops-delivery`), its directories and
its `area/*` label (`access-identity` `area/identity`, `backups-dr`
`area/backups`, `first-party-sites` `area/website`, `gitops-delivery`
`area/delivery`, `media-home` `area/media`, `observability-alerting`
`area/observability`, `platform-talos` `area/platform`, `security`
`area/security`). A test fails when a doc maps to no area or to two, so the
rotation reaches every doc in four weeks.

Reason for the rotation: a pass over 192 docs every week costs four times
as much and finds the same drift a week earlier at best. Rejected: only
changed docs (live drift happens without a commit); all docs each week.

## Collect

`scripts/weekly-pass/collect.sh <run-dir> <areas>`: read-only commands,
each saved as `readings/<n>.txt` with the command on its first line.

- Cluster, with the read-only kubeconfig and `--request-timeout=10s`:
  `kubectl version`, `get nodes -o wide`, `get ns`,
  `get applications.argoproj.io -n argo` (sync and health),
  `get deploy,sts,ds,cronjob,pvc,httproute -A`,
  `get clusters.postgresql.cnpg.io -A`, the images of running pods.
- Metrics, with the read-only Grafana token through the Grafana API
  (`curl -m 10`, token passed as a header file, never in argv):
  `ALERTS{alertstate="firing"}`, `slo:availability:ratio_rate30d`.
- Upstream, for the area's Helm charts (`clusters/homelab/*/*.yaml`) and
  images (`deploy/`) that map to a GitHub repository (`ghcr.io/<owner>/<repo>`,
  `github.com/<owner>/<repo>`, `<owner>.github.io/<repo>`):
  `gh api repos/<owner>/<repo>` (`archived`, `pushed_at`) and
  `.../releases/latest` (`tag_name`, `published_at`). Fields only: no
  release notes, no README.

Reason: the readings are what the agent judges against, so they come from
fixed commands that a test can replay, not from the agent's choice.

## Check phase

`kiro-cli chat --v3 --no-interactive --agent homelab-weekly-pass-check
--model claude-sonnet-5.5 --effort medium --trust-workspace
--output-format stream-json "<prompt>"`, cwd the check worktree, prompt
`scripts/weekly-pass/check.md` with the scope and the run directory filled
in. The prompt asks for:

- each doc in scope, each claim about the tree or the live cluster that a
  reading or one more read-only command can confirm or refute;
- per area, whether the chosen solution still holds against the upstream
  readings and the area spec's own reasons (archived, no release for a
  year, a replacement named in the area spec's history);
- `findings.json` in the run directory, nothing else written.

Schema of a finding (`findings.py` validates it): `id`, `kind`
(`docs-fix` or `area-concern`), `area`, `doc`, `line`, `claim` (a quote
from that line), `reading` (`command`, `value`), `fix`, `check` (the check
that would have caught it: an existing or proposed docs-facts case, an
alert, a test) or `why_no_check`.

`findings.py` drops, and lists in the report: a doc or line that does not
exist at the pass's commit, a claim that line does not contain, an empty
reading, a duplicate of an open issue or PR labelled `weekly-pass` with the
same doc and claim, any finding of the `security` area (report only, so a
weakness never reaches a public issue), and everything past 3 `docs-fix`
and 5 `area-concern` findings, in the order the check wrote them.

Model: claude-sonnet-5.5 medium, "check and status reports" in
[agent-models.md](../../steering/agent-models.md); its rate multiplier is
1.3 against claude-opus-5.5's 2.0 (`kiro-cli chat --list-models`,
2026-12-23).

## Fix phase

Per kept `docs-fix`: a worktree from `origin/main` on
`docs/weekly-pass-<date>-<n>`, then `kiro-cli chat --v3 --no-interactive
--agent homelab-weekly-pass-fix --model claude-opus-5.5 --effort medium`
with `scripts/weekly-pass/fix.md` and the finding; killed after 15 minutes.
The session edits files only. The wrapper then:

1. discards the change and opens an issue instead if `git diff
   --name-only` names anything outside `docs/` and `README.md`;
2. runs `gitleaks` over the diff and the PR body, and the terms of the
   site's local denylist (the list `scripts/site-denylist.sh` reads) over
   both; a hit leaves the fix in the report only;
3. probes the signer (`ssh-keygen -Y sign` of a temp file with the
   configured `user.signingkey`); unavailable, it retries every 10 minutes
   for 3 hours, then opens the fix as an issue with the diff;
4. commits signed (`docs: <few words>`), pushes, opens the PR with
   `gh pr create`, label `weekly-pass`, body Summary (the finding and its
   reading), Tested (the reading's command and value; docs-facts runs in
   `ci`), Blocked (none), `No-spec: weekly agent pass finding`;
5. merges with `scripts/pr-merge.sh <n>`, one PR at a time.

Model: claude-opus-5.5 medium ("Docs" in agent-models.md).

Reason for merging: [No human gates](../../../docs/decisions.md#no-human-gates);
a docs PR waiting for a click only ages. `ci` gates it, docs-facts
included, and the PR body carries the reading, so a wrong fix is one
revert.

Rejected: leaving the PRs open for the operator (a human gate); letting
the agent run git and `gh` (it would need the GitHub login and the signing
key in its reach).

## Issues

Per kept `area-concern`: `gitleaks` and the denylist over the body, then
`gh issue create` with labels `area/<area>`, `type/research` and
`weekly-pass`, then `gh project item-add 1 --owner ned-si` and the status
Backlog. The body has the claim, the readings and the question; it
proposes no decision.

Reason: changing an area's solution is the operator's call and starts as
a research issue, then a spec.

The wrapper's GitHub calls are only: `gh issue list` and `gh pr list`
(label `weekly-pass`, for dedupe), `gh api` reads of public repositories
(collect), `gh pr create`, `gh issue create`, `gh project item-add`,
`gh project item-edit` (status) and `scripts/pr-merge.sh` on its own PRs.

## Credentials

The agent sessions get:

| Credential | Use |
| --- | --- |
| `KUBECONFIG=~/homelab-backups/agent/kubeconfig-readonly` | `view` plus nodes; no Secrets, exec, port-forward or writes |
| The read-only Kubernetes and Grafana MCP servers | The same wrappers as interactive sessions ([spec-driven-development.md](../../../docs/spec-driven-development.md#mcp-servers)) |

and nothing else: no `TALOSCONFIG`, no admin kubeconfig, no AWS profile,
no Argo CD token, no GitHub login, no signing key. The kiro-cli agent
configurations, tracked as templates `scripts/weekly-pass/agent-check.json`
and `agent-fix.json` and installed by `scripts/weekly-pass/install.sh
--guards <dir>` (the directory of the local guard scripts, passed at
install time because it is not tracked), set:

- permission rules: shell allowed only for `kubectl get|describe|logs|top|auth whoami|version`,
  `git log|show|grep|diff|blame`, `rg`, `grep`, `sed -n`, `head`, `wc`;
  `gh`, `git push`, `git commit`, `talosctl`, `aws`, `tofu`, `curl` denied;
  reads under `~/homelab-backups/`, `~/.ssh/`, `~/.config/gh/` and of
  `*.local.*` files denied; writes only to the run directory (check) or the
  fix worktree's `docs/` and `README.md` (fix). Deny wins over allow in
  kiro-cli V3;
- hooks: `guard-secrets` and `guard-dangerous` before every tool call, the
  same scripts as the interactive sessions;
- no web fetch or search tool.

Untrusted input: the docs, readings and cluster objects can hold text that
reads like an instruction. The rules above bound what such text can make
the agent do, and the wrapper validates every finding before it acts.

Reason: the agent sees the cluster and cannot change it, and it never
holds a credential that writes to GitHub.

Rejected:

- A second macOS user for the pass: its own Kiro login, signing key, GitHub
  login and guards to maintain, for an agent that already holds no write
  credential. Revisit if the pass ever needs one.
- A fine-grained GitHub token for the agent: the agent needs no GitHub
  access, the wrapper does the writes with the operator's login, and
  `main`'s protection (required `ci`, signatures, linear history, enforced
  for admins; read 2026-12-23) applies to it.

## Monitoring

A healthchecks.io check `homelab-weekly-pass` (period 7 days, grace 2
days, the ntfy integration like the Alertmanager heartbeat,
[observability.md](../../../docs/observability.md#heartbeat)), created
once in the UI by the operator; its ping URL in
`~/homelab-backups/agent/weekly-pass-ping-url` (mode 600). The wrapper
pings it with `curl -m 10` after a pass without error, never with
`--dry-run`.

Reason: a pass that stops running needs a person (the Mac, its login, the
tailnet), so the page is in policy ([sre.md](../../../docs/sre.md#paging)).
Rejected: a Prometheus metric (the Mac is not scraped and has no push
path); no monitoring (a silent stop for months).

## Cost

kiro-cli 2.37.0 has no per-run budget or usage flag. The caps are time
(40 minutes for the check, 15 minutes per fix, at most 3 fixes), scope (2
areas of 8) and output (3 PRs, 5 issues). Task 3 runs `run.sh --dry-run`
once and records the duration, the credits used (the account's usage
before and after, and the stream-json events where they carry usage) and
the findings, in `docs/weekly-pass.md` and the PR. The schedule (task 4)
is installed only with the operator's answer to the cost question
([Decided defaults](requirements.md#decided-defaults)).

## Docs

- `docs/weekly-pass.md`: what the two layers check, the credentials table,
  the caps, the measured cost, the rotation, "Why it is like this" (the
  decisions above with their rejected options).
- `docs/runbooks/weekly-pass.md`: install (`install.sh --guards <dir>`,
  `launchctl bootstrap gui/$(id -u) <plist>`), a manual run, a dry run,
  reading `report.md`, pausing (`launchctl bootout`), removing, and the
  `homelab-weekly-pass` page (the Mac asleep or off, kiro-cli logged out,
  the tailnet down, a failed step in `report.md`).
- `docs/testing.md`: docs-facts among the repo-policy rules.
- `docs/spec-driven-development.md`: the pass under "Briefs, runs and
  workflows".

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| docs-facts (task 1) | `tests/test_repo_policy.py`; `repo-policy.sh` lists `docs-facts`, 0 failures; `ci` green | Revert the PR |
| Wrapper and agents (task 2) | `pytest tests/test_weekly_pass.py` with stubs; `shellcheck` in `lint`; nothing runs on a schedule yet | Revert the PR |
| Trial (task 3, live on the Mac, reads the cluster) | `run.sh --dry-run` ends without error; the transcript shows `agent-readonly`, the refused `gh api user`, `git push --dry-run` and probe read; no GitHub write (`gh pr list --label weekly-pass` and `gh issue list --label weekly-pass` empty) | Nothing written outside the run directory; delete it |
| Schedule (task 4, live on the Mac and GitHub) | `launchctl print` shows the job; the first Monday's `report.md`; its PRs merged or red with a reason; its issues on the board; the check `homelab-weekly-pass` up | `launchctl bootout gui/$(id -u)/io.nedsi.homelab.weekly-pass`, delete the plist, pause the check; revert any wrong PR |
