---
kind: change
status: active
created: 2026-12-01
issue: 2022
---
# Requirements: tetragon-enforcement

## Introduction

Tetragon has run in observe mode since 2026-10-25 (spec
[wave3-runtime-security](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-runtime-security/)): the four vendored
upstream TracingPolicies in `platform/tetragon/policies/` record events,
four alerts page on the critical techniques, and nothing is blocked. CI
fails on any enforcement action (`test_tracing_policies_observe_only` in
`tests/test_security_controls.py`).

The operator wants Tetragon to block what it can block safely (2026-11-25):
the high-confidence policies move to enforcement, each one gated on zero
hits during the observe period, with per-workload exceptions, an alert on
each block and a documented rollback. Noisy policies stay in observe mode
until they are tuned. CloudNativePG pods and the storage path (democratic-csi,
NFS) are never killed by a policy.

The decision data is the Prometheus history of
`tetragon_policy_events_total` (30 days, 2026-11-01 to 2026-12-01, about
five reboots per node in the window) and the October history in the
wave3 spec and its PRs. Two hooks have zero hits and a clear meaning; every
other hook fires on known-good actors
([design, What gets enforced](design.md#what-gets-enforced)).

This spec adds two homelab-written enforcing policies beside the vendored
ones, the exceptions file they are built from, the block alert, a
one-command rollback, the CI check, and the rollout one policy per pull
request.

## Glossary

- **Vendored policy**: one of the four upstream TracingPolicies in
  `platform/tetragon/policies/`, copied unchanged (`SOURCE`, sha256 in CI).
  They stay in observe mode and keep feeding the existing alerts.
- **Enforcing policy**: a homelab-written TracingPolicy in
  `platform/tetragon/enforce/` whose selector carries `Sigkill` or
  `Override`. It hooks one function that a vendored policy already
  observes.
- **Policy mode**: Tetragon's per-policy switch, `spec.options`
  `policy-mode`: `enforce` runs the action, `monitor` skips it and still
  emits the event. It can also be set at runtime with
  `tetra tracingpolicy set-mode`, which wins over the spec until the agent
  restarts.
- **Block**: an event of an enforcing policy. In `enforce` mode the process
  was killed (`Sigkill`) or the call failed (`Override`).
- **Exception**: a set of pods an enforcing policy does not apply to,
  written in `platform/tetragon/enforce/exceptions.yaml` with its reason
  and turned into the policy's `podSelector`.
- **Baseline exceptions**: the exceptions every enforcing policy carries:
  CloudNativePG pods, the CloudNativePG operator, the Barman Cloud plugin,
  democratic-csi, `kube-system` and `tetragon`.
- **Host process**: a process outside any pod (runc, the kubelet's
  `mount`/`mount.nfs`, udevadm, the kernel). An enforcing policy never
  applies to host processes.
- **Gate**: the zero-hit condition a policy must meet before its flip to
  `enforce` ([Requirement 4](#requirement-4-staged-rollout-and-the-gate)).
- **Watch**: the 30 minutes after a flip syncs
  ([Requirement 5](#requirement-5-one-policy-per-pull-request-watched)).
- **Weekday window**: Monday to Friday, 08:00-21:00Z.

## Requirements

### Requirement 1: Only the high-confidence hooks are enforced

**User story:** As the operator, I want Tetragon to block the techniques
that never happen legitimately here, so that an attack is stopped without
killing a workload that behaves normally.

#### Acceptance criteria

1. THE cluster SHALL enforce at most two hooks, each in its own enforcing
   policy: `create_user_ns` for a process without `CAP_SYS_ADMIN`
   (`homelab-block-userns`, `Sigkill`, T1611), and
   `security_kernel_read_file` with `READING_MODULE`, which covers kernel
   module loads from a file (`finit_module`), not `init_module`
   (`homelab-block-module-load`, `Override` returning an error, T1547.006).
2. THE vendored policies SHALL stay unchanged and in observe mode; CI
   SHALL still fail on an enforcement action in any of them.
3. THE other hooks (`security_capset`, the uid/gid-to-0 hooks,
   `security_kernel_module_request`, every `bpf-library-policy` hook,
   `loader`) SHALL stay in observe mode, each with its reason in the
   design.
4. IF the read-only checks of task 1 show that `Override` cannot attach to
   `security_kernel_read_file` on this kernel, THEN
   `homelab-block-module-load` SHALL stay in observe mode, recorded as a
   `deferred` issue with the reason; it SHALL NOT fall back to `Sigkill`.
5. EACH enforcing policy SHALL have an entry in
   `platform/tetragon/policies/controls.yaml` (MITRE ATT&CK technique,
   DE.CM-09).

### Requirement 2: Exceptions with reasons, nothing on the host

**User story:** As the operator, I want each enforcing policy to state
which workloads it never touches and why, so that a database, a volume
mount or a node agent is never killed by it.

#### Acceptance criteria

1. EVERY enforcing policy SHALL apply to pods only: a `podSelector`, no
   `hostSelector`, so no host process (runc, `mount`, `mount.nfs`,
   udevadm, the kernel) is ever killed or refused.
2. EVERY enforcing policy SHALL carry the baseline exceptions: pods
   labelled `cnpg.io/cluster` (every CloudNativePG instance, its Jobs and
   the backup-verify recovery clusters), the CloudNativePG operator, the
   Barman Cloud plugin, the democratic-csi controller and node plugin, the
   namespaces `kube-system` and `tetragon`.
3. EACH exception SHALL be written once, in
   `platform/tetragon/enforce/exceptions.yaml`, with a reason and its
   `metric` matchers (the same pods in the labels of
   `tetragon_policy_events_total`), and the policy's `podSelector` SHALL
   exclude exactly the exceptions of that file.
4. AN exception SHALL name a workload (a pod label) unless every workload
   of the namespace needs it; namespace exceptions are `kube-system` and
   `tetragon` only.
5. Adding an exception SHALL be a pull request that changes the exceptions
   file, the policy and the test together; never a manual change in the
   cluster.

### Requirement 3: An alert on each block

**User story:** As the operator, I want to know about every block, and to
be paged once when a block means an attack in progress, so that a
compromised container is handled and a wrong kill is noticed.

#### Acceptance criteria

1. WHEN an enforcing policy emits an event, THE system SHALL fire
   `RuntimeBlocked` with the policy, hook, namespace, workload, binary and
   node, `category: security` and the policy's `mitre_technique`.
2. `RuntimeBlocked` SHALL page (`action: human`, `severity: critical`),
   set as `page: human` in the exceptions file, because a block of either
   policy of Requirement 1 means an attack in progress that a person must
   act on: the kill stops one attempt, not the intruder who still runs code
   in the pod. `page` SHALL accept `human` only; a later policy whose block
   is `review`-class SHALL get its own alert name, `RuntimeBlockedReview`
   (CI allows one `action` per alert name).
3. ONE block SHALL send one notification: `RuntimeBlocked` SHALL inhibit
   the observe-mode alert of the same event (`RuntimeEscapeToHost`,
   `RuntimeKernelModuleLoad`) for the same hook, namespace, workload,
   binary and node. It SHALL follow the quiet hours of the other security
   pages.
4. `RuntimeBlocked` SHALL have promtool cases (one per enforcing policy, and
   a case where a vendored-policy event alone does not fire it), an
   Alertmanager inhibition case, a line in `tests/alertmanager/routes.txt`,
   a runbook `docs/runbooks/alerts/RuntimeBlocked.md` with its line in
   `docs/runbooks/alerts/README.md`, and its row in the paging table of
   `docs/sre.md`.
5. THE runbooks of `RuntimeEscapeToHost` and `RuntimeKernelModuleLoad`
   SHALL say how to tell whether the event was blocked.

### Requirement 4: Staged rollout and the gate

**User story:** As the operator, I want each policy proven harmless in the
cluster before it can kill anything, so that the flip to enforcement is a
formality.

#### Acceptance criteria

1. EACH enforcing policy SHALL first sync with `policy-mode: monitor`, its
   final selector and exceptions, so that its events show what it would
   block without blocking.
2. THE flip of a policy to `enforce` SHALL wait for its gate: zero events
   of that enforcing policy since it synced in `monitor` mode, zero events
   of the observed hook from pods outside its exceptions over the last 30
   days, and zero from 00:00Z on the day of the flip, read just before the
   merge with the queries of the design. The staging merge SHALL be before
   21:00Z and the first flip SHALL merge no earlier than 08:00Z on the
   weekday after it.
3. THE gate values (the queries and their results) SHALL be in the body of
   the flip pull request.
4. IF a gate is not met, THEN the flip SHALL wait, and the cause SHALL be
   handled as a new exception (Requirement 2.5) or as a new issue; the gate
   SHALL NOT be waived.

### Requirement 5: One policy per pull request, watched

**User story:** As the operator, I want each flip small, in daylight and
watched, so that a breakage is short and has one cause.

#### Acceptance criteria

1. EACH flip SHALL be one pull request that changes the policy mode of one
   enforcing policy (and its rendered `deploy/` file), merged with
   `scripts/pr-merge.sh` in the weekday window.
2. AFTER each flip syncs, THE watch SHALL last 30 minutes and pass only if:
   no event of the flipped policy; no container restart that was not
   already restarting in the 30 minutes before the merge; every Argo CD
   Application Synced and Healthy; every public probe up; no alert firing
   at the end that was not firing before the merge (the Watchdog
   excluded).
3. THE next flip SHALL start only after a passed watch.
4. WHEN a watch fails because of the flip, THE agent running the rollout
   SHALL run the rollback (Requirement 6) at once and record the cause in
   the pull request.
5. THE merge, the sync and the watch of a live task SHALL all end by
   21:00Z: `scripts/pr-merge.sh` starts before 19:00Z, and a PR GitHub has
   not merged by 20:15Z gets its auto-merge disabled and waits for the next
   weekday, with the same rules.
6. Before each flip, THE agent SHALL check that each Tetragon agent lists
   the policy as loaded on its node, and after the sync that each lists it
   in `enforce` mode.

### Requirement 6: One-command rollback to observe mode

**User story:** As the operator, I want one command that stops every
block in seconds and keeps them stopped, so that a wrong kill never waits
for CI.

#### Acceptance criteria

1. `scripts/tetragon-observe.sh` SHALL set every enforcing policy (or the
   one named) to `monitor` mode on every Tetragon agent at once, then open
   the pull request that sets the same mode in git and merge it with
   `scripts/pr-merge.sh`.
2. THE runtime part SHALL finish within one minute and print, per node,
   each enforcing policy and its mode; the script SHALL exit non-zero when
   a node still reports `enforce`.
3. IF Tetragon 1.8.0 has no runtime `set-mode`, THEN the runtime part
   SHALL disable the policy instead; IF neither exists, THEN no policy
   SHALL flip to `enforce` until a runtime step exists (a `deferred`
   issue). The staging task SHALL prove the chosen command on all four
   agents.
4. THE rollback SHALL be allowed at any time of day: it removes risk.
5. `scripts/tetragon-observe.sh --status` SHALL print the modes without
   changing anything, and `--dry-run` SHALL print the commands and the git
   diff it would make.
6. THE script SHALL have a bash test in `tests/bash/`, and the runbook
   `docs/runbooks/tetragon-enforcement.md` SHALL document it, the gate, the
   watch and the revert.

### Requirement 7: CI checks every enforcing policy

**User story:** As the operator, I want CI to refuse an enforcing policy
without exceptions or a test, so that the rules above cannot be skipped.

#### Acceptance criteria

1. IF a TracingPolicy outside `platform/tetragon/enforce/` has an
   enforcement action, THEN CI SHALL fail.
2. IF an enforcing policy has no entry in the exceptions file, misses a
   baseline exception (from a list in the test, not from the exceptions
   file), has an exception without a reason or `metric` matchers, has a
   `page` other than `human`, has a
   `podSelector` that differs from its exceptions, has a `hostSelector`,
   or has no explicit `policy-mode`, THEN CI SHALL fail.
3. IF an enforcing policy's action is not the one its exceptions entry
   names (`Sigkill` or `Override`), THEN CI SHALL fail.
4. IF an enforcing policy has no `RuntimeBlocked` rule selecting it, or no
   promtool case that expects `RuntimeBlocked` with its policy name, THEN
   CI SHALL fail.
5. THE check SHALL run in the `tests` job of the `ci` workflow, with unit
   tests of its own failure messages.

### Requirement 8: Public pages

**User story:** As a reader of the public pages, I want them to say what
runtime security does today, so that they are neither out of date nor
overstated.

#### Acceptance criteria

1. THE public pages (the dashboard, the website, the tech radar) SHALL
   never say "observe mode".
2. WHEN a policy enforces, THE pages MAY say that runtime security
   "blocks" what that policy blocks, and SHALL NOT claim more.
3. THE tech radar entry for Tetragon SHALL drop "nothing is blocked yet"
   once the first policy enforces.
4. THE dashboard's Security card SHALL count a blocked attempt once among
   the runtime detections from the moment an enforcing policy exists (in
   `monitor` mode too), and show the blocks as their own figure once a
   policy enforces.

### Requirement 9: Documentation

#### Acceptance criteria

1. `docs/observability.md` (Runtime), `docs/threat-model.md` (runtime
   controls) and the comments of `platform/tetragon/` and
   `clusters/homelab/platform/tetragon.yaml` SHALL say which policies
   enforce and which observe, in the pull request that changes it.
2. THE design SHALL record, per vendored hook, why it is or is not
   enforced.

## Out of scope

- Tuning the noisy hooks so they can enforce (capset, uid/gid to 0, module
  autoload, BPF): a new issue when wanted.
- Blocking `init_module` (a hook on `security_kernel_load_data`): #2024.
- Enforcing on host processes.
- Tetragon's OCI runtime hooks (policies applied before a container's
  first instruction); without them a pod-scoped policy applies once the
  agent has seen the container ([design, Known gaps](design.md#known-gaps)).
- A live trigger of each block in the cluster
  ([design, Known gaps](design.md#known-gaps)).
- Kyverno and Cilium network policy enforcement (their own specs).
