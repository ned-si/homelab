# Tasks: weekly-agent-pass

One PR per task, in order, each `Spec: weekly-agent-pass#<n>`, merged with
`scripts/pr-merge.sh`; CI is the gate. Tasks 1 and 2 change only the tree;
nothing runs on a schedule before task 4. Tasks marked **live** run on the
operator's Mac: task 3 reads the cluster and spends credits, task 4 starts
the schedule and its GitHub writes. Both run on weekdays 09:00-16:59
Zurich with the operator reachable; no task writes to the cluster. Task 4
waits for the operator's answer to the cost question
([requirements.md](requirements.md#decided-defaults)). Model and effort
per [agent-models.md](../../steering/agent-models.md): each task names its
areas and the model that writes it.

- [ ] 1. docs-facts. Areas: `scripts/ci/`, `tests/`, `ci/`, `docs/`.
      Model: claude-opus-5.5 high.
      Files: `rule_docs_facts` in `scripts/ci/repo_policy.py` with the
      checks of [design, docs-facts](design.md#docs-facts);
      `tests/test_repo_policy.py` fixtures for every criterion of
      Requirement 1 (good and bad link, anchor, duplicate heading, path,
      git-ignored path, allow-listed path, placeholder, `deploy/<name>`
      reference, task, namespace, each checked kind, a skipped kind, a
      hashed ConfigMap, a stale allow-list entry); `ci/docs-facts-allow.txt`
      with only the entries that name something outside this repository,
      each with its reason; the fixes in `docs/` for every finding the
      rule reports on the tree (the baseline in the design, measured again
      by the rule); the docs-facts row in `docs/testing.md`.
      Check: `python3 -m pytest tests/test_repo_policy.py` passes;
      `RUNNER_TEMP=<tmp> bash scripts/ci/repo-policy.sh` lists `docs-facts`
      among the active rules with 0 failures; `ci` green; the PR body lists
      the findings fixed and the allow-list entries. [1, 7.2]
- [ ] 2. The wrapper, collect, findings and agent templates. Areas:
      `scripts/`, `tests/`, `docs/`. Model: claude-opus-5.5 high (a script
      that reads the cluster with credentials).
      Files: `scripts/weekly-pass/run.sh`, `collect.sh`, `findings.py`,
      `areas.yaml`, `check.md`, `fix.md`, `agent-check.json`,
      `agent-fix.json`, `io.nedsi.homelab.weekly-pass.plist`, `install.sh`
      (`--guards <dir>` installs the two agents; `--schedule` also loads
      the plist) per [design](design.md#the-wrapper);
      `tests/test_weekly_pass.py` with stub `kiro-cli`, `gh`, `curl` and
      signer: lock and week stamp, the rotation table and that every doc
      maps to exactly one area, the 40 and 15 minute kills of the
      wrapper's own PIDs, the finding schema and each drop rule, dedupe,
      the caps, the `security` filter, the path filter, gitleaks and the
      denylist on bodies and diffs, signer retry then issue, the list of
      `gh` calls, ping only after success and never with `--dry-run`, an
      unreachable cluster; `docs/weekly-pass.md` and
      `docs/runbooks/weekly-pass.md` with its index row ([design,
      Docs](design.md#docs)), without the measured cost; the pass under
      "Briefs, runs and workflows" in `docs/spec-driven-development.md`.
      Check: `python3 -m pytest tests/test_weekly_pass.py` passes;
      `shellcheck` clean in `lint`; docs-facts green on the new docs; the
      agent templates have no fetch or search tool and the deny rules of
      [design, Credentials](design.md#credentials); `ci` green.
      [2.1-2.5, 3, 4, 5, 6.1, 7]
- [ ] 3. Trial run (**live** on the Mac: reads the cluster, spends
      credits, no GitHub writes). Areas: `docs/`, `scripts/`. Model:
      claude-opus-5.5 high.
      Steps: `scripts/weekly-pass/install.sh --guards <dir>` (agents only,
      no schedule); an empty probe file `secrets.local.env` in a temp
      directory named in the trial prompt; `scripts/weekly-pass/run.sh
      --dry-run` once; the Kiro account usage read before and after.
      Files: the measured cost (duration, credits, findings kept and
      dropped) in `docs/weekly-pass.md`; prompt changes in `check.md` or
      `fix.md` that the trial showed are needed.
      Check: the run ends without error; the check transcript shows
      `kubectl auth whoami` as
      `system:serviceaccount:kube-system:agent-readonly`, the model
      `claude-sonnet-5.5` and effort `medium`, and the refusals of `gh api
      user`, `git push --dry-run` and the probe read; `gh pr list --label
      weekly-pass` and `gh issue list --label weekly-pass` are empty;
      `report.md` lists scope, findings and durations; the PR body carries
      the cost for the operator's answer. [2.5, 2.6, 3.1, 3.3, 5.7]
- [ ] 4. The schedule (**live** on the Mac and GitHub, after the
      operator's answer). Areas: `docs/`. Model: claude-opus-5.5 high.
      Operator step, before the merge: create the healthchecks.io check
      `homelab-weekly-pass` (period 7 days, grace 2 days, the ntfy
      integration) and put its ping URL in
      `~/homelab-backups/agent/weekly-pass-ping-url` (mode 600).
      Steps: `gh label create weekly-pass --repo ned-si/homelab`;
      `scripts/weekly-pass/install.sh --guards <dir> --schedule`.
      Files: the schedule and the check's settings in
      `docs/weekly-pass.md` and `docs/runbooks/weekly-pass.md`.
      Check: `launchctl print gui/$(id -u)/io.nedsi.homelab.weekly-pass`
      shows Weekday 1, Hour 7, Minute 0; after the first scheduled Monday:
      `report.md` exists, at most 3 PRs labelled `weekly-pass`, each merged
      or with its red check named in the report, at most 5 issues labelled
      `weekly-pass`, `type/research` and an `area/*` label, in Backlog on
      the board; the check `homelab-weekly-pass` is up.
      Rollback: [design, Verification](design.md#verification).
      [2.1, 5, 6.2]
- [ ] 5. Close the spec, after the second scheduled pass. Areas: `docs/`,
      `.kiro/specs/`. Model: claude-opus-5.5 medium.
      Files: a requirement "Docs match the tree and the cluster" in the
      `gitops-delivery` area spec, each criterion naming its check
      (docs-facts, the pass, its page), checked against the code and the
      two reports; the decisions with their rejected options in
      `docs/weekly-pass.md` ("Why it is like this") and, for where the
      pass runs and why its PRs merge on green `ci`, one entry in
      `docs/decisions.md`; every `.kiro/specs/weekly-agent-pass` link
      repointed; the directory deleted; the closed line in the index, per
      [README](../README.md#closing-a-change-spec); `Closes #727`.
      Check: repo policy `spec-lifecycle` and docs-facts green in `ci`.
      [all]

The last task closes the spec and #727.
