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
[docs/observability.md](../../../docs/observability.md#runtime-tetragon).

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
