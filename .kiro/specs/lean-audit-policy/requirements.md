---
kind: change
status: active
created: 2026-12-23
issue: 736
---
# Requirements: lean-audit-policy

## Introduction

Every control plane runs the Talos default audit policy: one rule,
`level: Metadata` for every request, every stage. Issue #736 asks for a
lean policy that drops read-only system traffic, keeps Secrets at
`Metadata` and RBAC changes with their bodies.

Read on 2026-12-23 (Talos v1.14.8 on the nodes, v1.14.9 pinned in
`talos/talconfig.yaml`; Kubernetes v1.37.4):

- kube-apiserver runs with
  `--audit-policy-file=/system/config/kubernetes/kube-apiserver/auditpolicy.yaml`,
  `--audit-log-path=/var/log/audit/kube/kube-apiserver.log`,
  `--audit-log-maxage=30`, `--audit-log-maxbackup=10` and
  `--audit-log-maxsize=100`, on the eMMC (`/var`, 29 GB).
- cp-1 and cp-2 each rotate a 100 MB file every 20 to 35 minutes: about
  5.0 and 4.6 GB a day (`talosctl ls -l /var/log/audit/kube`). cp-3 writes
  about 0.36 GB a day. The ten backups cover about 5 hours on cp-1 and
  cp-2, and 3 days on cp-3, against the 30 days `maxage` intends.
- The audit log is about a tenth of what cp-1 and cp-2 write to their
  eMMC (48 and 47 GB in the last 24 hours, `node_disk_written_bytes_total`).
  Wear steps are 5 (cp-1), 5 (cp-2), 4 (cp-3) and 1 (w-1) of 11
  (`node_emmc_life_time_estimate`); #738 tracks the wear trend.
- Kyverno's reports controller makes about 60% of cp-1's audit bytes, and
  the `RequestReceived` stage doubles every event.

Decided already: the audit log stays on each control plane and nothing
reads or ships it. A reader of every API request is a bigger target than
what it protects ([threat model, "Why it is like this"](../../../docs/threat-model.md#why-it-is-like-this);
built and reverted in #2124 and #2129). The issue's "shipped to the log
store" is dropped for that reason. The decision is revisited only if Talos
exposes audit events without a node change or a privileged reader.

This spec ships one Talos control-plane patch with a lean policy and
compressed rotation, sets the retention from a day's measurement so that
30 days fit, and adds a review alert for a regression. Non-goals are under
[Out of scope](#out-of-scope).

## Glossary

- **Audit log**: the files under `/var/log/audit/kube/` on each control
  plane, written by kube-apiserver, one JSON event per line.
- **Audit policy**: the `audit.k8s.io/v1` `Policy` in Talos's
  `KubeAuditPolicyConfig` document. Rules are evaluated in order; the
  first match sets the level.
- **Level**: `None` (not logged), `Metadata` (who, what, when, the URI and
  the response code, no bodies), `Request` (plus the request body),
  `RequestResponse` (plus the response body).
- **Stage**: the point at which an event is written: `RequestReceived`,
  `ResponseStarted` (long-running requests only), `ResponseComplete`,
  `Panic`.
- **Workload identity**: a service account (`system:serviceaccounts`)
  other than the three people act through (see Person), a kubelet (`system:nodes`) or a control-plane component
  (`system:apiserver`, `system:kube-controller-manager`,
  `system:kube-scheduler`).
- **Person**: an identity a person uses: the Talos admin certificate
  (`admin`, group `system:masters`), Talos's own `talos:admin` client, the
  OIDC users that #711 adds, and the three service accounts people act
  through: `tailscale/operator` (the tailnet API server proxy, which
  impersonates the tailnet user), `headlamp/headlamp` and
  `kube-system/agent-readonly`. Policy rules match the authenticated
  identity, not the impersonated one, so these three are named in the
  policy.
- **Audit volume**: bytes of audit log written per control plane per UTC
  day, before compression.

## Requirements

### Requirement 1: The log keeps what an investigation needs

**User story:** As the operator, I want the audit log to show who touched
Secrets, who granted access and who opened a shell, so that a compromise
can be reconstructed afterwards.

#### Acceptance criteria

1. WHEN any identity reads, lists, watches or writes a Secret or requests
   a service-account token, THE apiserver SHALL log it at `Metadata`, never
   with a request or response body. (`scripts/ci/talos-validate.sh`
   invariant: the first rule matching core `secrets` and the first
   matching core `serviceaccounts/token` are `Metadata`; the rehearsal's
   audit check creates a Secret and finds its event at `Metadata` without
   `requestObject`)
2. WHEN an identity other than Argo CD's application controller creates,
   changes or deletes a Role, ClusterRole, RoleBinding, ClusterRoleBinding
   or CertificateSigningRequest, THE apiserver SHALL log it at
   `RequestResponse`. (rehearsal audit check: a RoleBinding created by the
   admin is logged with `requestObject`)
3. WHEN Argo CD's application controller writes an RBAC object, THE
   apiserver SHALL log it at `Metadata`: the body is in git at the synced
   commit. (`talos-validate.sh` invariant: the Argo CD rule, write verbs
   only, precedes the first `RequestResponse` rule on
   `rbac.authorization.k8s.io`)
4. WHEN anyone execs into, attaches to or port-forwards to a pod, THE
   apiserver SHALL log it at `RequestResponse`. (`talos-validate.sh`
   invariant: a `RequestResponse` rule lists `pods/exec`, `pods/attach`
   and `pods/portforward`)
5. WHEN any identity writes any object not dropped by Requirement 2, THE
   apiserver SHALL log it at `Metadata`. (`talos-validate.sh` invariant:
   the last rule is exactly `{level: Metadata}`; rehearsal audit check: a
   ConfigMap created by the admin is logged)
6. WHEN a person reads any object, THE apiserver SHALL log it at
   `Metadata`, including reads through the tailnet proxy, Headlamp and the
   agents' kubeconfig. (`talos-validate.sh` invariants: the last rule is
   exactly `{level: Metadata}`, and the rule for the three service
   accounts people act through precedes every `None` rule that has
   `system:serviceaccounts` as an element of `userGroups`; rehearsal audit
   check: a `kubectl get pods` by the admin is logged)
7. No rule at `Request` or `RequestResponse` SHALL match Secrets, service
   account tokens or ConfigMaps: each such rule lists its resources, and a
   core-group entry names them one by one. (`talos-validate.sh` invariant)

### Requirement 2: Routine traffic is not logged

**User story:** As the operator, I want the controllers' routine traffic
out of the log, so that it stops wearing the eMMC and 30 days fit.

#### Acceptance criteria

1. THE policy SHALL omit the `RequestReceived` stage. (`talos-validate.sh`
   invariant; rehearsal audit check: no event with that stage)
2. THE apiserver SHALL log at `None`: health, metrics, OpenAPI, version and
   discovery paths; Leases; Events; token and access reviews; Kyverno and
   Trivy reports handled by workload identities; Argo CD's application controller writing Applications;
   status writes by kubelets and `kube-system` controllers; Kyverno's
   admission controller refreshing its own webhook configurations.
   (rehearsal audit check: no Lease event; live read on cp-1 after task 1)
3. WHEN a workload identity reads, lists or watches an object that is not
   a Secret or a token, THE apiserver SHALL log it at `None`. (rehearsal
   audit check; live read)
4. WHILE the lean policy is applied, THE audit volume of each control plane
   SHALL stay under 200 MB a day. (task 2: `D_node` per control plane
   over 24 hours, [design, Regression alert](design.md#regression-alert);
   afterwards Requirement 4)

### Requirement 3: Thirty days fit on the eMMC

**User story:** As the operator, I want 30 days of audit log on each
control plane within a fixed disk budget, so that an incident a few weeks
old can still be traced.

#### Acceptance criteria

1. THE apiserver SHALL gzip every rotated audit file
   (`--audit-log-compress`). (`talos-validate.sh` invariant; live
   `talosctl ls` shows `.gz` backups)
2. THE retention SHALL keep 30 days (`--audit-log-maxage=30`), with
   `--audit-log-maxbackup` set from the measured audit volume so that the
   file count does not cut retention below 30 days. (task 2's measurement
   in its PR; `talos-validate.sh` invariant)
3. THE audit log of each control plane SHALL take at most 1 GiB of the
   eMMC: `maxbackup` times the largest compressed backup plus `maxsize`.
   (task 2's computation from its measurement; afterwards the sum of
   `talosctl -n <ip> ls -l /var/log/audit/kube`, the check the area spec
   keeps)

### Requirement 4: A regression is visible

**User story:** As the operator, I want to know when a new controller
makes the log noisy again, so that the eMMC budget holds without
checking by hand.

#### Acceptance criteria

1. WHEN one control plane's apiserver writes more audit events in 24
   hours than 200 MB at the largest measured bytes per event of the three
   control planes ([design, Regression alert](design.md#regression-alert)),
   `KubeAuditLogVolumeHigh` (`severity: warning`, `action: review`) SHALL
   fire after 1 hour, with a runbook that finds the top talker.
   (`tests/prometheus/audit_test.yaml`; `tests/alertmanager/routes.txt`)
2. The alert SHALL not page: it reaches the review table of
   [sre.md](../../../docs/sre.md#paging). (`routes.txt` routes it to
   `null`)

### Requirement 5: The rollout breaks nothing

**User story:** As the operator, I want the policy proven before it
reaches a node and rolled out one control plane at a time, so that an
apiserver that does not start costs one node, not the cluster.

#### Acceptance criteria

1. THE `talos` CI job SHALL render the patch into every control-plane
   config and `talosctl validate --mode metal` SHALL accept it.
   (`scripts/ci/talos-validate.sh`)
2. THE `talos-upgrade` CI job SHALL boot a QEMU cluster with the patch and
   pass its audit check before the merge. (`scripts/ci/talos-upgrade-rehearsal.sh`;
   the job runs because `talos/patches/` and the script change)
3. WHEN the patch is applied to a control plane, THE node SHALL not
   reboot, and its apiserver SHALL answer `/readyz` before the next node is
   applied. (the `talosctl apply-config` output; `kubectl --server
   https://<node-ip>:6443 get --raw /readyz` prints `ok`)
4. WHEN the patch is merged and applied, `TalosConfigDrift` SHALL be clear
   for every node by the next run of `talos-drift`. (the CronJob's log)
5. IF a node's apiserver does not come back within 5 minutes, THEN the
   operator SHALL apply the previous config to that node, stop the
   rollout, revert the merge, and re-apply every control plane already
   applied, so no node is left on the new config
   ([design, Rollback](design.md#rollback); `talos-drift` by hand reports
   0 nodes differing).

### Requirement 6: The log stays local

**User story:** As the operator, I want the decision not to ship the log
written down where it applies, so that nobody rebuilds the reader by
accident.

#### Acceptance criteria

1. No component SHALL be configured to read `/var/log/audit/kube/`: no
   Vector source names it, and the only workloads with a hostPath at or
   above it are `democratic-csi/iscsi-democratic-csi-node` (`/`),
   `logging/vector` (`/var/log/`) and
   `monitoring/kube-prometheus-stack-prometheus-node-exporter` (`/`)
   ([design, What can still read it](design.md#what-can-still-read-it)).
   (closing task: `grep -rn 'audit/kube' platform/ apps/ infrastructure/`
   prints nothing; `kubectl get ds,deploy,sts -A -o json | jq -r '.items[]
   | .metadata.namespace + "/" + .metadata.name + " " +
   (.spec.template.spec.volumes[]? | select(.hostPath) | .hostPath.path |
   select(. == "/" or . == "/var" or . == "/var/" or . == "/var/log" or .
   == "/var/log/" or startswith("/var/log/audit")))' | sort` prints
   exactly those three lines)
2. `docs/talos.md` SHALL describe the policy, the retention and how the
   operator reads the log with `talosctl`; `docs/threat-model.md` SHALL
   state the 30-day local log and drop "central logs including the audit
   log" from its planned controls. (the closing task's review)

## Decided defaults

No operator questions are open.

| Topic | Default | Reason |
| --- | --- | --- |
| Where | `talos/patches/apiserver-audit.yaml`, control planes only, through `scripts/talos-genconfig.sh` | Talos 1.14 holds the policy in `KubeAuditPolicyConfig`; `talosctl machineconfig patch` replaces its rules and merges `KubeAPIServerConfig` `extraArgs` (rendered and validated locally on 2026-12-25) |
| Secrets and tokens | `Metadata` for every verb and identity | Who read which Secret is the signal; the body is the secret |
| RBAC and CSRs | `RequestResponse`, except Argo CD's own RBAC writes at `Metadata` | What was granted matters; Argo applies what git holds |
| Reads | `None` for workload identities, `Metadata` for people, including the three service accounts people act through | Workload reads are most of the volume; people's reads are few and are what an intruder with a stolen credential does |
| Stage | `RequestReceived` omitted | It doubles every event and adds only the start time |
| Compression | `--audit-log-compress` | JSON audit events compress 14 to 23 times (gzip of the simulated output, 2026-12-23) |
| Retention | `maxage` 30, `maxsize` 100, `maxbackup` from task 2's measurement | 30 days is the intent of today's `maxage`; the count must not cut it short |
| Disk budget | 1 GiB per control plane | Today's footprint (about 1.1 GB); image GC starts at 70% of the 29 GB eMMC |
| Regression | `KubeAuditLogVolumeHigh`, review | Deterministic; nobody has to act at once |
| Shipping | Rejected | The threat-model decision; revisited only if Talos exposes audit events without a node change or a privileged reader |
| Rollout | One control plane at a time, weekdays 09:00-16:59 Zurich, etcd snapshot first | Node work rules; the apiserver restarts in place |

## Out of scope

- Shipping the log or any reader of it (the threat-model decision).
- A `kube-token` decoy or any signal on a read of a decoy Secret: they need
  a reader.
- The eMMC wear trend and NVMe (#738), and the other 90% of eMMC writes.
- Argo CD patching unchanged objects on every reconcile (about 400
  CiliumNetworkPolicy patches in 19 minutes on cp-1): logged at
  `Metadata` as writes; the cause is #2852.
- Webhook audit backends and dynamic audit sinks.
