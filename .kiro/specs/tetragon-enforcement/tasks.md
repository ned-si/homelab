# Tasks: tetragon-enforcement

One PR per task, in this order, each `Spec: tetragon-enforcement#<n>`,
merged with `scripts/pr-merge.sh` from an up-to-date worktree; CI is the
gate. Rebase before each merge; other runs deploy at the same time, and
their work is never reverted here. Tasks 1 to 5 change no running
enforcement and land before any enforcing policy exists. Tasks marked
**live** load or flip an enforcing policy: they merge only on weekdays
08:00-21:00Z, one at a time, each followed by the 30-minute watch of
[design, The flip and the watch](design.md#the-flip-and-the-watch) before
the next one. For a live task, `scripts/pr-merge.sh` starts only before
19:00Z; if GitHub has not merged by 20:15Z, stop the script by its PID and
run `gh pr merge <n> --repo ned-si/homelab --disable-auto`, and the task
waits for the next weekday. Merge, sync and watch all end by 21:00Z. A
watch that fails because of the task: `scripts/tetragon-observe.sh` at
once, the cause in the PR. The brief of each live task allows the
rollback's `kubectl exec` into the Tetragon agents, for that script only.
Requirement numbers in brackets.

- [x] 1. `docs(specs): tetragon-enforcement open questions answered`:
      the seven open questions of [design.md](design.md#open-questions-answered-in-task-1)
      answered in place, read-only (the v1.8.0 docs and code, `tetra probe`
      and `tetra tracingpolicy list` in one agent per node, `talosctl read
      /proc/config.gz`, `/sys/kernel/security/lsm`, the agent logs,
      Prometheus), and the design adjusted where an answer changes it (the
      override option, the namespace key and the CI baseline, the rollback's
      runtime command, the `cnpg.io/cluster` metric matchers). If
      `Override` cannot attach: a `deferred` issue for the module-load
      policy; task 6 then loads the user-namespace policy only, task 7 is
      dropped, and task 8 follows task 6's night. If the rollback has no
      runtime command: a `deferred` issue, and tasks 7 and 8 wait for it.
      [1.4, 2.1, 3.1, 6.1, 6.3] #2025: `Override` attaches through
      `fmod_ret`, runtime command `set-mode --domain k8s`; no `deferred`
      issue.
- [x] 2. `feat(security): RuntimeBlocked alert for Tetragon blocks`: two
      `RuntimeBlocked` rules in
      `platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`
      (`homelab-block-userns` T1611, `homelab-block-module-load`
      T1547.006; both `severity: critical`, `category: security`,
      `action: human`); the inhibit rule (`equal` with `hook`) in
      `platform/kube-prometheus-stack/values.yaml`; promtool cases in
      `tests/prometheus/tetragon_test.yaml` (each policy fires with its
      labels, a new series fires on its first sample, a vendored-policy
      event alone does not fire it); `tests/alertmanager/runtime-blocked.json`
      (only `RuntimeBlocked` left uninhibited); the `routes.txt` line;
      `docs/runbooks/alerts/RuntimeBlocked.md` (read the mode on the node,
      who and what was blocked, what to do) and its line in
      `docs/runbooks/alerts/README.md`; the "was it blocked" step in the
      RuntimeEscapeToHost and RuntimeKernelModuleLoad runbooks; the PAGE
      row of `docs/sre.md`. Check: `ci` green; after the sync, both rules
      loaded (`/api/v1/rules`) and nothing firing. [3] #2029.
- [x] 3. `test(security): check every enforcing TracingPolicy`: the checks
      of [design, The CI check](design.md#the-ci-check) in
      `tests/test_security_controls.py`, replacing
      `test_tracing_policies_observe_only`, with the hard-coded `BASELINE`
      and unit tests on broken fixtures for each failure message (one
      without the CNPG exception); `platform/tetragon/enforce/exceptions.yaml`
      with its header (the host processes and why they are not exceptions)
      and no policy yet; the `SOURCE` and kustomization comments. Check:
      `ci` green; the fixtures fail with the expected messages. [1.2, 2.3,
      7] #2028.
- [x] 4. `feat(security): one-command Tetragon rollback to monitor`:
      `scripts/tetragon-observe.sh` ([design, Rollback](design.md#rollback)),
      `tests/bash/test_tetragon_observe.sh` (`--status`, `--dry-run`, one
      policy, all policies, an `exceptions.yaml` with no policy or missing
      (exit 0), non-zero exit when a node still enforces, the signing
      failure message), `docs/runbooks/tetragon-enforcement.md` (the gate
      queries, the flip, the watch table, the timing rule, the rollback,
      the revert) linked from `docs/observability.md`. Check: `ci` green;
      `--status` against the live cluster prints the four agents and "no
      enforcing policy" (none exists yet). [6] #2031.
- [x] 5. `fix(dashboard): runtime detections leave out RuntimeBlocked`:
      `runtime_detections` in `dashboard/internal/snapshot/shown.go`
      queries `alertname=~"Runtime.+", alertname!="RuntimeBlocked"`, with
      its tests and golden files, merged before task 6 so that a would-be
      block in monitor mode counts once. Check: `ci` green (dashboard
      job). [8.4] #2030.
- [x] 6. **live** `feat(security): Tetragon enforcing policies in monitor mode`:
      `platform/tetragon/enforce/block-userns.yaml` (`Sigkill`) and
      `block-module-load.yaml` (`Override`, `argError: -1`, as sketched in
      [design, The enforcing policies](design.md#the-enforcing-policies)),
      both `policy-mode: monitor`, with the baseline exceptions and their
      `metric` matchers in `exceptions.yaml` (reasons as in
      [design, Exceptions](design.md#exceptions)), `page: human`;
      `controls.yaml` entries; the kustomization; `task render`;
      `docs/observability.md` (Runtime: the two policies and their mode).
      Merges before 21:00Z. Check: the watch passes; each of the four
      agents lists both policies `enabled` in `monitor` mode;
      `scripts/tetragon-observe.sh` run once (a rehearsal of the runtime
      step on policies already in `monitor`) reports `monitor` on every
      node and opens no PR when git already says `monitor`. [1.1, 1.5,
      2.1, 2.2, 2.4, 4.1, 6.3, 9.1] #2034.
- [x] 7. **live** `feat(security): Tetragon blocks kernel module loads`:
      `homelab-block-module-load` `policy-mode: enforce` (**Override**)
      and its `deploy/` file, no earlier than 08:00Z on the weekday after
      task 6 merged; `docs/observability.md`, `docs/threat-model.md` and
      the header comments of `clusters/homelab/platform/tetragon.yaml` and
      `platform/tetragon/values.yaml` say it blocks module loads from a
      file (`finit_module`). The PR body has the gate values
      ([design, The gate](design.md#the-gate-before-each-flip)) and the
      pre-merge lists. Check: each agent lists the policy in `enforce`
      mode; the watch passes, result in a PR comment, noting whether the
      vendored `monitor-kernel-modules` series still appears. [1.1, 4.2,
      4.3, 5, 9.1] #2045.
- [x] 8. **live** `feat(security): Tetragon kills unprivileged user namespaces`:
      `homelab-block-userns` `policy-mode: enforce` (**Sigkill**) and its
      `deploy/` file, after task 7's passed watch; the same docs, header
      comments, gate and checks as task 7. [1.1, 4.2, 4.3, 5, 9.1] #2056.
- [x] 9. `feat(dashboard): runtime blocks on the Security card and radar`:
      after the last live task that merged (task 8, or task 7 if task 8 is
      deferred, or task 8 if task 7 is dropped), naming every policy
      enforcing at that point: the Tetragon reason in
      `techradar/entries.yaml` without "nothing is blocked yet",
      `apps/website/techradar/` regenerated; the new dashboard signal
      `runtime_blocked` (EN "Runtime attempts blocked", FR "Tentatives
      bloquées à l'exécution") in `shown.go`, `i18n.go`, the golden files
      and the test snapshots ([design, Public pages](design.md#public-pages)).
      Check: `ci` green (dashboard and radar tests); after the image bumps,
      neither page contains "observe mode" and the radar does not say
      "nothing is blocked". [8] #2059.
- [ ] 10. Tick this file with the PR numbers, `status: done`, `closed:`,
      close #2022, move the spec to the done table of
      [the index](../README.md). [all]
