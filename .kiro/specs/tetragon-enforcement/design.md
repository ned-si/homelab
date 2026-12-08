# Design: tetragon-enforcement

## Overview

Two new TracingPolicies in `platform/tetragon/enforce/` block what the
cluster never does legitimately: `homelab-block-userns` kills a process in
a pod that creates a user namespace without `CAP_SYS_ADMIN`, and
`homelab-block-module-load` makes a kernel module load from a file
(`finit_module`) in a pod fail. Each one copies a single hook of a vendored policy, adds the action
and a `podSelector` built from `platform/tetragon/enforce/exceptions.yaml`.
The vendored policies stay unchanged and in observe mode, so the existing
alerts and dashboard panels keep working. Whether the vendored kretprobe on
`security_kernel_read_file` still emits its event when the enforcing policy
overrides the call is unproven; task 7's watch records it.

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
  RO[scripts/tetragon-observe.sh] -- tetra: monitor --> TG
  RO -- PR: policy-mode monitor --> EP
  CI[tests/test_security_controls.py] -. checks .-> EX
  CI -. checks .-> EP
  CI -. checks .-> RB
```

## What gets enforced

From `tetragon_policy_events_total` over 30 days (2026-11-01 to
2026-12-01) and the October history of spec
[wave3-runtime-security](https://github.com/ned-si/homelab/tree/a1f2fb705056a6d6ab51d40afdab99dfaaaa5dbb/.kiro/specs/wave3-runtime-security/tasks.md) (task 8,
#757, #787, #790, #956, #957). None of the vendored policies has a
`podSelector`, so each one matches every process on every node, host
processes and CloudNativePG pods included.

| Vendored policy, hook | Decision | Why |
| --- | --- | --- |
| `privileges-raise`, `create_user_ns` (no `CAP_SYS_ADMIN`) | **Enforce**: `homelab-block-userns`, `Sigkill` | No series in 30 days and none in October. A process without `CAP_SYS_ADMIN` creating a user namespace where it becomes privileged is the first step of a known escape class (T1611) |
| `monitor-kernel-modules`, `security_kernel_read_file` (`READING_MODULE`) | **Enforce**: `homelab-block-module-load`, `Override` | 0 in 30 days across about five reboots per node. October's hits were host `udevadm` at node boot (#787), a host process the policy never applies to. This hook sees `finit_module` only; `init_module` loads from a buffer through `security_kernel_load_data` ([Known gaps](#known-gaps)) |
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

`Override` attaches on this kernel (task 1,
[answer 1](#open-questions-answered-in-task-1)): the Talos kernel has no
`CONFIG_BPF_KPROBE_OVERRIDE`, so Tetragon 1.8.0 overrides a `security_`
function through `fmod_ret` instead, which the agent's probe reports
available. If a later kernel or agent loses `fmod_ret`, the policy fails to
load rather than run without its action; it stays in observe mode and the
gap is a `deferred` issue. It does not fall back to `Sigkill`, which would
page for a load it did not stop.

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

The hook block of `block-module-load.yaml` (metadata, options and
`podSelector` as above):

```yaml
  kprobes:
    - call: security_kernel_read_file
      syscall: false
      args:
        - index: 0
          type: file
        - index: 1
          type: int
      selectors:
        - matchArgs:
            - index: 1
              operator: Equal
              values: ["2"] # READING_MODULE
          matchActions:
            - action: Override
              argError: -1
```

No `return` or `returnArg`: the vendored kretprobe reads the result, the
override replaces it. The override runs as an `fmod_ret` program, which
Tetragon refuses with `kprobe_multi`; the agent's probe reports
`kprobe_multi: false` on this arm64 kernel, so no `--disable-kprobe-multi`
flag is needed, and the hook label stays `kprobe:security_kernel_read_file`.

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
        metric: # instance pods and their Jobs, then backup-verify
          - 'namespace="immich", workload=~"immich-db-[0-9]+(-.+)?"'
          - 'namespace="keycloak", workload=~"keycloak-db-[0-9]+(-.+)?"'
          - 'namespace="mealie", workload=~"mealie-postgresql-[0-9]+(-.+)?"'
          - 'namespace="home", workload=~"home-assistant-postgresql-[0-9]+(-.+)?"'
          - 'namespace="seerr", workload=~"seerr-postgresql-[0-9]+(-.+)?"'
          - 'namespace="theater", workload=~"(sonarr|radarr|prowlarr|lidarr)-postgresql-[0-9]+(-.+)?"'
          - 'namespace="backup-verify", workload=~"bv-.+-[0-9]+(-.+)?"'
        reason: ...
      - label: app.kubernetes.io/name
        values: [cloudnative-pg]
        metric: ['namespace="immich", workload="cnpg-cloudnative-pg"']
        reason: ...
      - label: app.kubernetes.io/name
        values: [democratic-csi]
        metric: ['namespace="democratic-csi", workload=~"iscsi-democratic-csi-(controller|node)"']
        reason: ...
      - label: app
        values: [barman-cloud]
        metric: ['namespace="immich", workload="barman-cloud"']
        reason: ...
      - namespace: kube-system
        metric: ['namespace="kube-system"']
        reason: ...
      - namespace: tetragon
        metric: ['namespace="tetragon"']
        reason: ...
  homelab-block-module-load:
    ...
```

`page` accepts `human` only in this spec (see [The block alert](#the-block-alert)).
`metric` translates the exception into the labels of
`tetragon_policy_events_total` (`namespace`, `workload`, `binary`; pod
labels are not exported, `metricsLabelFilter` in
`platform/tetragon/values.yaml`), so the gate can leave the exceptions out.
The `cnpg.io/cluster` matchers come from Prometheus (task 1): an instance
pod's `workload` is its pod name (`immich-db-1`), and the recovery clusters
of `backup-verify` are `bv-<cluster>-1` and `bv-<cluster>-1-full-recovery`.
The `bv-` prefix leaves out `backup-verify/pushgateway`. A database added
later is exempt in the cluster from its first pod (the label), and shows in
the gate until its matcher is added to the file.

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
exceptions become these label exceptions, values spelled out (a bare
"key exists" would exempt any pod anywhere with that label):

- `k8s-app In [cilium, cilium-envoy, kube-dns, hubble-relay, hubble-ui]`
- `io.cilium/app In [operator]`
- `tier In [control-plane]`
- `app.kubernetes.io/name In [tetragon]`

Task 1 then updates the CI baseline list (see [The CI check](#the-ci-check))
in the same PR.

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
    summary: An enforcing Tetragon policy matched a process in a pod
    description: >-
      {{ $labels.policy }}: {{ $labels.hook }} by {{ $labels.binary }} in
      {{ $labels.namespace }}/{{ $labels.workload }} on {{ $labels.node }}.
```

The second rule selects `homelab-block-module-load` with T1547.006. The
`action` label comes from `page` in the exceptions file, and CI checks
they agree. `page` accepts only `human` here, and CI enforces it:
`scripts/ci/alertmanager-test.sh` fails an alert name that carries more
than one `action`. A later policy whose block is `review`-class gets its
own alert name, `RuntimeBlockedReview`, with its own runbook.

Why both page: a block of either hook means code running in a pod tried to
take the node. The kill or the refusal stops that attempt; the intruder
still runs in the pod, so a person must act now (find the entry point,
replace the pod, rotate what it could read). A wrong block, a legitimate
workload killed, also needs a person, and the page names the workload.
`RuntimeBlocked` follows quiet hours (23:00-08:00 Zurich) like the other
security pages; the block itself has already stopped the attempt.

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
  equal: [hook, namespace, workload, binary, node]
```

`hook` is in `equal` so that a block of `create_user_ns` does not mute a
`security_capset` `RuntimeEscapeToHost` from the same binary.

Tests: promtool cases in `tests/prometheus/tetragon_test.yaml` (each
policy fires with its labels; an event of the vendored policy alone does
not fire `RuntimeBlocked`), `tests/alertmanager/runtime-blocked.json` (the
two alerts together leave only `RuntimeBlocked` uninhibited), a
`routes.txt` line, the runbook, its line in `docs/runbooks/alerts/README.md`
and the PAGE row of `docs/sre.md`.

In `monitor` mode (the staging step, or after a rollback) an event is a
would-be block. The alert still pages, rightly: it is the same attack
signal. No metric carries the mode (task 1), but
`tetragon_tracingpolicy_selector_actions_total` counts the actions per
policy and node: `action="signal"` or `"override"` for a block,
`"monitor_signal"` or `"monitor_override"` for a would-be block. It has no
pod labels, so the rule stays on `tetragon_policy_events_total`, and the
runbook's first step reads the counters, then the mode on the node
(`scripts/tetragon-observe.sh --status`).

## Rollback

`scripts/tetragon-observe.sh [<policy>] [--status | --dry-run]`, run from
any checkout of the repository with the operator kubeconfig
(`KUBECONFIG=kubeconfig-homelab`, over the tailnet):

1. Now, in the cluster: `git fetch origin`, then for each Tetragon agent
   pod (`kubectl -n tetragon get pods -l app.kubernetes.io/name=tetragon`)
   and each enforcing policy (the keys of `exceptions.yaml` at
   `origin/main`, or the one named; a missing file or no key means no
   enforcing policy, exit 0), `kubectl -n tetragon exec <pod> -c tetragon
   -- tetra tracingpolicy set-mode --domain k8s <policy> monitor`, then
   print the node's policy list (`tetra tracingpolicy list -o json`,
   `.policies[].mode`: `TP_MODE_ENFORCE`, `TP_MODE_MONITOR`). A runtime mode wins over the spec's until the agent restarts
   ([Tetragon, Enforcement mode](https://tetragon.io/docs/concepts/tracing-policy/mode/)).
   Argo CD does not see it, so self-heal does not undo it. Exit non-zero if
   a node still lists `enforce`.
2. Durable, in git: a worktree from `origin/main` under `mktemp -d` (so it
   works from any checkout), branch
   `fix/tetragon-observe-<utc>`, `policy-mode: monitor` in every enforcing
   policy (or the one named), `task render`, a signed commit
   `fix(security): Tetragon enforcement back to monitor mode`, push, `gh pr
   create`, `scripts/pr-merge.sh`. A signing failure stops step 2 with a
   message (Bitwarden locked); step 1 has already taken effect. When git
   already says `monitor` everywhere, there is nothing to commit and no PR.

The runtime command, settled by task 1: `tetra tracingpolicy set-mode
--domain k8s <policy> monitor` (1.8.0 has `set-mode`). Blocks stop, events
continue. `--domain k8s` is required: the policies come from the CRD, and
`tetra` acts on the `grpc` domain by default. A policy without an action
is `monitor_only` and refuses `set-mode`, so the script only sets the
policies of `exceptions.yaml`. `disable` was the fallback and is not
needed.

The staging rehearsal (task 6) is the proof that the chosen command works
on all four agents. Step 1 is a live cluster write (`kubectl exec` into the
agents with `KUBECONFIG=kubeconfig-homelab`); the brief of each live task
allows it for this script only.

`--status` prints step 1's list only. `--dry-run` prints step 1's commands
and step 2's diff. `tests/bash/test_tetragon_observe.sh` covers both modes,
the missing or empty `exceptions.yaml` (exit 0) and the non-zero exit with
stubbed `kubectl`, `git` and `gh`.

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
  `action` (`Sigkill` or `Override`), `page` (`human` only) and `mitre`;
  every baseline exception present; a non-empty `reason` and a non-empty
  `metric` list on each exception; the `podSelector` equal to the one
  rendered from the entry;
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

The baseline is hard-coded in the test, not read from `exceptions.yaml`,
so deleting an exception from the file fails CI instead of shrinking the
check. `BASELINE` holds six (key, operator, values) tuples from the
[Exceptions](#exceptions) table: (namespace, In, [kube-system]),
(namespace, In, [tetragon]), (`cnpg.io/cluster`, Exists, []),
(`app.kubernetes.io/name`, In, [cloudnative-pg]),
(`app.kubernetes.io/name`, In, [democratic-csi]), (`app`, In,
[barman-cloud]).

The checks are functions that return messages; unit tests feed them small
broken fixtures and assert the message, as `tests/test_repo_policy.py`
does, including a fixture without the CNPG exception.

## Rollout

Order and pull requests are in [tasks.md](tasks.md). The live tasks (the
staging and each flip) merge in the weekday window only, one at a time.

### Staging in monitor mode

Both enforcing policies sync with `policy-mode: monitor`. Nothing can be
killed or refused. The sync proves the policies load and attach on all
four agents (state `enabled` in `tetra tracingpolicy list`, mode
`monitor`), that the selector parses, and from then on counts would-be
blocks with the final selector. Staging merges before 21:00Z, and the
first flip merges no earlier than 08:00Z on the weekday after the staging
merge.

### The gate, before each flip

Read just before the merge, in the flip PR's body. Each query must return
no result (a counter is born with its first event, so any series is a
hit). With `<h>` the whole hours since the staging merge, rounded up:

```promql
# Since staging
count(max_over_time(tetragon_policy_events_total{policy="<enforcing>"}[<h>h]))

# 30 days, pods outside the exceptions; one `unless` line per exception
# `metric` matcher in exceptions.yaml
count by (namespace, workload, binary) (max_over_time(tetragon_policy_events_total{policy="<vendored>", hook="kprobe:<hook>", namespace!=""}[30d]))
unless count by (namespace, workload, binary) (max_over_time(tetragon_policy_events_total{policy="<vendored>", hook="kprobe:<hook>", <exception matcher>}[30d]))
```

Today: the 30-day query with `[<hours since 00:00Z, rounded up>h]`.
`<vendored>` and `<hook>` are `privileges-raise`/`create_user_ns` and
`monitor-kernel-modules`/`security_kernel_read_file`.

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
| Alerts | no alert firing at the end that is not in the pre-merge list (the Watchdog excluded); an alert that resolved during the watch is fine |

The result goes in a PR comment. A failure caused by the flip:
`scripts/tetragon-observe.sh <policy>` at once, the cause in the PR, and
the policy waits for a new gate. A failure with another cause is reported
and does not block the next flip once it is resolved. The next flip starts
only after a passed watch.

Timing: `scripts/pr-merge.sh` can wait up to 60 minutes plus CI before
GitHub merges. For a live task it starts only before 19:00Z. If GitHub has
not merged by 20:15Z, stop the script by its PID and run `gh pr merge <n>
--repo ned-si/homelab --disable-auto`; the task waits for the next weekday.
Merge, sync and the 30-minute watch all end by 21:00Z.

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
  kernel module loads from files in containers." The ring does not change
  here.
- Dashboard: a new signal `runtime_blocked`, "Runtime attempts blocked"
  (FR "Tentatives bloquées à l'exécution"), counts `RuntimeBlocked`, in
  `dashboard/internal/snapshot/shown.go`, `i18n.go` and the golden files.
- Neither says "observe mode", and neither says "blocks" for a policy still
  in `monitor` mode.

Before staging, in its own dashboard PR: "Runtime detections"
(`runtime_detections`) changes its query to `alertname=~"Runtime.+",
alertname!="RuntimeBlocked"`. Alertmanager inhibition does not change
Prometheus `ALERTS`, so without this a would-be block in monitor mode
would count twice, once as `RuntimeBlocked` and once as the technique
alert.

## Decisions

| Decision | Choice | Alternatives rejected |
| --- | --- | --- |
| Where the enforcing hooks live | New homelab policies in `platform/tetragon/enforce/`, one hook each | Editing the vendored files (they would no longer be upstream, and their noisy hooks would enforce too); a `podSelector` on the vendored policies (would hide host events from the detections) |
| Scope | `podSelector` excluding the exceptions, no `hostSelector` | `TracingPolicyNamespaced` per app namespace: an opt-in list that a new app would miss |
| Exceptions granularity | Pod labels per workload; namespaces only for `kube-system` and `tetragon` | The whole `democratic-csi` namespace: would also exempt `truenas-exporter` and `nas-iscsi-guard`, which are not the storage path |
| Staging | `policy-mode: monitor` first, flip later | Straight to `enforce`: the selector and the attach would be first tested by a kill |
| Block alert | `RuntimeBlocked`, one rule per policy, `action: human` only, inhibiting the technique alert; a `review`-class block later gets `RuntimeBlockedReview` | `action: review` with the technique page as the only page (the page would not say that the attempt was blocked); two pages per block; one alert name with a per-policy `action` (CI allows one action per alert name) |
| Rollback | Runtime `set-mode monitor` (else `disable`) on every agent, then the git PR | See [Rollback](#rollback) |
| CI check home | `tests/test_security_controls.py`, beside the controls mapping | A repo-policy rule: the TracingPolicy checks already live in this file |

## Known gaps

- **`init_module`**: `homelab-block-module-load` covers module loads from
  a file (`finit_module`, through `security_kernel_read_file`). In
  upstream `kernel/module/main.c`, `init_module` loads from a memory buffer
  through `security_kernel_load_data(LOADING_MODULE)`, which no policy
  hooks; the same in Linux 6.18, the Talos kernel (task 1). A hook on
  `security_kernel_load_data` needs its own observe period: #2024.
- **Container start**: without Tetragon's OCI runtime hooks, the policy
  filter learns a container from the API server and its cgroup, best
  effort. The agents log "failed to find cgroup id. Skipping container"
  for some containers: those are not covered (a gap, not a kill). In the
  7 days to 2026-12-01: 41 pods on `homelab-cp-1`, `homelab-cp-2` and
  `homelab-w-1`, none on `homelab-cp-3`; 33 of the pods no longer exist,
  and the error says the pod's cgroup directory has no directory for that
  container ID, which matches a container that had already exited (an
  init container, a restarted one). The hooks are out of scope.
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

Read-only, 2026-12-01, on Tetragon 1.8.0 and Talos kernel
`6.18.65-talos` (arm64).

1. **`Override` on `security_kernel_read_file`: yes, through `fmod_ret`.**
   The kernel has `CONFIG_FUNCTION_ERROR_INJECTION=y` and
   `CONFIG_BPF_LSM=y` but not `CONFIG_BPF_KPROBE_OVERRIDE`; `tetra probe`
   reports `override_return: false`, `fmodret: true`, `lsm: true`,
   `kprobe_multi: false`; `/sys/kernel/security/lsm` lists `bpf`. Tetragon
   1.8.0 overrides a `security_` function with `fmod_ret` when the
   override helper is missing (`validateOverride` and `OverrideFmodRet` in
   `pkg/sensors/tracing/generickprobe.go`), and refuses it with
   `kprobe_multi`, which this kernel does not use. The kprobe of
   [The enforcing policies](#the-enforcing-policies) stays; no `lsmhooks`.
2. **Namespace key and `policy-mode`: both accepted.** The policy filter
   adds `k8s:io.kubernetes.pod.namespace` to every pod's labels before it
   matches a `podSelector` (`pkg/policyfilter/state.go`, `podMatches`), and
   `NotIn` matches a pod without the key (`pkg/labels/labels.go`). The
   v1.8.0 docs (`tracing-policy/mode`) set the mode with `spec.options`
   `policy-mode`. The CI baseline keeps the two namespace exceptions; the
   staging sync confirms both.
3. **Rollback command: `tetra tracingpolicy set-mode --domain k8s
   <policy> monitor`.** `tetra tracingpolicy --help` on the agent lists
   `set-mode <name> <mode>`; `tetra` acts on the `grpc` domain unless told
   otherwise, and the CRD policies are in `k8s` (`tetra tracingpolicy
   list`, column DOMAIN). Machine-readable list: `tetra tracingpolicy list
   -o json`, `.policies[]` with `name`, `state` (`TP_STATE_ENABLED`) and
   `mode` (`TP_MODE_ENFORCE`, `TP_MODE_MONITOR`, `TP_MODE_MONITOR_ONLY`).
   No `deferred` issue.
4. **Mode metric: none, but the action counters are exported.**
   `tetragon_tracingpolicy_selector_actions_total` (`policy`, `hook`,
   `selector_index`, `action`) has `signal`, `override`, `monitor_signal`
   and `monitor_override` among its `action` values
   (`pkg/metrics/policymetrics/policymetrics.go`); Prometheus scrapes it
   (job `tetragon`, only `post` today). No pod labels, so
   [The block alert](#the-block-alert) stays on
   `tetragon_policy_events_total` and the runbook reads the counters.
5. **"failed to find cgroup id"**: every node but `homelab-cp-3`, 41 pods
   in 7 days, mostly containers that had already exited
   ([Known gaps](#known-gaps)).
6. **CloudNativePG labels**: instance pods carry `workload="<cluster>-1"`
   in their namespace (`immich/immich-db-1`, ...,
   `seerr/seerr-postgresql-1`), the operator `immich/cnpg-cloudnative-pg`, the
   plugin `immich/barman-cloud`, the recovery clusters
   `backup-verify/bv-<cluster>-1` and `bv-<cluster>-1-full-recovery`. No
   `democratic-csi` series in 30 days. Matchers in
   [Exceptions](#exceptions).
7. **`init_module`: confirmed.** In Linux 6.18 `kernel/module/main.c`,
   `copy_module_from_user` (the `init_module` path) calls
   `security_kernel_load_data(LOADING_MODULE)`; `finit_module` reads the
   file through `kernel_read_file(..., READING_MODULE)`, which calls
   `security_kernel_read_file`. #2024 stays as it is.

Not in the questions: `create_user_ns` and `security_kernel_read_file`
have no series at all in the 30 days to 2026-12-01, host included, so the
gate's 30-day query returns nothing today.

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
  `docs/runbooks/alerts/README.md`,
  `docs/runbooks/tetragon-enforcement.md` (gate, flip, watch, rollback),
  the RuntimeEscapeToHost and RuntimeKernelModuleLoad runbooks,
  `docs/sre.md`, `docs/observability.md`, `docs/threat-model.md`.
- Public pages: `techradar/entries.yaml` and `apps/website/techradar/`;
  `dashboard/internal/snapshot/shown.go`, `dashboard/internal/web/i18n.go`
  and the golden files.
