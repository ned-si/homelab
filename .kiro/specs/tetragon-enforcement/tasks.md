# Tasks: tetragon-enforcement

One PR per task, in this order, each `Spec: tetragon-enforcement#<n>`,
merged with `scripts/pr-merge.sh` from an up-to-date worktree; CI is the
gate. Rebase before each merge; other runs deploy at the same time, and
their work is never reverted here. Tasks 1 to 4 change no running
enforcement and land before any enforcing policy exists. Tasks marked
**live** load or flip an enforcing policy: they merge only on weekdays
08:00-21:00Z, one at a time, each followed by the 30-minute watch of
[design, The flip and the watch](design.md#the-flip-and-the-watch) before
the next one. A watch that fails because of the task: `scripts/tetragon-observe.sh`
at once, the cause in the PR. When the window ends, the rest waits for the
next weekday with the same rules. Requirement numbers in brackets.

- [ ] 1. `docs(specs): tetragon-enforcement open questions answered`:
      the five open questions of [design.md](design.md#open-questions-answered-in-task-1)
      answered in place, read-only (the v1.8.0 docs and code, `tetra probe`
      and `tetra tracingpolicy list` in one agent per node, `talosctl read
      /proc/config.gz`, `/sys/kernel/security/lsm`, the agent logs), and
      the design adjusted where an answer changes it (the override option,
      the namespace key, the `tetra` syntax). If `Override` cannot attach:
      a `deferred` issue for the module-load policy, which leaves tasks 5
      and 6 with the user-namespace policy only. [1.4, 2.1, 3.1, 6.1]
- [ ] 2. `feat(security): RuntimeBlocked alert for Tetragon blocks`: two
      `RuntimeBlocked` rules in
      `platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`
      (`homelab-block-userns` T1611, `homelab-block-module-load`
      T1547.006; both `severity: critical`, `category: security`,
      `action: human`); the inhibit rule in
      `platform/kube-prometheus-stack/values.yaml`; promtool cases in
      `tests/prometheus/tetragon_test.yaml` (each policy fires with its
      labels, a new series fires on its first sample, a vendored-policy
      event alone does not fire it); `tests/alertmanager/runtime-blocked.json`
      (only `RuntimeBlocked` left uninhibited); the `routes.txt` line;
      `docs/runbooks/alerts/RuntimeBlocked.md` (read the mode on the node,
      who and what was blocked, what to do); the "was it blocked" step in
      the RuntimeEscapeToHost and RuntimeKernelModuleLoad runbooks; the
      PAGE row of `docs/sre.md`. Check: `ci` green; after the sync, both
      rules loaded (`/api/v1/rules`) and nothing firing. [3]
- [ ] 3. `feat(security): one-command Tetragon rollback to monitor`:
      `scripts/tetragon-observe.sh` ([design, Rollback](design.md#rollback)),
      `tests/bash/test_tetragon_observe.sh` (`--status`, `--dry-run`, one
      policy, all policies, non-zero exit when a node still enforces, the
      signing failure message), `docs/runbooks/tetragon-enforcement.md`
      (the gate queries, the flip, the watch table, the rollback, the
      revert) linked from `docs/observability.md`. Check: `ci` green;
      `--status` against the live cluster prints the four agents and
      "no enforcing policy" (none exists yet). [6]
- [ ] 4. `test(security): check every enforcing TracingPolicy`: the checks
      of [design, The CI check](design.md#the-ci-check) in
      `tests/test_security_controls.py`, replacing
      `test_tracing_policies_observe_only`, with unit tests on broken
      fixtures for each failure message; `platform/tetragon/enforce/exceptions.yaml`
      with its header (the host processes and why they are not exceptions)
      and no policy yet; the `SOURCE` and kustomization comments. Check:
      `ci` green; the fixtures fail with the expected messages. [1.2, 2.3,
      7]
- [ ] 5. **live** `feat(security): Tetragon enforcing policies in monitor mode`:
      `platform/tetragon/enforce/block-userns.yaml` (`Sigkill`) and
      `block-module-load.yaml` (`Override`, `argError: -1`), both
      `policy-mode: monitor`, with the baseline exceptions in
      `exceptions.yaml` (reasons as in [design, Exceptions](design.md#exceptions)),
      `page: human`; `controls.yaml` entries; the kustomization; `task
      render`; `docs/observability.md` (Runtime: the two policies and
      their mode). Check: the watch passes; each of the four agents lists
      both policies `enabled` in `monitor` mode; `scripts/tetragon-observe.sh`
      run once (setting `monitor` on policies already in `monitor`, a
      rehearsal of the runtime step) reports `monitor` on every node and
      opens no PR when git already says `monitor`. Then at least one night
      before task 6. [1.1, 1.5, 2.1, 2.2, 2.4, 4.1, 9.1]
- [ ] 6. **live** `feat(security): Tetragon blocks kernel module loads`:
      `homelab-block-module-load` `policy-mode: enforce` (**Override**)
      and its `deploy/` file; `docs/observability.md` and
      `docs/threat-model.md` say it blocks. The PR body has the gate values
      ([design, The gate](design.md#the-gate-before-each-flip)) and the
      pre-merge lists. Check: each agent lists the policy in `enforce`
      mode; the watch passes, result in a PR comment. [1.1, 4.2, 4.3, 5,
      9.1]
- [ ] 7. **live** `feat(security): Tetragon kills unprivileged user namespaces`:
      `homelab-block-userns` `policy-mode: enforce` (**Sigkill**) and its
      `deploy/` file, after task 6's passed watch; the same docs, gate and
      checks as task 6. [1.1, 4.2, 4.3, 5, 9.1]
- [ ] 8. `feat(dashboard): runtime blocks on the Security card and radar`:
      after task 6, for the policies that enforce at that point: the
      Tetragon reason in `techradar/entries.yaml` without "nothing is
      blocked yet" and naming what is blocked, `apps/website/techradar/`
      regenerated; in the dashboard, "Runtime detections" without
      `RuntimeBlocked` and the new signal `runtime_blocked` (EN "Runtime
      attempts blocked", FR "Tentatives bloquées à l'exécution") in
      `shown.go`, `i18n.go`, the golden files and the test snapshots
      ([design, Public pages](design.md#public-pages)). Check: `ci` green
      (dashboard and radar tests); after the image bumps, neither page
      contains "observe mode" and the radar does not say "nothing is
      blocked". [8]
- [ ] 9. Tick this file with the PR numbers, `status: done`, `closed:`,
      close #2022, move the spec to the done table of
      [the index](../README.md). [all]
