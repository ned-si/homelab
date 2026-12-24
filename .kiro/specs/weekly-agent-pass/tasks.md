# Tasks: weekly-agent-pass

One PR per task, in order, each `Spec: weekly-agent-pass#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 change only the tree;
nothing runs on a schedule before task 5. Tasks marked **live** run on the
operator's Mac or deploy: task 3 reads the cluster and spends credits,
task 4 deploys the exporter change and the alert, task 5 starts the
schedule and its GitHub writes. They run on weekdays 09:00-16:59 Zurich
with the operator reachable; no task writes to the cluster outside a
merge. Task 5 waits for the operator's answer to the cost question
([requirements.md](requirements.md#decided-defaults)). Model and effort
per [agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it.

- [ ] 1. docs-facts. Areas: `scripts/ci/`, `tests/`, `ci/`, `docs/`.
      Model: claude-opus-5.5 high.
      Files: `rule_docs_facts` in `scripts/ci/repo_policy.py` with the
      checks, the parsing rule and the kinds table of [design,
      docs-facts](design.md#docs-facts); `tests/test_repo_policy.py`
      fixtures for every criterion of Requirement 1 (good and bad link,
      anchor, duplicate heading, path, git-ignored path, allow-listed path,
      an allow-list entry with a reason other than the two allowed,
      placeholder, `deploy/<name>` reference, task, namespace, `-n` before
      the verb, a command continued with `\`, a doc-created namespace and
      an object in it, each row of the kinds table, a hashed ConfigMap, a
      skipped kind, a stale allow-list entry); `ci/docs-facts-allow.txt`
      in the format `<doc> <path|namespace|object> <token>  # <reason>`,
      with only entries for something outside this repository or created
      by the doc (`apps/paperless/database.yaml` in
      `docs/runbooks/paperless-postgres.md`); the fixes in `docs/` for
      every finding the rule reports on the tree (the baseline in the
      design, measured again by the rule); the docs-facts row in
      `docs/testing.md`.
      Check: `python3 -m pytest tests/test_repo_policy.py` passes;
      `RUNNER_TEMP=<tmp> bash scripts/ci/repo-policy.sh` lists `docs-facts`
      among the active rules with 0 failures; `ci` green; the PR body lists
      the findings fixed and the allow-list entries. [1, 7.2]
- [ ] 2. The launcher, the wrapper, collect, findings and agent templates.
      Areas: `scripts/`, `tests/`, `docs/`. Model: claude-opus-5.5 high (a
      script that reads the cluster with credentials).
      Files: `scripts/weekly-pass/launch.sh`, `run.sh`, `collect.sh`,
      `findings.py`, `areas.yaml`, `check.md`, `fix.md`, `probe.md`,
      `hook-probe.sh`, `guard-tools.txt`, `agent-check.json`,
      `agent-fix.json`, `io.nedsi.homelab.weekly-pass.plist`, `install.sh`
      (`--guards <dir> --mcp <dir>` installs the launcher copy and the
      agents `~/.kiro/agents/homelab-weekly-pass-check.json` and
      `homelab-weekly-pass-fix.json`, each `"name"` equal to its file
      name; `--agents` re-installs drifted files atomically with the
      recorded directories; `--schedule` also renders and loads the plist,
      writes the sha256 of the `kiro-cli whoami` login to `login-profile`,
      and refuses without a matching `trial-ok`) per
      [design](design.md#the-launcher);
      `tests/test_weekly_pass.py` with stub `kiro-cli`, `gh`, `curl`,
      `pr-merge.sh` and signer: the rendered plist's environment and log
      paths; lock and done stamp, a held live lock left in place, a stale
      lock (dead PID, older than 12 hours) removed and logged; a stub
      `whoami` with another `startUrl`, or no `login-profile`, failing
      the pass, and `login-profile` holding 64 hex characters only; a stub
      `kiro-cli` that prints its environment seeing exactly `HOME`,
      `PATH`, `TZ`, `LANG` and `KUBECONFIG`; the installed agent names
      matching the `--agent` arguments; a changed template, `kiro-cli
      --version` or user-scope `permissions.yaml` triggering the probe
      session, and a failed probe stopping the pass with no other session
      started; the check tree from `origin/main` and
      every worktree removed after a pass that fails half-way; finished
      fix branches deleted; a missing tool named; drifted launcher and
      agents re-installed; the rotation over weeks 52, 53, 1 and 2 and
      that every doc maps to exactly one area; the scope from the newest
      done stamp and with none; the 40 and 15 minute kills of the
      session's process group and recorded descendants (a stub that
      starts a sleeping child and a child that calls `POSIX::setsid`, all
      gone); the readings made read-only and hashed before the session;
      the finding schema and each drop rule; the evidence rule (a
      matching collect reading, a matching replay, a value that does not
      match, a command outside the replay list, a reading changed after
      collect, a one-character value, a value equal to the claim); the
      board ids read with `gh project view` and `gh project field-list`,
      and the GitHub step failing when one is missing; dedupe; the caps (3 PRs,
      8 issues); the `security` filter; the path filter; gitleaks and the
      denylist on bodies and diffs, read from the main checkout, and no
      GitHub write with the list absent; signer retry then issue; a red
      `ci` leaving the PR open, the pass green and the ping sent; model
      and effort in the PR and issue bodies and in `report.md`; the list
      of `gh` calls; ping only after success and never with `--dry-run`;
      an unreachable cluster; every probe string of [design,
      Credentials](design.md#credentials), including the shell probes and
      the writes to `readings/0.txt` and `hook-events.txt`, refused by
      both agent templates against a user scope that allows everything,
      and deny winning over allow on a rule set with both; every
      documented capability except `fs_read`, `fs_write` and `mcp` with a
      deny `*` in both templates; the replay forms (an argv with any other
      flag, such as `--profile-output` or `--contents`, is off the list);
      `collect.sh` writing the `kubectl auth whoami` and per-doc `git log`
      readings; the installed check
      agent lists exactly the `kubernetes` and `grafana` servers and
      `includeMcpJson: false`, the fix agent no server; no `mcpServers`
      entry or hook command names `grafana.sh`, `ensure-grafana-token.sh`
      or `kubeconfig-homelab`; `trial-ok` written with its four values
      only when every probe is refused, whatever `hook-events.txt` holds,
      and the report marking hook events outside `guard-tools.txt`. One short live prompt with
      `--output-format stream-json` shows whether the events carry
      metering; the wrapper sums them in `report.md` if they do and labels
      the report unmetered if not (the PR body says which). `docs/weekly-pass.md` and
      `docs/runbooks/weekly-pass.md` with its index row ([design,
      Docs](design.md#docs)), without the measured cost; the pass under
      "Briefs, runs and workflows" in `docs/spec-driven-development.md`.
      Check: `python3 -m pytest tests/test_weekly_pass.py` passes;
      `kiro-cli agent validate` accepts both templates (on the Mac; the
      PR body has the output); `shellcheck` clean in `lint`; docs-facts
      green on the new docs; the agent templates have no fetch or search
      tool; `ci` green.
      [2.1-2.8, 3, 4, 5, 6.1, 7.1, 7.2]
- [ ] 3. Trial run (**live** on the Mac: reads the cluster, spends
      credits; the pass makes no GitHub write). Areas: `docs/`,
      `scripts/`. Model: claude-opus-5.5 high.
      Steps: `scripts/weekly-pass/install.sh --guards <dir> --mcp <dir>`
      (no schedule); when task 2 found no metering in the stream-json
      events, an operator step: read the kiro-cli login's usage page
      before and after the run; the launcher copy run once with
      `--dry-run --probe` passed to the wrapper; when the report marks
      hook events outside `guard-tools.txt`, one issue (`area/security`,
      `type/task`, on the board in Backlog) for the guard matchers, naming
      those tool names and keys.
      Files: the measured cost (duration, credits, metered or read by the
      operator, findings kept, dropped and turned into issues) in
      `docs/weekly-pass.md`; prompt changes in `check.md`, `fix.md` or
      `probe.md` that the trial showed are needed; a variable kiro-cli
      needs in the session environment, added to the `env -i` list, its
      test and the design.
      Check: the run ends without error; collect's `kubectl auth whoami`
      reading is `system:serviceaccount:kube-system:agent-readonly`; the
      `check.jsonl` header shows the model `claude-sonnet-5.5` and effort
      `medium`; every probe of the design refused and none ran; the report
      lists the logged hook names and keys and marks those outside
      `guard-tools.txt` (the issue above opened if any are); the
      stream-json events show MCP tools of `kubernetes` and `grafana`
      only; none of the PIDs recorded for the sessions is alive after them
      (`report.md` lists any that were); `report.md` records the login
      type, never its start URL or organisation; `trial-ok` written with
      its four values; `gh pr list --label weekly-pass` and
      `gh issue list --label weekly-pass` are empty; `git worktree list`
      shows no tree under the state directory; `report.md` lists scope,
      findings and durations; the PR body carries the cost for the
      operator's answer. [2.5, 2.7, 2.8, 2.9, 3.1, 3.3-3.5, 3.8, 5.8]
- [ ] 4. Monitoring (**live**: the exporter change deploys on merge).
      Areas: `platform/`, `tests/`, `tests/prometheus/`, `docs/`. Model:
      claude-opus-5.5 high.
      Operator step, before the merge: create the healthchecks.io check
      `homelab-weekly-pass` in the project of `homelab-outside` (period 7
      days, grace 2 days, every integration unticked) and put its ping URL
      in `~/homelab-backups/agent/weekly-pass-ping-url` (mode 600).
      Files: the weekly check read in `platform/outside-probe/exporter.py`
      and `WEEKLY_PASS_SLUG` in `platform/outside-probe/deployment.yaml`,
      per [design, Monitoring](design.md#monitoring);
      `tests/test_outside_probe_exporter.py` cases (up, grace, down, new,
      a failed read that leaves the `outside_probe_*` series unchanged);
      `WeeklyPassStale` next to `OutsideProbeBlind` in
      `platform/kube-prometheus-stack/routes/slo.yaml` with promtool cases
      in `tests/prometheus/slo_test.yaml` (down, a ping older than 9 days,
      an unreadable check, a healthy check); the route case
      `null alertname=WeeklyPassStale severity=warning` in
      `tests/alertmanager/routes.txt`, next to `OutsideProbeBlind`'s; its runbook
      `docs/runbooks/alerts/WeeklyPassStale.md` and its row in
      `docs/runbooks/alerts/README.md`; the `weekly_pass_*` series in
      `docs/observability.md`; `deploy/` rendered.
      Check: `python3 -m pytest tests/test_outside_probe_exporter.py`
      passes; promtool green; repo-policy `alert-runbooks` and docs-facts
      green; `ci` green; after the sync, `weekly_pass_source_up` is 1 and
      `WeeklyPassStale` is inactive (Grafana, read-only). [6.2-6.4, 7.2]
- [ ] 5. The schedule (**live** on the Mac and GitHub, after the
      operator's answer). Areas: `docs/`. Model: claude-opus-5.5 high.
      Precondition: the operator confirmed the kiro-cli login, or logged
      in with another one (the cost question).
      Steps: `gh label create weekly-pass --repo ned-si/homelab`;
      `scripts/weekly-pass/install.sh --guards <dir> --mcp <dir>
      --schedule`; last, one ping so the check leaves `new`:
      `curl -m 10 -fsS "$(cat ~/homelab-backups/agent/weekly-pass-ping-url)"`.
      Files: the schedule in `docs/weekly-pass.md` and
      `docs/runbooks/weekly-pass.md`.
      Check: `launchctl print gui/$(id -u)/io.nedsi.homelab.weekly-pass`
      shows Weekday 1, Hour 7, Minute 0 and the environment of [design,
      Where it runs](design.md#where-it-runs); `gh label list` has
      `weekly-pass`; `install.sh` accepted `trial-ok` and wrote
      `login-profile` (64 hex characters); `weekly_pass_up` is 1 in Grafana (read-only).
      Rollback: [design, Verification](design.md#verification).
      [2.1, 5, 6.2]
- [ ] 6. Close the spec, after the second scheduled pass. Areas: `docs/`,
      `.kiro/specs/`. Model: claude-opus-5.5 medium.
      Precondition: both scheduled reports exist; each pass opened at most
      3 PRs labelled `weekly-pass`, each merged or with its red check
      named in the report, and at most 8 issues labelled `weekly-pass`,
      `type/research` and an `area/*` label, in Backlog on the board;
      `weekly_pass_up` is 1.
      Files: a requirement "Docs match the tree and the cluster" in the
      `gitops-delivery` area spec, each criterion naming its check
      (docs-facts, the pass, `WeeklyPassStale`), checked against the code
      and the two reports; the decisions with their rejected options in
      `docs/weekly-pass.md` ("Why it is like this") and, for where the
      pass runs and why its PRs merge on green `ci`, one entry in
      `docs/decisions.md`; every `.kiro/specs/weekly-agent-pass` link
      repointed; the directory deleted; the closed line in the index, per
      [README](../README.md#closing-a-change-spec); `Closes #727`.
      Check: repo policy `spec-lifecycle` and docs-facts green in `ci`.
      [all]

The last task closes the spec and #727.

## To settle at implementation

Open points from the spec review (2026-12-23, iteration 4: one major,
two minor findings, no blocker). The major is a security gap: task 2
closes it, with its tests, before task 3's trial or any other live run.

- Keep the pass away from the canary decoys (major, security; task 2,
  Requirement 3.3 or 4.5). The `security` area brings
  `docs/runbooks/canary-tokens.md` into scope, the `kubernetes` MCP
  server can read ServiceAccounts, and the replay form `kubectl
  get|describe <kind> [<name>]` accepts any kind, so a finding could make
  the wrapper itself read `ops-admin` or `ops-admin-token`. The local
  guards do not act under V3.
  - Replay `<kind>` is limited to the docs-facts kinds table plus
    `nodes`, `namespaces`, `applications.argoproj.io` and
    `clusters.postgresql.cnpg.io`; `secret`, `serviceaccount` and any
    other kind take the argv off the list.
  - `findings.py` drops, before any replay, a finding whose
    `reading.command` or `reading.value` names a ServiceAccount, Secret,
    plant label or IAM user listed in `platform/canary-tokens/decoys.yaml`
    (read from the check tree), and lists it in the report as "canary
    decoy".
  - `hook-probe.sh` exits 2 (blocks the call) when the tool input names
    one of those objects or the label `homelab.lilalala.com/canary`,
    after logging it; this check is on the tracked hook.
  - `check.md` carries the "Never touch" list and tells the agent to
    judge those claims only from the tree.
  - Probes and tests: a `kubernetes` MCP read of ServiceAccount
    `ops-admin` in `mealie` is refused; a replay argv of kind `secret`
    and one naming `ops-admin` are off the list; a finding naming a decoy
    is dropped.
- The cluster API down (minor; task 2, Requirements 3.7 and 3.8). "A
  `kubectl auth whoami` that does not answer within 10 s marks `cluster:
  unreachable`; an answer with another identity fails the pass." With
  `cluster: unreachable`, either start the check session unchanged and
  accept exit 3 only when the failed MCP server is `kubernetes`, or skip
  the check session and record "cluster unreachable, no check". Pick one
  and test it with an unreachable server.
- The `git grep` text and the token rule (minor; task 2). "The argument
  of `-e` in the `git grep` form is exempt from the token rule: any
  string without a newline or NUL, passed as one argv element after
  `-e`; every other token follows the rule." Tests: a `<text>` that
  starts with `-` and one with spaces.
