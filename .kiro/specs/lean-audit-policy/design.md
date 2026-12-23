# Design: lean-audit-policy

## Overview

One Talos control-plane patch, `talos/patches/apiserver-audit.yaml`, holds
two documents: a `KubeAuditPolicyConfig` with the policy below, and a
`KubeAPIServerConfig` with the audit-log `extraArgs` (compression in
task 1, retention in task 2). `talos/talconfig.yaml` lists it under
`controlPlane.patches`. CI validates the rendered configs and boots a QEMU
cluster with the patch; the operator's run applies it one control plane at
a time with `task talos:apply -- <node>`. A Prometheus rule on the
apiserver's own `apiserver_audit_event_total` keeps the volume in view.

Technology, locked by this design: the Talos 1.14 `KubeAuditPolicyConfig`
and `KubeAPIServerConfig` documents; talhelper 3.1.17 and
`scripts/talos-genconfig.sh` as today; kube-apiserver's file backend with
lumberjack rotation (`--audit-log-*` flags); bash and yq in
`scripts/ci/talos-validate.sh` and `scripts/ci/talos-upgrade-rehearsal.sh`;
a PrometheusRule with a promtool test.

## Where the policy lives

Talos 1.14 moved the policy out of `cluster.apiServer.auditPolicy` into the
`KubeAuditPolicyConfig` document; the running configs already carry one,
the default single `Metadata` rule. talhelper 3.1.17 parses both documents:
a test render on 2026-12-23 with throwaway secrets replaced the default
rules with the patch's and merged `extraArgs` into `KubeAPIServerConfig`
next to its `image`, and `talosctl validate --mode metal` accepted the
result. So the patch goes in `talos/patches/` with the other control-plane
documents (`controlplane-metrics.yaml`), not in `talos/patches/talosctl/`,
which is for documents talhelper cannot parse.

Rejected: `cluster.apiServer.auditPolicy` in the v1alpha1 document
(deprecated in 1.14, and the generated configs already hold the new
document, so the two would conflict); `talos/patches/talosctl/controlplane/`
(not needed, and a second path to keep in step with the CI rehearsal).

## The policy

What the log held on 2026-12-23, from one rotated file per control plane
(cp-1: 78,216 events in 19 minutes; cp-2: 85,636 in 29 minutes; cp-3:
132,610 in 8 hours):

| Share of cp-1's bytes | Source (the rows overlap) |
| --- | --- |
| about 60% | `kyverno-reports-controller`: reads of Pods, Jobs, ReplicaSets and report objects, writes of `ephemeralreports` and `policyreports`, its Events and its Lease |
| 59% | reads (`get`, `list`, `watch`), nearly all by service accounts |
| 24% | Lease reads and renewals (Cilium, democratic-csi, tuppr, CNPG, the control plane) |
| 6% | Events, mostly Kyverno's |
| about 1% | `/readyz` by `system:anonymous`, OpenAPI |
| half of all events | the `RequestReceived` stage, a copy of each `ResponseComplete` event |

The policy, first match wins:

```yaml
apiVersion: v1alpha1
kind: KubeAuditPolicyConfig
configuration:
  apiVersion: audit.k8s.io/v1
  kind: Policy
  omitStages: [RequestReceived]
  rules:
    # Probes, metrics, OpenAPI and discovery.
    - level: None
      nonResourceURLs: [/healthz*, /livez*, /readyz*, /metrics, /openapi/*, /version, /api, /api/*, /apis, /apis/*]
    # Heartbeats, events, authn and authz reviews.
    - level: None
      resources:
        - {group: coordination.k8s.io, resources: [leases]}
        - {group: "", resources: [events]}
        - {group: events.k8s.io, resources: [events]}
        - {group: authentication.k8s.io}
        - {group: authorization.k8s.io}
    # Argo CD writing its own Applications (status on every reconcile).
    - level: None
      users: [system:serviceaccount:argo:argocd-application-controller]
      resources:
        - {group: argoproj.io, resources: [applications]}
    # Status writes by kubelets and the kube-system controllers.
    - level: None
      userGroups: [system:nodes, system:serviceaccounts:kube-system]
      verbs: [update, patch]
      resources:
        - {group: "", resources: ["*/status"]}
        - {group: apps, resources: ["*/status"]}
        - {group: batch, resources: ["*/status"]}
    # Kyverno refreshing its own webhook configurations, about every 10 s.
    - level: None
      users: [system:serviceaccount:kyverno:kyverno-admission-controller]
      verbs: [update, patch]
      resources:
        - {group: admissionregistration.k8s.io, resources: [mutatingwebhookconfigurations, validatingwebhookconfigurations]}
    # Argo CD's RBAC writes: the body is in git at the synced commit.
    - level: Metadata
      users: [system:serviceaccount:argo:argocd-application-controller]
      verbs: [create, update, patch, delete, deletecollection]
      resources:
        - {group: rbac.authorization.k8s.io}
    # Who granted what.
    - level: RequestResponse
      verbs: [create, update, patch, delete, deletecollection]
      resources:
        - {group: rbac.authorization.k8s.io}
        - {group: certificates.k8s.io, resources: [certificatesigningrequests, certificatesigningrequests/approval, certificatesigningrequests/status]}
    # Shells and tunnels into pods.
    - level: RequestResponse
      resources:
        - {group: "", resources: [pods/exec, pods/attach, pods/portforward]}
    # Secrets and tokens: who and when, never the value.
    - level: Metadata
      resources:
        - {group: "", resources: [secrets, serviceaccounts/token]}
    # People behind service accounts: the tailnet proxy impersonates the
    # tailnet user, but rules match the authenticated identity.
    - level: Metadata
      users:
        - system:serviceaccount:tailscale:operator
        - system:serviceaccount:headlamp:headlamp
        - system:serviceaccount:kube-system:agent-readonly
    # Scanner reports written and read by workloads.
    - level: None
      userGroups: [system:serviceaccounts]
      resources:
        - {group: reports.kyverno.io}
        - {group: wgpolicyk8s.io}
        - {group: aquasecurity.github.io}
    # Reads by workloads, kubelets and the control plane.
    - level: None
      verbs: [get, list, watch]
      userGroups: [system:serviceaccounts, system:nodes]
    - level: None
      verbs: [get, list, watch]
      users: [system:apiserver, system:kube-controller-manager, system:kube-scheduler]
    # Every other write, and every read by a person.
    - level: Metadata
```

The comments in the patch say why, as here; the file links
[docs/talos.md](../../../docs/talos.md) for the rest.

Why this order: the `None` rules for noise come first, so a Lease or an
Event is never logged whoever sends it. The Argo CD RBAC rule comes before
the `RequestResponse` rule, because a policy cannot say "everyone but".
The exec and Secret rules come before the people's service-account rule,
so a shell through the tailnet proxy stays at `RequestResponse` (a
WebSocket exec is a `get` on `pods/exec`). The people's service-account
rule comes before the scanner-report and workload-read `None` rules, which
match every service account. The Secret rule comes before the
workload-read rule, so a service account that lists Secrets is still
logged. The status-write rule comes before the people's rule, so it also
drops status writes by `kube-system/agent-readonly`, forbidden attempts
included; accepted, because that account's RBAC is `view` only. The last rule catches every write and every read by a person who
authenticates directly.

kube-apiserver evaluates the policy before it applies impersonation, so a
rule matches the authenticated user and the event records the
impersonated one in `impersonatedUser`. The tailnet proxy runs in-process
in the Tailscale operator in auth mode
(`platform/tailscale-operator/values.yaml`), Headlamp reads as its own
ServiceAccount for every signed-in user (`platform/headlamp/values.yaml`),
and the agents' kubeconfig is ServiceAccount `kube-system/agent-readonly`
(`platform/agent-access/rbac.yaml`). Without their rule, their reads
would fall into the workload-read `None` rule. The rule has no verb
filter, so a person's write of a scanner report through them is logged
too.

Simulated on the same files (a script that applies these rules to each
event, run on 2026-12-23, `Metadata`-sized; the few `RequestResponse`
events add their bodies):

| Control plane | Today, per day | Kept | Lean, per day | gzip ratio |
| --- | --- | --- | --- | --- |
| cp-1 | about 5.0 GB | 1.9% | about 150 MB | 19 |
| cp-2 | about 4.6 GB | 3.3% | about 170 MB | 15 |
| cp-3 | about 0.36 GB | 4.2% | about 15 MB | 23 |

What remains is mostly Argo CD's writes (patches of every kind it
manages), Secret reads and watches by Grafana, Kyverno, Trivy and Argo CD,
and the kube-system controllers' writes. A day of measurement in task 2
replaces these estimates.

Choices against the issue's and the plan's first draft:

- ConfigMap reads by workload identities are `None`, not `Metadata`.
  ConfigMaps hold no secrets here (secrets live only in SOPS-encrypted
  Secrets, [secrets.md](../../../docs/secrets.md)), and the Grafana
  sidecar's and the control plane's ConfigMap watches were 10 to 20% of
  what remained. ConfigMap writes stay at `Metadata`.
- People's reads are `Metadata`, not `None`. Besides Secrets they were
  about 70 in 29 minutes on cp-2 (the admin certificate and Talos's `talos:admin`)
  and none in 19 minutes on cp-1, and listing objects is what an intruder
  with a stolen kubeconfig does first. #711's OIDC users fall under the
  same rule with no change. The three service accounts people act
  through are logged at `Metadata` for every request, which also logs the
  Tailscale operator's own controller reads (its watches of the objects
  it manages). The simulation above did not
  include them; task 2's measurement does, and lists their share.
- Argo CD's RBAC writes are `Metadata`. At `RequestResponse` they would
  add about 40 MB a day on cp-1 (about 110 RBAC patches in 19 minutes,
  each with its object), and the content is the git commit Argo CD synced.
- `pods/exec`, `attach` and `portforward` are `RequestResponse` as the plan
  says. The command is in the request URI, which `Metadata` already logs;
  the higher level costs nothing, as these requests carry no body.

Rejected:

- Logging only writes (`None` for every read): a bulk read of Secrets, the
  first move of most intruders, would leave no trace.
- `Request` for Secret writes: the body is the secret value, and the log
  is readable by anyone with `os:admin` on the Talos API.
- Upstream examples (GKE's or kube-up's policy): they keep most reads at
  `Metadata` and target clusters with a log shipper; they would leave most
  of today's volume.
- A per-namespace allow-list: every new app would need a policy change and
  a rolling apiserver restart.

## Rotation and retention

kube-apiserver rotates with lumberjack: a new file at `maxsize` MB, at most
`maxbackup` old files, none older than `maxage` days by the timestamp in
the name. With `--audit-log-compress` each rotated file is gzipped, and
lumberjack compresses existing plain backups too: the ten current files
are compressed once the restarted apiserver writes its first event.

- Task 1 adds `audit-log-compress: "true"` and keeps Talos's defaults for
  the rest (`maxage` 30, `maxbackup` 10, `maxsize` 100). With the lean
  policy, ten files hold about six days on cp-2 and longer elsewhere.
- Task 2 measures for at least 24 hours and sets, in the same patch:
  `audit-log-maxsize: "100"`,
  `audit-log-maxage: "30"` and `audit-log-maxbackup: "<n>"` with
  `n = ceil(1.25 x 30 x D / 104.8576)`, where `D = max D_node` is the
  largest measured audit volume of the three control planes in MB a day
  ([Regression alert](#regression-alert)) and 104.8576 is `maxsize` 100
  MiB in MB. With the simulated 170 MB, `n` is 61. The PR shows the budget
  check: `n x C + 100 MiB <= 1 GiB`, where `C` is the largest compressed
  backup from `talosctl ls -l` (about 7 MB at the simulated ratio, so
  about 0.53 GB).
- If `D` comes out above 200 MB, task 2 adds `None` rules for the top
  talkers from the measurement first, and measures again.

`talos-validate.sh` gets the values as invariants, so a later change has
to change the check too.

Rejected: a smaller `maxsize` (more files for the same bytes, no gain); a
larger disk budget (image garbage collection starts at 70% of the eMMC,
`talos/patches/kubelet-image-gc.yaml`, and cp-3 had 9.7 GB free);
`--audit-log-mode=batch` (fewer writes of the same bytes; not needed at
this volume, and it can drop events under load).

## What can still read it

The directory is `0700` and the files `0600`, owned by 65534, with the
SELinux label `kube_log_t`. node-exporter (hostPath `/`, uid 65534, the
log's owner), democratic-csi's node plugin (hostPath `/`, `SYS_ADMIN`) and
the privileged agents Cilium and Tetragon can open the file. None of them
is configured to, and SELinux is permissive until #737. Vector mounts
`/var/log/` but runs as uid 0 with every capability dropped, so the modes
keep it out. Requirement 6.1 therefore checks configuration: no source
names the path, and the set of workloads with a hostPath at or above it
stays exactly these three.

## Regression alert

The apiserver counts what it writes: `apiserver_audit_event_total`,
scraped by kube-prometheus-stack (`job="apiserver"`, one series per
control plane). Over the 24 hours to 2026-12-23 12:00Z it was 5.5 million
on cp-1, 2.9 million on cp-2 and 0.46 million on cp-3.

Bytes per event differ per node, so the threshold uses the largest. After
task 1 every backup is gzipped, so `talosctl ls -l` sizes are compressed
bytes and cannot give the volume. Lines and the rotation size can: each
line is one event, and each backup was rotated at `maxsize`, 104,857,600
bytes. Per control plane, after task 1's apply on that node:

- `B_node = 104857600 / L_node` when a backup starts after the apply,
  where `L_node` is the line count of the newest such backup:
  `talosctl -n <ip> read /var/log/audit/kube/<backup>.log.gz | gunzip -c | wc -l`
  (its first line's `stageTimestamp`, read with `gunzip -c | head -1 | jq
  -r .stageTimestamp`, tells whether it starts after the apply).
- Otherwise, as on cp-3, which rotates about once a week with the lean
  policy: bytes divided by lines of the current file's events since the
  apply, `talosctl -n <ip> read /var/log/audit/kube/kube-apiserver.log |
  jq -c 'select(.stageTimestamp >= "<apply-utc>")' | wc -c -l`.
- `D_node = B_node x increase(apiserver_audit_event_total{job="apiserver", instance="<ip>:6443"}[24h]) / 1e6`,
  in MB a day, over a 24-hour window that starts after the apply.

The threshold is `T = floor(200e6 / max(B_cp-1, B_cp-2, B_cp-3))`.
With today's default policy, `B` is about 910 bytes on cp-1, 1,560 on
cp-2 and 790 on cp-3, so `T` would be 128,205. The lean policy changes the
event mix, so task 2 computes `B_node` and `D_node` from its own
measurement, records the three pairs in its PR and sets `T` in the
expression and the summary. `talosctl ls -l` stays the source for `C` and
the 1 GiB sum only.

In `platform/kube-prometheus-stack/routes/audit-records.yaml`, a new group
`audit.apiserver`:

```yaml
- alert: KubeAuditLogVolumeHigh
  expr: sum by (instance) (increase(apiserver_audit_event_total{job="apiserver"}[1d])) > <T>
  for: 1h
  labels: {severity: warning, action: review}
  annotations:
    runbook_url: https://github.com/ned-si/homelab/blob/main/docs/runbooks/alerts/KubeAuditLogVolumeHigh.md
    summary: "{{ $labels.instance }} wrote over <T> audit events in 24 hours, about 200 MB"
```

The runbook: list the top talkers of the current file
(`talosctl -n <ip> read /var/log/audit/kube/kube-apiserver.log | jq -r
'[.user.username, .verb, .objectRef.resource] | @tsv' | sort | uniq -c |
sort -rn | head -20`), then either fix the chatty client or add a `None`
rule to the patch through a PR.

Review, not a page: a noisy log costs eMMC wear over weeks, and nothing
breaks in the meantime. Rejected: an alert on the file sizes (Talos
exposes no metric for them, and a reader is what the threat model rejects).

## CI

`scripts/ci/talos-validate.sh`, on each control-plane config, with
`doc_of` and yq:

- `KubeAuditPolicyConfig` exists, `omitStages` contains `RequestReceived`.
- The rendered `configuration.rules` equal the rules in
  `talos/patches/apiserver-audit.yaml` (`yq` compare of both as JSON).
  This catches a talhelper that appends the patch's rules after Talos's
  default `Metadata` rule instead of replacing it.
- Every rule at `Request` or `RequestResponse` has a non-empty `resources`
  list; each entry names a group other than the core group, or names its
  resources; no entry names `secrets`, `serviceaccounts/token`,
  `configmaps` or `*`.
- A rule matches core `R` when it has no `resources` and no
  `nonResourceURLs`, or one of its `resources` entries has group `""` (or
  no group) and `resources` absent, `*`, `R`, or a `<resource>/*` or
  `*/<subresource>` pattern that covers `R`. Filters on `users`,
  `userGroups` and `verbs` are ignored. For `R` = `secrets` and for `R` =
  `serviceaccounts/token`, the first matching rule has level `Metadata`.
- The Argo CD rule (users
  `system:serviceaccount:argo:argocd-application-controller`, group
  `rbac.authorization.k8s.io`, level `Metadata`, verbs exactly `create`,
  `update`, `patch`, `delete`, `deletecollection`) comes before the first
  `RequestResponse` rule on that group.
- A `RequestResponse` rule lists `pods/exec`, `pods/attach` and
  `pods/portforward` in the core group, and comes before the people's
  service-account rule.
- The people's service-account rule (level `Metadata`, users exactly the
  three service accounts, no `verbs`, no `resources`) comes before every
  `None` rule that has `system:serviceaccounts` as an element of
  `userGroups`.
- The last rule is exactly `{level: Metadata}`.
- `KubeAPIServerConfig` `extraArgs` has `audit-log-compress: "true"`
  (task 1), and `audit-log-maxage: "30"`, `audit-log-maxsize: "100"` and
  the chosen `audit-log-maxbackup` (task 2).

`scripts/ci/talos-upgrade-rehearsal.sh`: the patch joins `PATCHES_CP`, and
a new `audit` check runs after `smoke`. With the admin kubeconfig it
creates a Secret, a ConfigMap and a RoleBinding in namespace `smoke` and
runs `kubectl get pods -n smoke`, waits 5 seconds, reads the control
plane's `/var/log/audit/kube/kube-apiserver.log` with `talosctl read`, and
fails unless, with jq:

- the Secret's `create` event has `level` `Metadata` and no
  `requestObject` or `responseObject`;
- the RoleBinding's `create` event has `level` `RequestResponse` and a
  `requestObject`;
- the ConfigMap's `create` and the admin's `list pods` are there;
- no event has `stage` `RequestReceived` or `objectRef.resource` `leases`;
- `talosctl get staticpods kube-apiserver -o yaml | grep -q --
  '--audit-log-compress=true'` succeeds, so the flag reached the static
  pod; task 2 adds the same `grep` for `--audit-log-maxage=30`,
  `--audit-log-maxsize=100` and `--audit-log-maxbackup=<n>`.

The change to `talos/patches/` and to the script both plan a rehearsal,
so the `talos-upgrade` job runs on the PR; it boots kube-apiserver with
the policy, which refuses to start on an invalid one.

## Rollout

Task 1 and task 2 are **live**: each merge changes the configs `main`
renders, and `talos-drift` reports every control plane as drifted until it
is applied. Weekdays 09:00-16:59 Zurich, the same day as the merge. Per
[talos.md, Commands](../../../docs/talos.md#commands):

0. `kubectl --request-timeout=10s get talosupgrade cluster`. Expected:
   `PHASE` `Pending` or `Completed`. Any other phase: tuppr is rolling an
   upgrade and could reboot a node while another node's apiserver
   restarts; stop and wait for it to finish.
1. `task talos:etcd-snapshot`. Expected: `ls -l` of the new
   `~/homelab-backups/etcd/talos-<utc>.db`.
2. `talosctl -n 192.168.1.247,192.168.1.238,192.168.1.239 ls -l /var/log/audit/kube`
   into the PR (the before).
3. For each control plane, cp-3 (`192.168.1.239`), then cp-2
   (`192.168.1.238`), then cp-1 (`192.168.1.247`):
   1. `scripts/maintenance-silence.sh node/<node> 30m "lean-audit-policy task <n>, PR #<pr>"`.
   2. `kubectl cordon <node>`.
   3. `task talos:apply -- <node>`. Expected: talosctl prints that the
      configuration was applied without a reboot. A prompt or message
      about a reboot: stop, uncordon, and ask the operator.
   4. Within 5 minutes, `kubectl --request-timeout=10s --server
      https://<ip>:6443 get --raw /readyz` prints `ok`, and
      `talosctl -n <ip> read /system/config/kubernetes/kube-apiserver/auditpolicy.yaml`
      shows the new rules. Otherwise: [Rollback](#rollback).
   5. `kubectl uncordon <node>`; `scripts/maintenance-silence.sh --expire <id>`.
4. Run `talos-drift` by hand ([talos.md, Drift check](../../../docs/talos.md#drift-check)).
   Expected: `talos-drift: 0 node(s) differ from main`.
5. After 24 hours, per control plane, the reads of
   [Regression alert](#regression-alert) (`L_node`, or the bytes and lines
   since the apply, and the 24-hour `increase`) and the `ls -l` for `C`
   and the 1 GiB sum, into the PR or the issue.

cp-3 first: it writes the least, so a policy that breaks its apiserver
costs the least. The kube-apiserver restart is a static-pod restart that
Talos does on its own after the config changes; Talos 1.14 applies
configuration without a reboot, and none of the settings "that might need
a reboot" (etcd, environment, kernel modules, encryption keys, workload
isolation) is touched.

## Rollback

- Before the merge: nothing reached a node; close the PR.
- One node's apiserver does not come back within 5 minutes of the apply:
  from a worktree at the merge's parent commit, `task talos:apply --
  <node>` (the old policy), check `/readyz`, uncordon, and stop the
  rollout. Open a revert PR (`git revert <merge-sha>` on branch
  `revert/lean-audit-policy-task-<n>`) and merge it with
  `scripts/pr-merge.sh <pr>`. Then, from `main`, `task talos:apply --
  <node>` on every control plane already applied, in the rollout order,
  and run `talos-drift` by hand. Expected:
  `talos-drift: 0 node(s) differ from main`. The other control planes keep
  serving the API through the VIP and the `kubernetes` Service meanwhile.
- After the rollout, the policy loses something needed: revert the PR,
  merge, and apply each control plane in the order above. The default
  policy comes back; the compressed backups stay readable with `gunzip`.

## Docs

In task 1, `docs/talos.md`, "Machine config": a bullet for the audit
policy (what is logged at which level, the patch file) and, under
"Validation", the new invariants and the rehearsal's audit check.

In the closing task:

- `docs/talos.md`: a section "Audit log": where it is, its modes and
  owner, the retention and budget, how to read it (`talosctl -n <ip> ls -l /var/log/audit/kube`,
  `talosctl -n <ip> read /var/log/audit/kube/<file>.gz | gunzip | jq ...`),
  and in "Why it is like this" the policy's decisions and rejected options
  from this design.
- `docs/threat-model.md`: "The LAN" control ("the apiserver audit log is
  on") names the lean policy and the 30 days; the residual "the audit log
  stays on each control plane's eMMC" stays, and next to it the residual
  of [What can still read it](#what-can-still-read-it); "Planned" loses "central logs
  including the audit log"; the decision "No reader of the Kubernetes audit
  log" stays as it is.
- `docs/runbooks/alerts/KubeAuditLogVolumeHigh.md`, its row in the alerts
  index and in the review table of `docs/sre.md` come with task 2.

## Verification

| Requirement | Check | When |
| --- | --- | --- |
| 1.1-1.7, 2.1, 3.1, 5.1 | `scripts/ci/talos-validate.sh` invariants | every PR (`talos` job) |
| 1.1, 1.2, 1.5, 1.6, 2.1-2.3, 5.2 | the rehearsal's `audit` check | task 1's PR (`talos-upgrade` job) |
| 2.2, 2.3 | `talosctl read` of the live log on cp-1: no Lease, Event or `RequestReceived` event in the last 1,000 lines | task 1, after the apply |
| 2.4, 3.2, 3.3 | `B_node` and `D_node` per control plane from lines and the 24-hour `increase`; `talosctl ls -l` for `C`; the computed `maxbackup` and budget | task 2's PR |
| 3.3 | `talosctl ls -l`: the sum of sizes under 1 GiB per control plane | closing task, and any time after |
| 4.1, 4.2 | promtool cases (fires above the threshold for 1 h, not at it, not for 59 min); the `routes.txt` line | task 2's PR |
| 5.3 | the apply output and `/readyz` per node | tasks 1 and 2 |
| 5.4 | `talos-drift` by hand after each rollout | tasks 1 and 2 |
| 5.5 | the [Rollback](#rollback) steps, then `talos-drift` by hand | tasks 1 and 2, only on a failed apply |
| 6.1 | the `grep`, the hostPath list | closing task |
| 6.2 | the doc review | closing task |
