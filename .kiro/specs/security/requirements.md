---
kind: area
status: living
created: 2026-12-08
---
# Requirements: security

## Introduction

What keeps a workload from doing harm, and what notices when one tries:
admission policy (Kyverno and Pod Security), workload hardening, runtime
detection (Tetragon), network policies, canaries, pentests, vulnerability
scanning and the supply chain. Every control comes from a published
framework or an upstream library where one exists, and names its check. The
requirements of the parts still on a change spec arrive when it closes.
Detail: [docs/architecture.md](../../../docs/architecture.md#admission-policy-kyverno)
(admission policy sections), [docs/threat-model.md](../../../docs/threat-model.md),
[docs/networking.md](../../../docs/networking.md#network-policy),
[docs/observability.md](../../../docs/observability.md#runtime-tetragon),
[docs/assurance-case.md](../../../docs/assurance-case.md).

Non-goals:
- Identity, sessions, OTP and secrets: [access-identity](../access-identity/requirements.md).
- The security headers of the public edge and the weekly DAST:
  access-identity Requirement 6.
- A policy or runtime UI (Policy Reporter UI, Tetragon UI): Grafana is the view.

## Glossary

- **Vendored policy**: an upstream policy file copied unchanged into this
  repository at a pinned upstream commit, listed with its sha256 in a
  `SOURCE` file.
- **Expected finding**: a policy result that is correct and accepted, such as
  the privileged democratic-csi node pods, declared as a Kyverno
  `PolicyException`.
- **Critical detection**: a Tetragon event mapped to MITRE ATT&CK T1611
  (Escape to Host), T1068 (Exploitation for Privilege Escalation),
  T1547.006 (Kernel Modules and Extensions) or T1014 (Rootkit, an
  unexpected BPF program load).
- **Allow-list**: a CiliumNetworkPolicy with rules in both directions and
  `enableDefaultDeny: {ingress: false, egress: false}`: it allows and denies
  nothing until the namespace's switch turns default-deny on.
- **Would-be drop**: a flow to or from a pod selected by an allow-list that no
  rule of the allow-list covers.
- **Restricted set**: the six vendored Kyverno policies under
  `pod-security-vpol/restricted`: `disallow-capabilities-strict`,
  `disallow-privilege-escalation`, `require-run-as-nonroot`,
  `restrict-seccomp-strict` and `restrict-volume-types` in Audit, and
  `require-run-as-non-root-user` in Deny; with the baseline policies they
  check what Pod Security `restricted` checks.
- **Flip**: the pull request that sets one namespace's
  `pod-security.kubernetes.io/enforce` label to `restricted`.
- **Non-root profile** and **root profile**: the two container security
  contexts of [architecture.md](../../../docs/architecture.md#workload-hardening);
  the root profile is for an image that cannot start non-root.
- **Gap**: a `pod-hardening` check that a container does not meet, listed in
  `ci/pod-hardening-gaps.txt` with its reason.
- **Operator-built Pod**: a Pod an operator creates from a custom resource or
  from code, not from a pod template in git (CloudNativePG instances and
  Jobs, the Barman Cloud sidecar, Prometheus and Alertmanager, tuppr's Jobs).

## Requirements

### Requirement 1: Admission policy from upstream, the same in CI and the cluster

**User story:** As the operator, I want the cluster to refuse what CI
refuses and report the rest, so that a workload breaking the Pod Security
Standards is known before it runs.

#### Acceptance criteria

1. THE cluster SHALL run Kyverno as the infrastructure Application
   `kyverno` (namespace `kyverno`, Pod Security `restricted`), with the
   admission, reports and cleanup controllers (the cleanup controller runs
   the `DeletingPolicy` `delete-shutdown-pods`) and the background
   controller off. (`infrastructure/kyverno/values.yaml`)
2. THE in-cluster policies SHALL be the files CI runs over `deploy/`:
   `policies/kyverno/upstream/` (the `kyverno/policies` sets
   `pod-security-vpol/baseline`, `pod-security-vpol/restricted` and a listed
   subset of `best-practices-vpol`, vendored unchanged at one commit) and the
   homelab policies in `policies/kyverno/`. (`scripts/vendor-upstream.sh
   --check` in `scripts/ci/kyverno.sh`)
3. THE policies in `BLOCKING` of `scripts/ci/kyverno.sh` SHALL fail CI over
   `deploy/` and the rendered Helm apps, and SHALL run with
   `validationActions: [Deny]` in the cluster; every other policy SHALL run
   in Audit. (`scripts/ci/kyverno.sh`; the patches of
   `infrastructure/kyverno-policies/kustomization.yaml`)
4. WHEN Kyverno is down, slow or not yet started, THE creation of pods SHALL
   NOT wait on it or fail: every webhook fails open with a 3 s timeout and
   skips `kube-system`, `argo`, `cilium`, `kyverno` and `tailscale`.
   (`infrastructure/kyverno/values.yaml`; the check in
   [architecture.md](../../../docs/architecture.md#admission-policy-kyverno))
5. EVERY expected finding SHALL be a `PolicyException` in
   `policies/kyverno/exceptions/` with a `homelab/reason` annotation, also
   passed to the CI run, so that a failing result is an unexpected one.
   (`scripts/ci/kyverno.sh`)
6. EVERY ValidatingPolicy SHALL show `status.conditionStatus.ready: true`:
   the reports controller SHALL be granted read on every resource a policy
   matches that the chart does not grant (`pods/ephemeralcontainers` for the
   Pod Security policies and `disallow-latest-tag`, the resources of
   `check-deprecated-apis`), or the policy reports nothing.
   (`reportsController.rbac.clusterRole.extraResources` in
   `infrastructure/kyverno/values.yaml`; `kubectl get validatingpolicies`)

### Requirement 2: The posture on the Security dashboard

**User story:** As the operator, I want the policy results in Grafana, so
that I see the posture without reading custom resources.

#### Acceptance criteria

1. THE reports controller SHALL write `wgpolicyk8s.io/v1alpha2`
   `PolicyReport`s for every namespace from an hourly background scan, and
   kube-state-metrics SHALL expose their summaries as
   `kyverno_policyreport_summary`. (`customResourceState` in
   `platform/kube-prometheus-stack/values.yaml`,
   `tests/test_ksm_policyreport.py`)
2. THE Homelab / Security dashboard SHALL show failing results by policy and
   by namespace and the background scans.
   (`dashboards/homelab-security.json`, row "Admission policy";
   `tests/test_dashboards.py`)
3. Audit results SHALL NOT notify; WHEN the newest report is older than
   3 hours, `KyvernoReportsStale` SHALL fire (`action: review`).
   (`routes/kyverno-alerts.yaml`, `tests/prometheus/kyverno_test.yaml`)

### Requirement 3: Controls mapped to frameworks

**User story:** As a reader of the public repo, I want each control traced
to a published framework, so that the posture is checkable rather than
asserted.

#### Acceptance criteria

1. EACH Kyverno policy SHALL map to a CIS Kubernetes Benchmark section 5
   control, a NIST SP 800-190 countermeasure or a section of the NSA/CISA
   Kubernetes Hardening Guide, and to a NIST CSF 2.0 subcategory.
   (`policies/kyverno/upstream/controls.yaml`)
2. EACH Tetragon policy SHALL map to a MITRE ATT&CK technique and to NIST
   CSF 2.0 DE.CM-09. (`platform/tetragon/policies/controls.yaml`)
3. IF a policy has no mapping, a mapping names a missing policy, or an ID is
   malformed, THEN CI SHALL fail. (`tests/test_security_controls.py`)
4. `docs/threat-model.md` SHALL list the controls per trust boundary and link
   the mapping files.
   ([threat-model.md](../../../docs/threat-model.md#controls-mapped-to-frameworks))

### Requirement 4: Runtime detection pages only on critical detections

**User story:** As the operator, I want process and kernel events from every
node, and my phone to ring only when a container tries to take the node.

#### Acceptance criteria

1. THE cluster SHALL run Tetragon on every node (namespace `tetragon`, Pod
   Security `privileged` with its reason) with the upstream library policies
   of `platform/tetragon/policies/`, vendored unchanged at the chart's
   commit. (`scripts/vendor-upstream.sh --check`)
2. IF a vendored TracingPolicy has an enforcement action (`Sigkill`,
   `Override`, `Signal`, `NotifyEnforcer`), THEN CI SHALL fail.
   (`tests/test_security_controls.py`)
3. Tetragon SHALL export every policy event and every process exec in a pod
   as JSON on stdout, which the log pipeline collects, except the fixed noise
   of `exportDenyList` (the metrics still count it), with the export file
   on tmpfs, 10 MiB and two rotated copies, and metrics labelled
   `namespace`, `workload` and `binary` only. (`platform/tetragon/values.yaml`)
4. WHEN a critical detection occurs outside the allowlists, THE system SHALL
   fire `RuntimeEscapeToHost`, `RuntimePrivilegeEscalation`,
   `RuntimeKernelModuleLoad` or `RuntimeUnexpectedBPF` with
   `severity: critical`, `category: security`, `action: human` and a
   `mitre_technique` label. The allowlists of known-good actors SHALL live
   in the alert rules, each with a promtool case that must not fire.
   (`routes/tetragon-alerts.yaml`, `tests/prometheus/tetragon_test.yaml`)
5. Other detections (a shell or a package manager in a container, execution
   from `/tmp`, deleted binaries, shared-library loading) SHALL show on the
   Security dashboard only.
6. WHEN the Tetragon agent is missing on a node for 30 minutes,
   `TetragonAgentMissing` SHALL fire (`action: review`).
   (`tests/prometheus/tetragon_test.yaml`)

### Requirement 5: Network flows visible, allow-lists from what they show

**User story:** As the operator, I want to see live flows and what each
allow-list would drop, so that a namespace is switched to default-deny on
data.

#### Acceptance criteria

1. THE Cilium release SHALL run Hubble relay and UI, and the UI SHALL be
   reachable only at `https://hubble.lilalala.com`, behind the oauth2-proxy
   `hubble-sso` (Keycloak client `hubble`, group `admins`).
   (`infrastructure/cilium/values.yaml`, `platform/hubble-access/`;
   `platform/keycloak/realm/access.conf`)
2. CiliumNetworkPolicies with default-deny ingress SHALL let only the
   Gateway reach `hubble-sso`, only `hubble-sso` reach `hubble-ui`, and only
   `hubble-ui` and Prometheus reach `hubble-relay`.
   (`platform/hubble-access/network-policy.yaml`)
3. THE Hubble certificates SHALL be issued by the chart's certgen on every
   `cilium` sync and every four months; `HubbleRelayPeersNotReady`,
   `HubbleRelayAbsent` and `HubbleCertRenewalStale` SHALL fire when the
   relay loses peers, is absent or the renewal stops.
   (`routes/hubble-alerts.yaml`, `tests/prometheus/hubble_test.yaml`,
   `tests/prometheus/hubble_renewal_test.yaml`)
4. EACH app namespace SHALL have its allow-lists in
   `infrastructure/network-policies/`, synced by the infrastructure
   Application `network-policies`; the allow-lists SHALL deny nothing, and
   default-deny SHALL come from the namespace's switch in
   `90-enforcement.yaml` and the app-owned policies the networking doc
   lists. ([networking.md](../../../docs/networking.md#network-policy))
5. THE system SHALL record would-be drops per namespace and direction from
   Cilium's policy verdicts (`match="all"`) as `netpol:would_drop:*` and
   `netpol:ready_to_enforce`, show them on the Homelab / Network dashboard and
   not notify. (`routes/netpol.yaml`, `tests/prometheus/netpol_test.yaml`)
6. `scripts/netpol-observe.sh <namespace>` SHALL print, read-only, the
   observed flows grouped by direction, peer, port and match type, live
   through the relay or from 7 days of metrics.
   (`tests/bash/test_netpol_observe.sh`)

### Requirement 6: Pod Security enforced per namespace, from git

**User story:** As the operator, I want each namespace to enforce the
strictest Pod Security level its workloads allow, written in git, with a
way back that needs no CI, so that a rebuild enforces the same and a wrong
level never keeps an app down.

#### Acceptance criteria

1. EVERY Namespace in `infrastructure/namespaces/namespaces.yaml` SHALL set
   the `enforce`, `warn` and `audit` labels, `warn` and `audit` at the
   enforce level or stricter. Which namespaces enforce `restricted` is
   access-identity Requirement 6.3. (repo-policy `pod-security-labels`,
   `tests/test_repo_policy.py`) The file's header SHALL give the reason of
   every namespace below `restricted`. (review)
2. `scripts/psa-readiness.sh <namespace>` SHALL print `READY` and exit 0
   only WHEN a server dry-run of the `enforce=restricted` label warns about
   no Pod, the namespace's PolicyReports hold no `fail` of the Pod Security
   policies or `require-run-as-non-root-user` on a Pod or a controller (a
   ReplicaSet at 0 replicas ignored) and are fresh, and a server dry-run
   create of a Pod from every controller's template (CronJobs and
   controllers at 0 included) returns no PodSecurity warning; otherwise it
   SHALL print each failing item and exit 1. IT SHALL only read.
   (`tests/bash/test_psa_readiness.sh`)
3. WHEN a change puts an object that fails the restricted set into a
   namespace whose `enforce` label is `restricted`, `scripts/ci/kyverno.sh`
   SHALL fail CI, reading those namespaces from `namespaces.yaml` at run
   time and keeping, for this check, the Helm-rendered objects of the
   webhook-excluded namespaces that enforce `restricted` (today `argo` and
   `kyverno`). (`tests/bash/test_kyverno_restricted.sh`)
4. WHEN Pod Security admission rejects more than 5 Pods in enforce mode
   within 30 minutes, cluster-wide, `PodSecurityEnforceDenied` SHALL fire
   (`severity: critical`, `action: human`), and its runbook SHALL lead to
   the break-glass. (`routes/kyverno-alerts.yaml`,
   `tests/prometheus/kyverno_test.yaml`: a retrying controller fires, one
   rejected dry run does not)
5. THE break-glass SHALL undo a flip with the admin kubeconfig alone, before
   the revert lands: `skip-reconcile` on the `namespaces` Application, the
   namespace relabelled `baseline`, the revert, the annotation removed; the
   same runbook SHALL hold the flip procedure and the Kyverno break-glass.
   ([runbooks/pod-security.md](../../../docs/runbooks/pod-security.md))
6. THE Renovate updates of tuppr, CloudNativePG and the Barman Cloud plugin,
   whose Pods CI cannot check, SHALL automerge only Monday to Friday, 09:00
   to 16:59 Europe/Zurich, labelled `automerge-weekdays`.
   (`.github/renovate.json5`, rule "Operators that build Pods merge on
   weekdays")

### Requirement 7: Workload hardening is checked in CI

**User story:** As the operator, I want every app container to run with the
least privilege its image allows, with probes, and CI to fail a change that
undoes it, so that the hardening cannot slide back.

#### Acceptance criteria

1. THE repo-policy rule `pod-hardening` SHALL check every container of every
   rendered pod template (Helm charts included) and fail on one that misses
   a check and has no line in `ci/pod-hardening-gaps.txt`. In
   `APP_NAMESPACES` of `scripts/ci/repo_policy.py`: `probes` (readiness and
   liveness on a long-running container), `seccomp` (`RuntimeDefault` or
   `Localhost`), `privilege-escalation` (`false`), `capabilities` (drop
   `ALL`; add only `NET_BIND_SERVICE`, or, with a `non-root` gap, a subset
   of `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `KILL`, `SETGID`, `SETUID`) and
   `non-root` (`runAsNonRoot: true`). In every namespace the Kyverno
   webhooks do not exclude: `token` (a Pod of the `default` ServiceAccount
   sets `automountServiceAccountToken: false` and no binding grants that
   account anything; in `APP_NAMESPACES`, the same for an own ServiceAccount
   no binding names). (`tests/test_repo_policy.py`)
2. THE rule SHALL fail on a line of `ci/pod-hardening-gaps.txt` that is no
   longer a gap, names no rendered container, is malformed or is a
   duplicate. EACH line SHALL be `<namespace>/<kind>/<name>/<container>
   <check> <reason>` (`*` as container for `token`), with a reason that
   stays and, when it can be fixed later, its issue.
   (`tests/test_repo_policy.py`)
3. WHEN an Application under `clusters/homelab/apps/` has a destination
   namespace missing from `APP_NAMESPACES`, THE rule SHALL fail, so that a
   new app is checked from its first pull request.
   (`tests/test_repo_policy.py`)
4. AN app container SHALL run the non-root profile WHEN its image has its
   own non-root user or upstream documents a uid, and sets no `UMASK` and
   has no read-write NFS mount; otherwise the root profile, with a
   `non-root` gap line naming the reason. NO container SHALL set
   `runAsUser: 0`. (rule `pod-hardening`; `require-run-as-non-root-user`
   in Deny; the profiles in
   [architecture.md](../../../docs/architecture.md#workload-hardening))
5. A liveness probe SHALL check only the process itself (its port or its own
   health endpoint, never a database) and restart the container only after
   at least 2 minutes of failures; a container that can take over a minute
   to start, or runs migrations at start, SHALL also have a startup probe.
   (review against [architecture.md](../../../docs/architecture.md#workload-hardening))
6. `fsGroup` SHALL be set only where files on a mounted claim do not belong
   to the container's uid and gid, and never on `immich-data`, the
   Syncthing volume or an NFS mount. (review against
   [architecture.md](../../../docs/architecture.md#workload-hardening))

### Requirement 8: Requests, limits and probes reach Deny

**User story:** As the operator, I want a Pod without requests, or a
Deployment without probes, refused once nothing legitimate is, and a page
when a policy in Deny keeps refusing, so that a rejected database Pod is
fixed in minutes.

#### Acceptance criteria

1. EVERY CloudNativePG `Cluster` SHALL set `spec.resources` (CPU and memory
   requests, a memory limit), and every Barman Cloud `ObjectStore` the
   resources of its `plugin-barman-cloud` sidecar, at sync wave `-1` so
   that it syncs before its `Cluster`. (`apps/*/database.yaml`,
   `apps/*/cnpg-backup.yaml`, `platform/keycloak/`,
   `platform/backup-verify/object-store.yaml`; the PolicyReports of the
   instance Pods)
2. THE infrastructure charts (cert-manager, external-dns, democratic-csi),
   the SigNoz ClickHouse operator, Tetragon, node-exporter, Prometheus,
   Alertmanager and the config reloader SHALL set requests and a memory
   limit on every container through their chart values, sized as in
   [architecture.md](../../../docs/architecture.md#workload-hardening); a
   field a chart cannot set SHALL be a `PolicyException` in
   `policies/kyverno/exceptions/`, one file per Application, with its
   reason. (`require-requests-limits`, reported by `scripts/ci/kyverno.sh`
   and blocking once #1406 moves it to Deny; the live PolicyReports for the
   Pods the Prometheus operator builds)
3. A Kyverno policy SHALL move from Audit to Deny only WHEN
   `scripts/kyverno-deny-readiness.sh <policy>` prints `READY` (no `fail`
   of the policy outside the webhook-excluded namespaces, reports under
   2 hours old, `KyvernoReportsStale` silent), in one pull request that adds
   it to the `[Deny]` patch of `infrastructure/kyverno-policies/kustomization.yaml`
   and to `BLOCKING`. Today `require-probes` is in Deny and
   `require-requests-limits` in Audit (#1406).
   (`tests/bash/test_kyverno_deny_readiness.sh`)
4. WHEN one Kyverno validating webhook rejects more than 5 requests within
   30 minutes, `KyvernoDenied` SHALL fire (`severity: critical`,
   `action: human`, the policy in `name`), and its runbook SHALL lead to the
   Kyverno break-glass. (`routes/kyverno-alerts.yaml`,
   `tests/prometheus/kyverno_test.yaml`)

### Requirement 9: Supply-chain practice is scored and visible

**User story:** As a reader of the public repository, I want its
supply-chain practice scored by a third party, with the low scores
explained, so that the posture is checkable rather than asserted.

#### Acceptance criteria

1. THE `scorecard` workflow SHALL run OpenSSF Scorecard on every push to
   `main` and weekly and publish the result, keeping the publishing
   restrictions (`permissions: {}` at the workflow level, `id-token: write`
   on the job), and SHALL pass the read-only token `SCORECARD_TOKEN` as
   `repo_token` so that Branch-Protection is scored; the token SHALL be an
   `api-token` row in `ci/secret-rotation.tsv`.
   (`.github/workflows/scorecard.yaml`, `scripts/ci/secret_rotation.py`)
2. THE parsers of `scripts/ci/repo_policy.py` that gate merges (image
   references, the Kubernetes version, HCL) SHALL have Atheris fuzz
   targets; the `fuzz` workflow SHALL run each for 60 s on a pull request
   that touches them and 10 minutes nightly, fail and print the input on a
   crash, a hang or a broken property, and install Atheris pinned by hash,
   building no image. A fixed crash's input SHALL join the corpus, which the
   unit tests replay. (`tests/fuzz/`, `.github/workflows/fuzz.yaml`,
   `ci/requirements-fuzz.txt`, `tests/test_fuzz_corpus.py`)
3. THE dashboard's snapshot validator SHALL have a Go fuzz test.
   (`FuzzValidate` in `dashboard/internal/snapshot/snapshot_test.go`)
4. THE README SHALL show the Scorecard badge and the OpenSSF Best Practices
   badge of project 15546, at the silver level.
   ([README.md](../../../README.md))
5. EVERY image built here SHALL be signed keyless with cosign by its own
   workflow and carry an SLSA provenance attestation; the repository SHALL
   publish no GitHub release.
   ([architecture.md](../../../docs/architecture.md#first-party-code))
6. THE checks that stay low on purpose (Code-Review, Contributors,
   Signed-Releases) SHALL be written down with the reason and, for the
   first two, the compensating controls.
   ([decisions.md](../../../docs/decisions.md#no-human-gates),
   [assurance-case.md](../../../docs/assurance-case.md#why-it-is-like-this))
