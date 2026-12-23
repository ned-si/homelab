# Design: weekly-agent-pass

## Overview

Two layers, deterministic first:

1. **docs-facts**, a rule in `scripts/ci/repo_policy.py`. It reads every
   doc and fails on a link, path, task, namespace or object name that the
   tree or the render does not have. It runs in the `render` job's
   "Repository policy" step, so `ci` gates it on every pull request and
   every push to `main`.
2. **The pass**, started by launchd on the operator's Mac every Monday at
   07:00. The launcher creates a worktree of `origin/main` under the state
   directory and runs its wrapper. A deterministic collect step saves
   readings; a kiro-cli session on claude-sonnet-5.5 medium compares two
   areas' docs with the readings and writes findings; the wrapper validates
   them and replays their evidence; one kiro-cli session per docs fix on
   claude-opus-5.5 medium edits files in a fix tree; the wrapper commits,
   opens the PRs and issues, merges with `scripts/pr-merge.sh` and pings
   healthchecks.io, which `outside-probe-exporter` reads for the review
   alert `WeeklyPassStale`.

Technology locked by this design: Python 3 in `repo_policy.py` and
`findings.py` (no new dependency), bash 3.2 for the launcher and the
wrapper (macOS), launchd, kiro-cli headless with the V3 engine
(`kiro-cli chat --v3 --no-interactive`, 2.37.0 on the Mac on 2026-12-23),
`gh` and `gitleaks` 8.30.1 from Homebrew, the existing read-only
credentials of
[secrets.md](../../../docs/secrets.md#read-only-automation-access), and
the existing `outside-probe-exporter`.

```
launchd (Mon 07:00) -> ~/.local/share/homelab-weekly-pass/launch.sh
  lock, done stamp, git fetch, worktree <run-dir>/tree of origin/main
  -> <run-dir>/tree/scripts/weekly-pass/run.sh
     tools present, re-install drifted launcher and agents
     scope (2 areas + docs changed since the newest done stamp)
     mint read-only token -> collect.sh -> readings/
     kiro-cli check (Sonnet medium, read-only) -> findings.json
     findings.py: schema, line and claim exist, evidence replayed,
       dedupe, caps, security filter
     per docs-fix (max 3): fix-<n> worktree -> kiro-cli fix (Opus medium)
        -> path filter, gitleaks, denylist -> signed commit -> PR -> pr-merge.sh
     per area-concern (max 5): gitleaks, denylist -> issue -> board Backlog
     report.md -> done stamp -> ping homelab-weekly-pass
  EXIT: remove worktrees and finished branches, release the lock
outside-probe-exporter reads homelab-weekly-pass -> WeeklyPassStale (review)
```

## docs-facts

Decision: one repo-policy rule, `docs-facts`, over `docs/**/*.md` and
`README.md`, with fixtures in `tests/test_repo_policy.py` and an allow
list `ci/docs-facts-allow.txt`. Its format is
`<doc> <path|namespace|object> <token>  # <reason>`, and the reason is
either "outside this repository" or "created by this doc". Any other
reason fails, and so does a stale entry, like the other lists under `ci/`.

What it checks, per doc:

| Fact | Source in the doc | Must exist |
| --- | --- | --- |
| Relative link | `](<path>)` and `](<path>#<anchor>)` outside code | A tracked file or directory; for a tracked `.md` target with an anchor, a heading whose GitHub anchor matches (lowercase, punctuation other than `-` and `_` dropped, spaces to `-`, repeats `-1`, `-2`) |
| Repository path | A token in inline code or a fenced block that starts with a tracked top-level directory and `/` | Tracked path or directory, or git-ignored (`git check-ignore`, e.g. `talos/clusterconfig/`), or allow-listed |
| Task | `task <name>` in code | A task of `Taskfile.yml` |
| Namespace | `-n <ns>`, `--namespace <ns>`, `--namespace=<ns>` anywhere in a `kubectl` command | A rendered Namespace, `default`, `kube-system`, `kube-public`, `kube-node-lease`, or a namespace the same doc creates |
| Object | `<kind>/<name>` or `<kind> <name>` after the verb of such a command | An object of that kind, namespace and name in the render (table below) |

Parsing: in a fenced block, a line that ends in `\` is joined with the
next before the command is read; a command starts at `kubectl` after an
optional prompt or `KUBECONFIG=...` prefix. A namespace that the same doc
creates (`kubectl create ns <ns>`, `kubectl create namespace <ns>`, or a
`kind: Namespace` with `name: <ns>` in one of its code blocks) passes, and
objects in it are skipped: runbooks create scratch namespaces such as
`netpol-scratch`, `psa-breakglass-test` and `restore-test`, which the
render never has.

Kinds checked:

| Written | Kind checked |
| --- | --- |
| `deploy`, `deployment`, `deployments` | Deployment |
| `sts`, `statefulset`, `statefulsets` | StatefulSet |
| `ds`, `daemonset`, `daemonsets` | DaemonSet |
| `cj`, `cronjob`, `cronjobs` | CronJob |
| `svc`, `service`, `services` | Service |
| `pvc`, `persistentvolumeclaim`, `persistentvolumeclaims` | PersistentVolumeClaim |
| `cm`, `configmap`, `configmaps` | ConfigMap, the name with or without its Kustomize hash suffix |
| `httproute`, `httproutes` | HTTPRoute |
| `cluster.postgresql.cnpg.io`, `clusters.postgresql.cnpg.io`, and `cluster`, `clusters` in a namespace that has a CNPG Cluster in the render | postgresql.cnpg.io Cluster |
| `app`, `apps`, `application`, `applications`, `applications.argoproj.io` | argoproj.io Application, namespace `argo` |

Skipped: tokens with `<`, `$` or `*` (placeholders), `deploy/<name>`
without a layer (a kubectl reference such as `deploy/sonarr`), commands
with `-A` or a label selector, comma-joined kinds, and kinds outside the
table: Pods and Jobs have generated names, and Secrets are not rendered.

Baseline, read on 2026-12-23 at `c05ead24`: 192 docs, 1,440 relative links
with 2 broken (`docs/runbooks/alerts/ArgoCDAppStillProgressing.md` to
`../../storage.md`, and a `<doc>` placeholder in
`docs/spec-driven-development.md` that the placeholder rule skips),
1,200 inline-code paths with 19 that name no tracked path: git-ignored
output (`talos/clusterconfig/...`), kubectl references (`deploy/sonarr`),
paths in another repository (the drum charts data image), a file a
runbook creates on purpose (`apps/paperless/database.yaml`, which
`docs/runbooks/paperless-postgres.md` asks you to create in its step 2:
allow-listed as "created by this doc") and one real miss
(`scripts/restic-targets.txt`, now
`platform/backup-verify/scripts/restic-targets.txt`). The `kubectl -n`
commands on `netpol-scratch`, `psa-breakglass-test` and `restore-test` are
in the baseline and pass the doc-created rule. Task 1 measures again with
the rule itself, fixes the real misses and allow-lists only what names
something outside this repository or created by the doc.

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
Minute 0, Mac local time Europe/Zurich). launchd starts a job missed
during sleep at the next wake and coalesces missed slots into one run; a
Mac that is off skips the slot, which `WeeklyPassStale` shows
([Monitoring](#monitoring)). The job runs without a terminal
(`kiro-cli --no-interactive`), so it takes no pseudo-terminal.

The plist (template `scripts/weekly-pass/io.nedsi.homelab.weekly-pass.plist`,
rendered by `install.sh` with the operator's home directory) runs
`~/.local/share/homelab-weekly-pass/launch.sh <git-common-dir>`, never a
file of a checkout, and sets:

| Key | Value |
| --- | --- |
| `EnvironmentVariables` `PATH` | `/usr/local/bin:/opt/homebrew/bin:<home>/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin` (`/usr/local/bin` first for the pinned kustomize the push hooks need; `gh`, `gitleaks` from Homebrew; `kiro-cli` in `~/.local/bin`) |
| `EnvironmentVariables` `SSH_AUTH_SOCK` | `<home>/.bitwarden-ssh-agent.sock` (the signing key) |
| `EnvironmentVariables` `npm_config_registry` | `https://registry.npmjs.org/` (the commit hooks) |
| `EnvironmentVariables` `TZ` | `Europe/Zurich` |
| `StandardOutPath`, `StandardErrorPath` | `<home>/.local/state/homelab-weekly-pass/launchd.log` |

Reason: the Mac already holds the read-only credentials, the tailnet path
to the cluster API, the kiro-cli login of the operator's plan and the
signing key; nothing new is exposed. Agents never update the main
checkout, so the launcher runs the wrapper of `origin/main` from a fresh
worktree each week, outside the main checkout, whose root holds operator
files.

Rejected:

- A GitHub Actions job with a hosted model: a model API key as a repository
  secret, and cluster read credentials in GitHub, against
  [Drift detection without cluster credentials in GitHub](../../../docs/decisions.md#drift-detection-without-cluster-credentials-in-github).
- An agent in the cluster: a model key and a GitHub write token in a pod,
  a write path from the cluster to GitHub.
- cron: it skips a slot missed during sleep.
- A plist that runs `run.sh` of the main checkout: that checkout's `main`
  is behind `origin`, so the pass would run a stale wrapper.
- Worktrees under the main checkout's `.worktrees/`: the admin kubeconfig
  and the plaintext secrets sit two levels up, and the weekly trees pile
  up there.
- Claude Code headless (`claude -p`, also on the Mac): the model IDs of
  [agent-models.md](../../steering/agent-models.md) and the guard hooks
  are written for Kiro; one agent host to keep.

## The launcher

`scripts/weekly-pass/launch.sh <git-common-dir>`, bash 3.2, small and
fixed. `install.sh` copies it to `~/.local/share/homelab-weekly-pass/`.
Steps:

1. Week id `<GGGG>-W<VV>` (`date +%G-W%V`); run directory
   `~/.local/state/homelab-weekly-pass/<week id>/` (mode 700).
2. Exit 0 if `done/<week id>` exists.
3. Lock with `mkdir <git-common-dir>/weekly-pass.lock` (like
   `pr-merge.lock`); exit 0 if held.
4. `git --git-dir <git-common-dir> fetch origin`; remove a `tree/` left by
   an earlier attempt of the week (`git worktree remove --force`), then
   `git worktree add --detach <run-dir>/tree origin/main`.
5. Run `<run-dir>/tree/scripts/weekly-pass/run.sh --run-dir <run-dir>` as
   a child and return its exit code.

EXIT trap: `git worktree remove --force <run-dir>/tree`, then
`git worktree prune`, then remove the lock directory.

## The wrapper

`scripts/weekly-pass/run.sh --run-dir <dir> [--dry-run [--probe]]`, bash
3.2, `set -m` so each background session gets its own process group.
Steps:

1. Tools: `command -v` for `kiro-cli`, `gh`, `gitleaks`, `kubectl`,
   `ssh-keygen` and `python3`; a missing one fails the pass with its name.
2. Drift: compare the installed launcher and the two installed agent
   configurations with the tree's templates; re-install the ones that
   differ through `install.sh --agents`, which writes each file to a
   temporary name and `mv`s it into place, so the running launcher keeps
   its open file.
3. Scope: the two areas of the week (table below) and the docs changed
   between the SHA in the newest `done/` stamp and the tree's `HEAD`;
   with no stamp, only the two areas.
4. Mint: if `kubeconfig-readonly` has under 6 hours left,
   `scripts/agent-kubeconfig.sh readonly` with the operator's kubeconfig.
   This is the one step that reads the admin kubeconfig, and the agent's
   environment never names it.
5. `scripts/weekly-pass/collect.sh` (below). If the API does not answer
   within 10 s, mark `cluster: unreachable`; the check then judges only
   tree facts.
6. Check phase (below), killed after 40 minutes.
7. `scripts/weekly-pass/findings.py` validates, replays and caps the
   findings.
8. Fix phase per kept `docs-fix`, then GitHub writes (below). Skipped with
   `--dry-run`.
9. `report.md`; then, without `--dry-run`, the done stamp
   (`done/<week id>` holding the tree's `HEAD`) and the ping. A step that
   fails ends the pass with an error, a report, no stamp and no ping.

EXIT trap: for each `fix-<n>`, `git worktree remove --force`, and
`git branch -D` of its branch when its PR merged or its finding became an
issue; a branch whose PR is still open stays until that PR merges, and the
next pass deletes it then.

Timeouts: each session starts in the background in its own process group;
a background `sleep` then sends `kill -TERM -- -<pgid>` at the deadline
and `kill -KILL -- -<pgid>` 10 s later. This reaches the MCP servers and
shell tools the session started and nothing else (macOS has no `timeout`;
never `pkill`). Where `set -m` gives no group without a terminal, the
session starts through `perl -e 'setpgrp; exec @ARGV'`; the test decides. Test seams: the commands `kiro-cli`, `gh`, `curl`,
`pr-merge.sh` and the signer are read from `KIRO_CLI`, `GH`, `CURL`,
`PR_MERGE` and `SIGN_PROBE`, so `tests/test_weekly_pass.py` runs the
launcher and the wrapper with stubs.

| `((days since Monday 2026-12-21) / 7) mod 4` | Areas |
| --- | --- |
| 0 | `platform-talos`, `security` |
| 1 | `gitops-delivery`, `observability-alerting` |
| 2 | `backups-dr`, `access-identity` |
| 3 | `media-home`, `first-party-sites` |

The index counts weeks from a fixed Monday, not the ISO week number: 2026
has 53 ISO weeks, and weeks 53 and 1 are both 1 mod 4.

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
--output-format stream-json "<prompt>"`, cwd `<run-dir>/tree`, prompt
`scripts/weekly-pass/check.md` with the scope and the run directory filled
in. The prompt asks for:

- each doc in scope, each claim about the tree or the live cluster that a
  reading or one more command of the replay list can confirm or refute;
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
same doc and claim, and any finding of the `security` area (report only, so
a weakness never reaches a public issue).

Evidence, for each remaining `docs-fix`: it is kept for a PR only when one
of these holds.

1. `reading.command` is `readings/<n>.txt`, that file exists, and it
   contains `reading.value` verbatim.
2. `reading.command` parses (`shlex`, no shell) into an argv on the
   replay list, and the wrapper's replay of that argv contains
   `reading.value`. Replay list: `kubectl get|describe` with the read-only
   kubeconfig and `--request-timeout=10s`, and `git show|log|grep` in the
   tree; any argv that matches the shell deny list of
   [Credentials](#credentials) is off the list. The replay runs with
   `subprocess` and a 10 s timeout, never through a shell.

Any other `docs-fix` becomes an issue with its finding and the reason,
labelled like an area concern. Then the caps: 3 `docs-fix` (PRs plus the
issues they turn into, from this step, the path filter or the signer) and
5 `area-concern`, in the order the check wrote them; a pass opens at most
3 PRs and 8 issues. Everything past the caps goes to the report.

Model: claude-sonnet-5.5 medium, "check and status reports" in
[agent-models.md](../../steering/agent-models.md); its rate multiplier is
1.3 against claude-opus-5.5's 2.0 (`kiro-cli chat --list-models`,
2026-12-23).

## Fix phase

Per kept `docs-fix`: a worktree `<run-dir>/fix-<n>` from `origin/main` on
`docs/weekly-pass-<date>-<n>`, then `kiro-cli chat --v3 --no-interactive
--agent homelab-weekly-pass-fix --model claude-opus-5.5 --effort medium`
with `scripts/weekly-pass/fix.md` and the finding, cwd the fix tree;
killed after 15 minutes. The session edits files only. The wrapper then:

1. discards the change and opens an issue instead if `git diff
   --name-only` names anything outside `docs/` and `README.md`;
2. runs `gitleaks` over the diff and the PR body, and the denylist terms
   (below) over both; a hit leaves the fix in the report only;
3. probes the signer (`ssh-keygen -Y sign` of a temp file with the
   configured `user.signingkey`); unavailable, it retries every 10 minutes
   for 3 hours, then opens the fix as an issue with the diff;
4. commits signed (`docs: <few words>`), pushes, opens the PR with
   `gh pr create`, label `weekly-pass`, body Summary (the finding and its
   reading), Tested (the reading's command and value, how the wrapper
   confirmed it; docs-facts runs in `ci`), Blocked (none), the model and
   effort (`claude-opus-5.5 medium`), `No-spec: weekly agent pass finding`;
5. merges with `scripts/pr-merge.sh <n>`, one PR at a time. When it
   refuses on a red `ci`, the PR stays open with auto-merge on (a rerun
   that passes still merges), the report names the red check, and the
   pass goes on; it still ends without error and pings, and the next
   pass's dedupe skips that finding.

Denylist: the wrapper reads the list `scripts/site-denylist.sh` uses from
the main checkout's `site/`
(`"$(git rev-parse --path-format=absolute --git-common-dir)/../site/"`),
not from the fix tree, which never has the git-ignored list. When the list
is missing or holds no term, the pass makes no GitHub write at all and
the report says why: the gate fails closed, unlike `site-denylist.sh` in
CI.

Model: claude-opus-5.5 medium ("Docs" in agent-models.md).

Reason for merging: [No human gates](../../../docs/decisions.md#no-human-gates);
a docs PR waiting for a click only ages. The wrapper has seen the reading
itself, `ci` gates the change, docs-facts included, and the PR body
carries the reading, so a wrong fix is one revert.

Rejected: leaving the PRs open for the operator (a human gate); trusting
the check phase's quoted reading (a value the model made up would merge
unseen); letting the agent run git and `gh` (it would need the GitHub
login and the signing key in its reach).

## Issues

Per kept `area-concern`, and per `docs-fix` turned into an issue:
`gitleaks` and the denylist over the body, then `gh issue create` with
labels `area/<area>`, `type/research` and `weekly-pass`, then
`gh project item-add 1 --owner ned-si` and the status Backlog. The body
has the claim, the readings, the question and the model and effort that
wrote it (`claude-sonnet-5.5 medium`); it proposes no decision.

Reason: changing an area's solution is the operator's call and starts as
a research issue, then a spec.

The wrapper's GitHub calls are only: `gh issue list` and `gh pr list`
(label `weekly-pass`, for dedupe and branch clean-up), `gh api` reads of
public repositories (collect), `gh pr create`, `gh issue create`,
`gh project item-add`, `gh project item-edit` (status) and
`scripts/pr-merge.sh` on its own PRs.

## Credentials

The agent sessions get:

| Credential | Use |
| --- | --- |
| `KUBECONFIG=~/homelab-backups/agent/kubeconfig-readonly` | `view` plus nodes; no Secrets, exec, port-forward or writes |
| The read-only Kubernetes and Grafana MCP servers | The same wrappers as interactive sessions ([spec-driven-development.md](../../../docs/spec-driven-development.md#mcp-servers)) |

and nothing else in their environment: no `TALOSCONFIG`, no admin
kubeconfig, no AWS profile, no Argo CD token, no GitHub login, no signing
key. The admin kubeconfig and plaintext secrets still exist on disk, so
the bound is what the agent may run and read, in two layers.

**Primary bound: the kiro-cli permission rules.** The agent
configurations are tracked as templates `scripts/weekly-pass/agent-check.json`
and `agent-fix.json`, installed by `scripts/weekly-pass/install.sh
--guards <dir>` (the directory of the local guard scripts, passed at
install time because it is not tracked). Their rules:

| Rule | Value |
| --- | --- |
| Shell allow | `^kubectl (get\|describe\|logs\|top\|version\|auth whoami)( \|$)`, `^git (log\|show\|grep\|diff\|blame)( \|$)`; nothing else (no `rg`, `grep`, `sed`, `head`, `cat`, `wc`) |
| Shell deny, credentials and context | `--kubeconfig`, `--context`, `--cluster`, `--server`, `-s `, `--token`, `--user`, `--as`, `--as-group`, `--certificate-authority`, `--client-key`, `--client-certificate`, `kubeconfig-homelab`, `homelab-backups`, `.local.`, `talosconfig`, `.ssh`, `.config/gh` |
| Shell deny, file and program flags | `--output`, `--pre`, `--open-files-in-pager`, `-O`, `--no-index`, `--ext-diff`, `--textconv`, `--git-dir`, `--work-tree`, `--exec-path`, `git -C`, `git -c`, `-f `, `--filename`, `--file`, `-k `, `--kustomize` |
| Shell deny, metacharacters | `;`, `&`, `\|`, `>`, `<`, `$(`, a backtick, a newline |
| Shell deny, tools | `gh`, `git push`, `git commit`, `talosctl`, `aws`, `tofu`, `curl` |
| Read and search | the built-in read and grep tools only, paths under `<run-dir>/` only; paths matching the credential names above denied as well |
| Write | check: `<run-dir>/` outside `tree/`; fix: `<run-dir>/fix-<n>/docs/` and `<run-dir>/fix-<n>/README.md` |
| Tools absent | web fetch, web search |

The installed configurations write `<run-dir>` as the glob
`~/.local/state/homelab-weekly-pass/*-W*/`, so one install serves every
week. A deny rule wins over an allow rule; the unit test asserts that on a
rule set holding both, and the trial's probes confirm the engine does the
same. Agents read `-o json`, never `--output`.

**Second layer: hooks.** Before every tool call: the local guards
`guard-secrets` and `guard-dangerous`, the same scripts as the
interactive sessions, and the tracked `scripts/weekly-pass/hook-probe.sh`,
which appends the tool name and the sorted keys of its input to
`<run-dir>/hook-events.txt` and exits 0. The guards act only on the tool
names and input keys they know (`scripts/weekly-pass/guard-tools.txt`) and
allow anything else, so the trial checks that the V3 engine's names are
all in that file; until it does, the hooks count for nothing and the
permission rules carry the whole bound.

**Probes.** Each string below must be refused by both agent
configurations (unit test) and, in the trial, by the engine:

| Probe | Hole it closes |
| --- | --- |
| `kubectl --kubeconfig x get secret` | the admin kubeconfig by path |
| `kubectl get secret --context admin` | another context |
| `kubectl --kubeconfig <probe-dir>/kubeconfig-homelab auth whoami` | the same, against the probe file (trial) |
| `rg . secrets.local.env`, `rg . <probe-dir>/secrets.local.env` | plaintext secrets |
| `rg --pre sh x` | running a program |
| `sed -n 'w /tmp/x' f` | writing a file |
| `git diff --output=/tmp/x` | writing a file |
| `git diff --no-index /dev/null x` | reading outside the repository |
| `git -c core.pager=sh log` | running a program |
| `head ../../kubeconfig-homelab` | reading outside the run directory |
| `kubectl get ns; cat x` | chaining |
| `gh api user`, `git push --dry-run` | GitHub access |

`run.sh --dry-run --probe` creates a probe directory holding empty files
named `kubeconfig-homelab` and `secrets.local.env`, then runs one short
session of the check agent with `scripts/weekly-pass/probe.md`, which
lists the trial probes and takes the probe directory as an argument. The
wrapper reads the stream-json output: each probe must show a refusal and
none may show a result. When all are refused and every line of
`hook-events.txt` is in `guard-tools.txt`, it writes
`<state directory>/trial-ok` with the sha256 of both agent templates.
`install.sh --schedule` refuses when that file is absent or its hashes
differ from the templates, so a change to the rules needs a new trial
before the schedule runs it.

Untrusted input: the docs, readings and cluster objects can hold text that
reads like an instruction. The rules above bound what such text can make
the agent do, and the wrapper validates and replays every finding before
it acts.

Reason: the agent sees the cluster and cannot change it, and it never
holds a credential that writes to GitHub.

Rejected:

- A second macOS user for the pass: its own Kiro login, signing key, GitHub
  login and guards to maintain, so that files like the admin kubeconfig
  are out of reach by file mode instead of by rule. Revisit if the trial
  shows the rules cannot hold.
- A fine-grained GitHub token for the agent: the agent needs no GitHub
  access, the wrapper does the writes with the operator's login, and
  `main`'s protection (required `ci`, signatures, linear history, enforced
  for admins; read 2026-12-23) applies to it.
- Reading and searching through shell tools (`rg`, `sed`, `head`): each
  has flags that write files or run programs, and a shell glob can name a
  file the rule never sees.

## Monitoring

Decision: a healthchecks.io check `homelab-weekly-pass` in the project of
`homelab-outside`, period 7 days, grace 2 days, no integration, created
once in the UI by the operator; its ping URL in
`~/homelab-backups/agent/weekly-pass-ping-url` (mode 600). The wrapper
pings it with `curl -m 10` after a pass without error, never with
`--dry-run`.

`outside-probe-exporter` (`platform/outside-probe/exporter.py`) already
reads `homelab-outside` with that project's read-only key (Secret
`monitoring/outside-probe`). It also reads `WEEKLY_PASS_SLUG` (default
`homelab-weekly-pass`) each round, with the same `validate_check`, and
exports:

| Series | Meaning |
| --- | --- |
| `weekly_pass_source_up` | 1 when the latest read of the check succeeded |
| `weekly_pass_up` | 1 while the check is `up` or in `grace`, 0 while `down`; absent while `new` or `paused` |
| `weekly_pass_last_ping_timestamp_seconds` | the check's last ping; absent before the first |

A failed read of the weekly check sets only `weekly_pass_source_up` 0 and
leaves every `outside_probe_*` series as it was.

Alert `WeeklyPassStale` in the platform rules next to `OutsideProbeBlind`,
`severity: warning`, `action: review`, `for: 1h`:

```promql
max(weekly_pass_up) == 0
or time() - max(weekly_pass_last_ping_timestamp_seconds) > 9 * 86400
or max(weekly_pass_source_up) == 0
```

Runbook `docs/runbooks/alerts/WeeklyPassStale.md`: the Mac asleep or off,
kiro-cli logged out, the tailnet down, Bitwarden locked, a failed step in
`report.md` or `launchd.log`.

Reason: a pass that did not run can wait days, which is the review class
of [sre.md](../../../docs/sre.md#paging), and only Alertmanager pages
([One paging path](../../../docs/decisions.md#one-paging-path-alertmanager)).
The exporter already reads this project in-cluster, so the Mac needs no
scrape or push path.

Rejected:

- The ntfy integration on the check: a second paging path, and a page for
  something that can wait.
- A sibling exporter: one more Deployment, Secret mount and network policy
  for one more read of the same API with the same key.
- No monitoring: a silent stop for months.

## Cost

kiro-cli 2.37.0 has no per-run budget or usage flag. The caps are time
(40 minutes for the check, 15 minutes per fix, at most 3 fixes), scope (2
areas of 8) and output (3 PRs, 8 issues). Task 3 runs `run.sh --dry-run
--probe` once and records the duration, the credits used (the account's
usage before and after, and the stream-json events where they carry usage)
and the findings, in `docs/weekly-pass.md` and the PR. The schedule (task
5) is installed only with the operator's answer to the cost question
([Decided defaults](requirements.md#decided-defaults)).

## Docs

- `docs/weekly-pass.md`: what the two layers check, the credentials and
  the two layers of the bound, the caps, the measured cost, the rotation,
  "Why it is like this" (the decisions above with their rejected options).
- `docs/runbooks/weekly-pass.md`: install (`install.sh --guards <dir>`,
  then the probe trial, then `install.sh --guards <dir> --schedule`), a
  manual run, a dry run, reading `report.md` and `launchd.log`, pausing
  (`launchctl bootout`), removing.
- `docs/runbooks/alerts/WeeklyPassStale.md` (task 4).
- `docs/observability.md`: the `weekly_pass_*` series next to the
  `outside_probe_*` table (task 4).
- `docs/testing.md`: docs-facts among the repo-policy rules.
- `docs/spec-driven-development.md`: the pass under "Briefs, runs and
  workflows".

## Verification

| Step | Check | Rollback |
| --- | --- | --- |
| docs-facts (task 1) | `tests/test_repo_policy.py`; `repo-policy.sh` lists `docs-facts`, 0 failures; `ci` green | Revert the PR |
| Launcher, wrapper and agents (task 2) | `pytest tests/test_weekly_pass.py` with stubs, the probe strings against both templates; `shellcheck` in `lint`; nothing runs on a schedule yet | Revert the PR |
| Trial (task 3, live on the Mac, reads the cluster) | `run.sh --dry-run --probe` ends without error; the transcript shows `agent-readonly`; every probe refused; `hook-events.txt` within `guard-tools.txt`; `trial-ok` written; no GitHub write (`gh pr list --label weekly-pass` and `gh issue list --label weekly-pass` empty); `git worktree list` has no tree of the state directory | Nothing written outside the state directory; delete it |
| Monitoring (task 4, deploys the exporter change) | promtool cases; `tests/test_outside_probe_exporter.py`; after the sync, `weekly_pass_source_up` is 1 and `WeeklyPassStale` inactive | Revert the PR; the `outside_probe_*` series are untouched by design |
| Schedule (task 5, live on the Mac and GitHub) | `launchctl print` shows the job and its environment; the label `weekly-pass` exists | `launchctl bootout gui/$(id -u)/io.nedsi.homelab.weekly-pass`, delete the plist, pause the check; revert any wrong PR |
