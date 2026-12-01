# Design: tetragon-enforcement

## Overview

Two new TracingPolicies in `platform/tetragon/enforce/` block what the
cluster never does legitimately: `homelab-block-userns` kills a process in
a pod that creates a user namespace without `CAP_SYS_ADMIN`, and
`homelab-block-module-load` makes an explicit kernel module load from a pod
fail. Each one copies a single hook of a vendored policy, adds the action
and a `podSelector` built from `platform/tetragon/enforce/exceptions.yaml`.
The vendored policies stay unchanged and in observe mode, so the existing
alerts and dashboard panels keep working, and they keep seeing the events
the enforcing policies block.

Every enforcing policy lands first with `policy-mode: monitor` (it emits
events, blocks nothing), then flips to `enforce` in its own pull request
once its gate is met. `RuntimeBlocked` fires on each event of an enforcing
policy. `scripts/tetragon-observe.sh` puts every enforcing policy back in
`monitor` mode in seconds and opens the pull request that keeps it there. A
pytest check in `tests/test_security_controls.py` refuses an enforcing
policy without its exceptions, alert rule or promtool case.

```mermaid
flowchart LR
  EX[enforce/exceptions.yaml] -- podSelector, action, page --> EP[enforce/*.yaml]
  VP[policies/ vendored, observe] --> TG[Tetragon agent, 4 nodes]
  EP --> TG
  TG -- tetragon_policy_events_total --> PROM[Prometheus]
  PROM --> RB[RuntimeBlocked]
  PROM --> RT[RuntimeEscapeToHost, RuntimeKernelModuleLoad]
  RB -- inhibits same event --> RT
  RB --> AM[Alertmanager: ntfy]
  RO[scripts/tetragon-observe.sh] -- tetra set-mode monitor --> TG
  RO -- PR: policy-mode monitor --> EP
  CI[tests/test_security_controls.py] -. checks .-> EX
  CI -. checks .-> EP
  CI -. checks .-> RB
```

## What gets enforced

From `tetragon_policy_events_total` over 30 days (2026-11-01 to
2026-12-01) and the October history of spec
[wave3-runtime-security](../wave3-runtime-security/tasks.md) (task 8,
#757, #787, #790, #956, #957). None of the vendored policies has a
`podSelector`, so each one matches every process on every node, host
processes and CloudNativePG pods included.

| Vendored policy, hook | Decision | Why |
| --- | --- | --- |
| `privileges-raise`, `create_user_ns` (no `CAP_SYS_ADMIN`) | **Enforce**: `homelab-block-userns`, `Sigkill` | No series in 30 days and none in October. A process without `CAP_SYS_ADMIN` creating a user namespace where it becomes privileged is the first step of a known escape class (T1611) |
| `monitor-kernel-modules`, `security_kernel_read_file` (`READING_MODULE`) | **Enforce**: `homelab-block-module-load`, `Override` | 0 in 30 days across about five reboots per node. October's hits were host `udevadm` at node boot (#787), a host process the policy never applies to |
| `privileges-raise`, `security_capset` and the uid/gid-to-0 hooks | Observe | Host runc on every container start (millions), host `mount`/`umount` on every volume mount, `theater/plex` Plex Tuner Service (6), `syncthing` `setcap` (1); in October valkey `setpriv`. The five zero-hit uid/gid hooks (`setreuid`, `setregid`, `setresgid`, `setfsuid`, `setfsgid`) are the same syscall class: a root container that drops and regains root (`su`, `gosu`) would die at its next restart |
| `monitor-kernel-modules`, `security_kernel_module_request` | Observe | The kernel autoloads modules on behalf of about 100 workloads in 26 namespaces, all nine CloudNativePG instances, the operator and the Barman plugin among them; host `mount.nfs` for the media share |
| `bpf-library-policy`, every hook | Observe | `cilium-agent` (a kill is a cluster-wide network outage), host runc (every container start), the Tetragon agent, and `/usr/bin/find` walking `/sys/fs/bpf` in `books/calibre-web` and `theater/plex` (the two RuntimeUnexpectedBPF pages of 2026-11-04 and 11-05) |
| `loader` | Observe, cannot enforce | No selector and no action; its `PROCESS_LOADER` events are not exported and never reach `tetragon_policy_events_total` |

Counts are lower bounds: `tetragon_bpf_missed_events_total` was 2986 over
the window, and the privileges selectors rate-limit `Post` to one a minute.
A zero stays a zero: a hook that fired would have left a series.

## Sigkill or Override, per policy

Tetragon can refuse a call (`Override`: the function does not run and
returns `argError`) or kill the caller (`Sigkill`). `Override` works only on
system calls and security check functions; `Sigkill` works on any hook but
does not always stop the operation in progress
([Tetragon, Enforcement](https://tetragon.io/docs/concepts/enforcement/)).

| Policy | Action | Why |
| --- | --- | --- |
| `homelab-block-userns` | `Sigkill` | `create_user_ns` is neither a system call nor a security check function, so `Override` cannot attach to it. The kill is synchronous: the process never returns to user space to use the namespace, and a `clone` whose caller has a fatal signal pending is aborted. This is the hook with 30 days of zero hits; moving to the LSM hook `security_create_user_ns` would trade that evidence for an attach method this kernel has not been checked for |
| `homelab-block-module-load` | `Override`, `argError: -1` (`EPERM`) | `security_kernel_read_file` is a security check function. `Sigkill` would kill the loader, but the kernel may finish the load already under way. `Override` refuses the read, so the module never loads, and nothing is killed |

If task 1 finds that `Override` cannot attach to
`security_kernel_read_file` on this kernel (neither the kprobe override nor
an `lsmhooks` `kernel_read_file` hook with BPF LSM active), the module-load
policy stays in observe mode and the gap is a `deferred` issue. It does not
fall back to `Sigkill`, which would page for a load it did not stop.

## The enforcing policies

One file per policy in `platform/tetragon/enforce/`, rendered into
`deploy/platform/tetragon/` by the existing kustomization (which also lists
them). Each copies the vendored hook's `call`, `args` and match selectors,
then adds the action. Sketch of `block-userns.yaml`:

```yaml
apiVersion: cilium.io/v1alpha1
kind: TracingPolicy
metadata:
  name: homelab-block-userns
  annotations:
    description: Kill a pod process creating a user namespace without CAP_SYS_ADMIN
spec:
  options:
    - name: policy-mode
      value: monitor # enforce after the gate (tasks.md)
  podSelector: # from exceptions.yaml, see Exceptions
    matchExpressions: [...]
  kprobes:
    - call: create_user_ns
      syscall: false
      args:
        - index: 0
          type: nop
      selectors:
        - matchCapabilities:
            - type: Effective
              operator: NotIn
              values: ["CAP_SYS_ADMIN"]
          matchActions:
            - action: Sigkill
```

`block-module-load.yaml` hooks `security_kernel_read_file` with the
vendored `matchArgs` (index 1 equal to `2`, `READING_MODULE`) and
`matchActions: [{action: Override, argError: -1}]`, plus whatever option
task 1 finds the override needs on this kernel.

A selector with an action still posts its event (Tetragon posts by default
unless `NoPost`), so every block counts in `tetragon_policy_events_total`
under the enforcing policy's name. No `rateLimit`: every block is counted.

Both policies get an entry in `platform/tetragon/policies/controls.yaml`
(`homelab-block-userns`: T1611; `homelab-block-module-load`: T1547.006;
both DE.CM-09), with `file: ../enforce/<file>`.

## Exceptions

`platform/tetragon/enforce/exceptions.yaml` is the single source; the
`podSelector` of each policy says the same thing in Tetragon's terms, and
CI compares the two.

```yaml
policies:
  homelab-block-userns:
    file: block-userns.yaml
    hook: kprobe:create_user_ns
    action: Sigkill
    page: human
    mitre: T1611
    exceptions:
      - label: cnpg.io/cluster
        reason: ...
      - label: app.kubernetes.io/name
        values: [cloudnative-pg, democratic-csi]
        reason: ...
      - label: app
        values: [barman-cloud]
        reason: ...
      - namespace: kube-system
        reason: ...
      - namespace: tetragon
        reason: ...
  homelab-block-module-load:
    ...
```

The baseline exceptions, on both policies:

| Exception | Selects (live, 2026-12-01) | Reason |
| --- | --- | --- |
| label `cnpg.io/cluster` exists | the nine instance pods (`immich-db`, `keycloak-db`, `mealie-postgresql`, `home-assistant-postgresql`, `seerr-postgresql`, `theater/{sonarr,radarr,prowlarr,lidarr}-postgresql`), their Jobs, the Barman sidecar inside them, the `backup-verify` recovery clusters | A killed database is an outage and risks its data; operator rule |
| `app.kubernetes.io/name` in `cloudnative-pg` | `immich/cnpg-cloudnative-pg`, the operator | Failover, backups and WAL archiving depend on it |
| `app` in `barman-cloud` | `immich/barman-cloud`, the plugin | Base backups and WAL to S3 |
| `app.kubernetes.io/name` in `democratic-csi` | the iSCSI controller and the four node plugins | Every iSCSI volume attach and mount; the node plugin may load `iscsi_tcp` (already allowlisted in RuntimeKernelModuleLoad); operator rule |
| namespace `kube-system` | Cilium, CoreDNS, the control plane static pods | A kill is a cluster-wide outage; Cilium runs with no seccomp profile and loads modules |
| namespace `tetragon` | the agent and operator | The enforcer itself |

Not exceptions, because the policies never apply to host processes (no
`hostSelector`): the NFS media share mounted by host `mount.nfs`, host
`mount`/`umount` for iSCSI volumes, runc, udevadm and the kernel. Their
reason is recorded in the file's header comment.

Rendering: one `matchExpressions` entry per exception key, all ANDed by
the selector:

```yaml
podSelector:
  matchExpressions:
    - key: k8s:io.kubernetes.pod.namespace
      operator: NotIn
      values: [kube-system, tetragon]
    - key: cnpg.io/cluster
      operator: DoesNotExist
    - key: app.kubernetes.io/name
      operator: NotIn
      values: [cloudnative-pg, democratic-csi]
    - key: app
      operator: NotIn
      values: [barman-cloud]
```

`NotIn` matches a pod without the key, so a pod with no `app` label is
covered. `k8s:io.kubernetes.pod.namespace` is the namespace key Tetragon's
pod selector offers
([Tetragon, Kubernetes identity aware policies](https://tetragon.io/docs/concepts/tracing-policy/k8s-filtering/));
task 1 checks it on 1.8.0. If it is not available there, the two namespace
exceptions become labels (`k8s-app` for Cilium and CoreDNS, `tier:
control-plane` for the static pods, `app.kubernetes.io/name: tetragon`).

New apps, including the ones other runs deploy, are covered from their
first pod: the selector excludes, it does not include.

## The block alert

In `platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`, one
`RuntimeBlocked` rule per enforcing policy (one alert name, so one runbook
and one route), on the existing recording rule, which already counts a new
series from its first sample:

```yaml
- alert: RuntimeBlocked
  expr: tetragon:policy_events:increase5m{policy="homelab-block-userns"}
  labels:
    severity: critical
    category: security
    action: human
    mitre_technique: T1611
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/RuntimeBlocked.md
    summary: Tetragon blocked a process in a pod
    description: >-
      {{ $labels.policy }}: {{ $labels.hook }} by {{ $labels.binary }} in
      {{ $labels.namespace }}/{{ $labels.workload }} on {{ $labels.node }}.
```

The second rule selects `homelab-block-module-load` with T1547.006. The
`action` label comes from `page` in the exceptions file, and CI checks
they agree.

Why both page: a block of either hook means code running in a pod tried to
take the node. The kill or the refusal stops that attempt; the intruder
still runs in the pod, so a person must act now (find the entry point,
replace the pod, rotate what it could read). A wrong block, a legitimate
workload killed, also needs a person, and the page names the workload. A
later enforcing policy whose block does not mean an attack in progress
gets `page: review`.

One notification per block: the vendored policy sees the same event, so
`RuntimeEscapeToHost` or `RuntimeKernelModuleLoad` fires beside
`RuntimeBlocked`. A new inhibit rule in
`platform/kube-prometheus-stack/values.yaml` mutes the technique alert of
the same event:

```yaml
- source_matchers:
    - alertname = "RuntimeBlocked"
  target_matchers:
    - alertname =~ "RuntimeEscapeToHost|RuntimeKernelModuleLoad"
  equal: [namespace, workload, binary, node]
```

Tests: promtool cases in `tests/prometheus/tetragon_test.yaml` (each
policy fires with its labels; an event of the vendored policy alone does
not fire `RuntimeBlocked`), `tests/alertmanager/runtime-blocked.json` (the
two alerts together leave only `RuntimeBlocked` uninhibited), a
`routes.txt` line, the runbook and the PAGE row of `docs/sre.md`.

In `monitor` mode (the staging step, or after a rollback) an event is a
would-be block. The alert still pages, rightly: it is the same attack
signal. The runbook's first step reads the mode on the node
(`tetra tracingpolicy list`), and the description cannot say which, because
no metric carries the mode (task 1 checks whether 1.8.0 has one; if it
does, the rule uses it).

## Rollback

`scripts/tetragon-observe.sh [<policy>] [--status | --dry-run]`, run from
any checkout of the repository with the operator kubeconfig
(`KUBECONFIG=kubeconfig-homelab`, over the tailnet):

1. Now, in the cluster: for each Tetragon agent pod
   (`kubectl -n tetragon get pods -l app.kubernetes.io/name=tetragon`) and
   each enforcing policy (the keys of `exceptions.yaml` at `origin/main`,
   or the one named), `kubectl exec` the agent's `tetra tracingpolicy
   set-mode <policy> monitor`, then print the node's policy list. A runtime
   mode wins over the spec's until the agent restarts
   ([Tetragon, Enforcement mode](https://tetragon.io/docs/concepts/tracing-policy/mode/)).
   Argo CD does not see it, so self-heal does not undo it. Exit non-zero if
   a node still lists `enforce`.
2. Durable, in git: a worktree from `origin/main` under `.worktrees/`, branch
   `fix/tetragon-observe-<utc>`, `policy-mode: monitor` in every enforcing
   policy (or the one named), `task render`, a signed commit
   `fix(security): Tetragon enforcement back to monitor mode`, push, `gh pr
   create`, `scripts/pr-merge.sh`. A signing failure stops step 2 with a
   message (Bitwarden locked); step 1 has already taken effect. When git
   already says `monitor` everywhere, there is nothing to commit and no PR.

`--status` prints step 1's list only. `--dry-run` prints step 1's commands
and step 2's diff. `tests/bash/test_tetragon_observe.sh` covers both modes
and the non-zero exit with stubbed `kubectl`, `git` and `gh`.

The rollback runs at any hour: it removes risk. A flip's own revert is the
same change (its diff is one `policy-mode` line and its `deploy/` copy), so
`scripts/tetragon-observe.sh <policy>` is the revert of that flip.

Rejected: deleting the enforcing TracingPolicies (Argo CD self-heal
recreates them within minutes); pausing Argo CD auto-sync for `tetragon`
(state outside git that someone has to remember to undo); `git revert` and
wait for CI alone (10 to 20 minutes during which a wrong kill repeats).

## The CI check

In `tests/test_security_controls.py` (the `tests` job of `ci`), replacing
`test_tracing_policies_observe_only`:

- Every TracingPolicy rendered in `deploy/` with `Sigkill`, `Override`,
  `Signal` or `NotifyEnforcer` is defined in `platform/tetragon/enforce/`
  and named in `exceptions.yaml`. The vendored files never have one.
- Per enforcing policy: an `exceptions.yaml` entry with `file`, `hook`,
  `action` (`Sigkill` or `Override`), `page` (`human` or `review`) and
  `mitre`; every baseline exception present; a non-empty `reason` on each
  exception; the `podSelector` equal to the one rendered from the entry;
  no `hostSelector`; `spec.options` `policy-mode` set to `monitor` or
  `enforce`; the selector's actions equal to `{action}` (plus `Post` at
  most).
- Per enforcing policy: a `RuntimeBlocked` rule whose expression selects
  `policy="<name>"` with `action` equal to `page` and `mitre_technique`
  equal to `mitre`, and an `alert_rule_test` in
  `tests/prometheus/tetragon_test.yaml` expecting `RuntimeBlocked` with
  `policy: <name>`.
- The kustomization lists every file of `enforce/` but `exceptions.yaml`,
  and `controls.yaml` maps every enforcing policy (the existing tests,
  widened to the second directory).

The checks are functions that return messages; unit tests feed them small
broken fixtures and assert the message, as `tests/test_repo_policy.py`
does.

## Rollout

Order and pull requests are in [tasks.md](tasks.md). The live tasks (the
staging and each flip) merge in the weekday window only, one at a time.

### Staging in monitor mode

Both enforcing policies sync with `policy-mode: monitor`. Nothing can be
killed or refused. The sync proves the policies load and attach on all
four agents (state `enabled` in `tetra tracingpolicy list`, mode
`monitor`), that the selector parses, and from then on counts would-be
blocks with the final selector. One night at least before the first flip.

### The gate, before each flip

Read just before the merge, in the flip PR's body. With `X` the policy's
series, `X` = `tetragon_policy_events_total{policy="<enforcing policy>"}`,
and `V` = `tetragon_policy_events_total{policy="<vendored policy>",
hook="<hook>", namespace!=""}` (pods only):

| Gate | Query | Must be |
| --- | --- | --- |
| Since staging | `count(max_over_time(X[<hours since staging>h]))` | no result (the counter is born with its first event) |
| 30 days, pods outside the exceptions | `(V unless V offset 30d) or increase(V[30d])`, by `namespace, workload, binary` | no series outside the exceptions |
| Today | the same over the hours since 00:00Z | no series outside the exceptions |

A series in any gate stops the flip. Its cause becomes an exception (a pull
request through Requirement 2.5, with its reason) or an issue; the gate is
not waived.

### The flip and the watch

The flip PR changes one `policy-mode` from `monitor` to `enforce` and its
`deploy/` copy. Before the merge: the firing alerts
(`ALERTS{alertstate="firing"}`), the restarting containers
(`increase(kube_pod_container_status_restarts_total[30m]) > 0`) and the
Argo CD application states, recorded in the PR. After Argo CD syncs
`tetragon`: each agent lists the policy in `enforce` mode. Then 30 minutes,
and at the end:

| Check | Pass |
| --- | --- |
| Blocks | no series in `max_over_time(X[30m])` |
| Restarts | no container in `increase(kube_pod_container_status_restarts_total[30m]) > 0` that was not in the pre-merge list |
| Argo CD | every Application Synced and Healthy (`argocd app list`), or not so for a reason that is not this flip (another run's deploy, named in the PR) |
| Probes | every public blackbox probe `probe_success` 1 |
| Alerts | the firing set equals the pre-merge set |

The result goes in a PR comment. A failure caused by the flip:
`scripts/tetragon-observe.sh <policy>` at once, the cause in the PR, and
the policy waits for a new gate. A failure with another cause is reported
and does not block the next flip once it is resolved. The next flip starts
only after a passed watch, and nothing starts after 21:00Z.

### Order of the flips

`homelab-block-module-load` first: `Override` refuses a call and kills
nothing, so a wrong match fails one module load, which only a privileged
pod can attempt. `homelab-block-userns` second: its `Sigkill` is the one
that can kill a workload.

## Public pages

Today the tech radar entry for Tetragon says "Runtime detection that pages
on critical events; nothing is blocked yet." (`techradar/entries.yaml`,
rendered into `apps/website/techradar/`). The dashboard's Security card has
a "Runtime detections" tile counting firing `Runtime.+` alerts; it does not
mention observe mode. The website has no runtime text.

After the first flip:

- Radar: the reason says what is blocked, for the policies that enforce,
  for example "Runtime detection that pages on critical events and blocks
  kernel module loads from containers." The ring does not change here.
- Dashboard: "Runtime detections" leaves `RuntimeBlocked` out of its count
  (otherwise one blocked attempt counts twice, the block and the technique
  alert), and a new signal `runtime_blocked`, "Runtime attempts blocked"
  (FR "Tentatives bloquées à l'exécution"), counts `RuntimeBlocked`, in
  `dashboard/internal/snapshot/shown.go`, `i18n.go` and the golden files.
- Neither says "observe mode", and neither says "blocks" for a policy still
  in `monitor` mode.

## Decisions

| Decision | Choice | Alternatives rejected |
| --- | --- | --- |
| Where the enforcing hooks live | New homelab policies in `platform/tetragon/enforce/`, one hook each | Editing the vendored files (they would no longer be upstream, and their noisy hooks would enforce too); a `podSelector` on the vendored policies (would hide host events from the detections) |
| Scope | `podSelector` excluding the exceptions, no `hostSelector` | `TracingPolicyNamespaced` per app namespace: an opt-in list that a new app would miss |
| Exceptions granularity | Pod labels per workload; namespaces only for `kube-system` and `tetragon` | The whole `democratic-csi` namespace: would also exempt `truenas-exporter` and `nas-iscsi-guard`, which are not the storage path |
| Staging | `policy-mode: monitor` first, flip later | Straight to `enforce`: the selector and the attach would be first tested by a kill |
| Block alert | `RuntimeBlocked`, one rule per policy, `action` per policy, inhibiting the technique alert | `action: review` with the technique page as the only page (the page would not say that the attempt was blocked); two pages per block |
| Rollback | Runtime `set-mode monitor` on every agent, then the git PR | See [Rollback](#rollback) |
| CI check home | `tests/test_security_controls.py`, beside the controls mapping | A repo-policy rule: the TracingPolicy checks already live in this file |

## Known gaps

- **Container start**: without Tetragon's OCI runtime hooks, the policy
  filter learns a container from the API server and its cgroup, best
  effort. The agent on `homelab-w-1` logs "failed to find cgroup id.
  Skipping container" for some pods: those containers are not covered (a
  gap, not a kill). Task 1 lists them; the hooks are out of scope.
- **Agent restart** (a Tetragon upgrade, a node reboot): nothing is
  enforced on that node until the agent has reloaded its policies, a few
  seconds; a runtime mode set by the rollback is lost, which is why the
  rollback also changes git.
- **Missed events**: enforcement runs in the kernel, the event reaches user
  space afterwards. A missed event (`tetragon_bpf_missed_events_total`) is
  a missing `RuntimeBlocked`, not a missing block.
- **No live trigger**: the module load needs `CAP_SYS_MODULE`, and the
  user namespace needs a pod without containerd's default seccomp profile,
  which refuses `unshare` and `clone` with `CLONE_NEWUSER` to a process
  without `CAP_SYS_ADMIN`. The baseline admission policies in Deny refuse
  both kinds of pod outside the exceptions. The proof that a policy
  enforces is each agent's policy list (state `enabled`, mode `enforce`).
  The same seccomp profile also means `homelab-block-userns` is a second
  layer for most pods.

## Open questions (answered in task 1)

1. Can `Override` attach to `security_kernel_read_file` on the arm64 Talos
   kernel, and with which option (the kprobe override, or an `lsmhooks`
   `kernel_read_file` hook with BPF LSM active)? Source: `tetra probe` in
   an agent, the kernel config (`talosctl read /proc/config.gz`:
   `CONFIG_BPF_KPROBE_OVERRIDE`, `CONFIG_FUNCTION_ERROR_INJECTION`,
   `CONFIG_BPF_LSM`) and `/sys/kernel/security/lsm`.
2. Does Tetragon 1.8.0 accept `k8s:io.kubernetes.pod.namespace` in a
   `podSelector`, and `policy-mode` in `spec.options`? Source: the v1.8.0
   docs and code, then the staging sync.
3. The exact `tetra` syntax for `set-mode` and a machine-readable policy
   list on 1.8.0.
4. Does 1.8.0 export a metric with a policy's mode or its enforce and
   monitor counts (the `NENFORCE` and `NMONITOR` columns of `tetra
   tracingpolicy list`)?
5. Which pods does the "failed to find cgroup id" message cover on
   `homelab-w-1`, and does it recur on the other nodes?

## Components

- `platform/tetragon/enforce/` (`block-userns.yaml`,
  `block-module-load.yaml`, `exceptions.yaml`),
  `platform/tetragon/kustomization.yaml`,
  `platform/tetragon/policies/controls.yaml`, `deploy/platform/tetragon/`.
- `platform/kube-prometheus-stack/routes/tetragon-alerts.yaml`
  (`RuntimeBlocked`), `platform/kube-prometheus-stack/values.yaml` (inhibit
  rule).
- `scripts/tetragon-observe.sh`, `tests/bash/test_tetragon_observe.sh`.
- `tests/test_security_controls.py`, `tests/prometheus/tetragon_test.yaml`,
  `tests/alertmanager/runtime-blocked.json`, `tests/alertmanager/routes.txt`.
- Docs: `docs/runbooks/alerts/RuntimeBlocked.md`,
  `docs/runbooks/tetragon-enforcement.md` (gate, flip, watch, rollback),
  the RuntimeEscapeToHost and RuntimeKernelModuleLoad runbooks,
  `docs/sre.md`, `docs/observability.md`, `docs/threat-model.md`.
- Public pages: `techradar/entries.yaml` and `apps/website/techradar/`;
  `dashboard/internal/snapshot/shown.go`, `dashboard/internal/web/i18n.go`
  and the golden files.
