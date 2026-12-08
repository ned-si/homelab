# Design: security

## Overview

```mermaid
flowchart LR
  UPK[kyverno/policies at a pinned commit] -- vendor-upstream.sh --> POL[policies/kyverno]
  POL --> CI[CI: kyverno.sh over deploy/]
  POL --> KY[Kyverno in the cluster: BLOCKING in Deny, the rest Audit]
  KY -- hourly background scan --> PR[(PolicyReports)]
  PR --> KSM[kube-state-metrics] --> PROM[Prometheus]
  UPT[cilium/tetragon policylibrary] -- vendor-upstream.sh --> TP[platform/tetragon/policies]
  TP --> TG[Tetragon on every node]
  TG -- metrics --> PROM
  TG -- JSON on stdout --> V[Vector -> SigNoz]
  AG[Cilium agents + Hubble] -- policy verdicts --> PROM
  AG --> REL[hubble-relay] --> UI[hubble-ui] --> HS[hubble-sso] --> GW[Gateway: hubble.lilalala.com]
  PROM --> GD[Homelab / Security and Network dashboards]
  PROM --> AM[Alertmanager: critical runtime detections page]
```

Three layers, each from an upstream source where one exists: admission
(Kyverno and Pod Security), runtime (Tetragon) and the network (Cilium
policies, seen through Hubble). Grafana is the one view; only a critical
runtime detection pages.

## Components

| Path | Role |
| --- | --- |
| `infrastructure/kyverno/values.yaml`, `clusters/homelab/infrastructure/kyverno.yaml` | Kyverno: admission, reports and cleanup controllers, fail-open webhooks, the excluded namespaces |
| `policies/kyverno/upstream/` (`SOURCE`, `controls.yaml`), `policies/kyverno/*.yaml` | Vendored upstream policies, their framework mapping, the homelab policies |
| `policies/kyverno/exceptions/` | Expected findings, one `PolicyException` each with its reason |
| `infrastructure/kyverno-policies/kustomization.yaml` | Renders the policies for the cluster: Audit, Deny for `BLOCKING`, `failurePolicy: Ignore`, 3 s timeout |
| `scripts/ci/kyverno.sh`, `scripts/vendor-upstream.sh`, `scripts/kyverno-vendor.sh` | The CI run over `deploy/` (`BLOCKING`), the vendored-file check, re-vendoring |
| `platform/kube-prometheus-stack/values.yaml` (`customResourceState`), `routes/kyverno-alerts.yaml` | Report summaries as metrics, `KyvernoReportsStale`, `PodSecurityEnforceDenied`, `KyvernoDenied` |
| `infrastructure/namespaces/namespaces.yaml`, `scripts/psa-readiness.sh`, [runbooks/pod-security.md](../../../docs/runbooks/pod-security.md) | Pod Security level per namespace, the gate before `restricted`, the flip and the break-glass |
| `scripts/ci/repo_policy.py` (`pod-security-labels`, `pod-hardening`), `ci/pod-hardening-gaps.txt` | Levels in git; the workload hardening checks and their ratchet of gaps |
| `scripts/kyverno-deny-readiness.sh` | The gate before a policy moves to Deny |
| `.github/workflows/scorecard.yaml`, `.github/workflows/fuzz.yaml`, `tests/fuzz/` | OpenSSF Scorecard; Atheris fuzzing of the repo-policy parsers |
| `platform/tetragon/` (`values.yaml`, `policies/` with `SOURCE` and `controls.yaml`) | Tetragon, the vendored library policies, the export and metric labels |
| `routes/tetragon-alerts.yaml` | The four technique alerts with their allowlists, `TetragonAgentMissing` |
| `tests/test_security_controls.py` | Mapping completeness, ID formats, no enforcement action in a vendored TracingPolicy |
| `infrastructure/cilium/values.yaml` (`hubble`), `platform/hubble-access/` | Relay, UI, certgen; `hubble-sso`, the HTTPRoute, the CiliumNetworkPolicies |
| `infrastructure/network-policies/` | Allow-lists per namespace, the switches in `90-enforcement.yaml` |
| `routes/netpol.yaml`, `scripts/netpol-observe.sh` | Would-be drops and readiness; observed flows per namespace |
| `platform/kube-prometheus-stack/dashboards/homelab-security.json`, `homelab-network.json` | The rows "Admission policy", "Runtime" and "Network policy" |

## Decisions

| Decision | Where |
| --- | --- |
| Upstream policies vendored unchanged; CI decides what blocks by name; one view in Grafana | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Kyverno webhooks fail open; reports from background scans | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Expected findings as PolicyExceptions, not namespace exclusions | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Controls traced to CIS, NIST and NSA/CISA; Tetragon pages on four techniques only, allowlists in the rules | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this) |
| Hubble UI public behind Keycloak; certificates by certgen | [networking.md](../../../docs/networking.md#why-it-is-like-this) |
| Would-be drops from policy verdicts, not audit mode; allow-lists written by a person from the observed flows | [networking.md](../../../docs/networking.md#why-it-is-like-this) |
| Pod Security enforces per namespace, Kyverno audits; the restricted set blocks in CI for enforced namespaces; the flip gate, explicit labels, the break-glass; operator releases page and merge on weekdays | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Two profiles chosen by evidence; `fsGroup` only where needed; Immich server and NFS containers on the root profile; a ratchet file of gaps; chart values before PolicyExceptions; `KyvernoDenied` from the API server metric | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Scorecard with a read token, Atheris outside `ci`, no GitHub releases; Code-Review and Contributors accepted | [assurance-case.md](../../../docs/assurance-case.md#why-it-is-like-this), [decisions.md](../../../docs/decisions.md#no-human-gates) |
| UIs public behind SSO, cluster APIs on the tailnet | [decisions.md](../../../docs/decisions.md#uis-public-behind-sso-cluster-apis-on-the-tailnet) |

## Error handling

| Failure | What happens |
| --- | --- |
| Kyverno down or slow | pods are created anyway (fail-open webhooks); reports stop and `KyvernoReportsStale` shows it |
| A change breaks a `BLOCKING` policy | CI fails over `deploy/`; in the cluster the Deny refuses it and `KyvernoDenied` pages when a controller keeps retrying |
| Pod Security rejects Pods after a flip or an operator release | `PodSecurityEnforceDenied` pages; the break-glass relabels the namespace `baseline` in under a minute, then the revert |
| A change adds a hardening gap or leaves a fixed one listed | `pod-hardening` fails CI with the line to add or remove |
| A vendored file differs from its `SOURCE` sha256 | `scripts/vendor-upstream.sh --check` fails CI; re-vendor, never patch |
| A runtime alert fires on a known-good actor | add the tuple to the allowlist in `tetragon-alerts.yaml` with a promtool case; never silence by hand |
| The Tetragon agent is missing on a node | `TetragonAgentMissing` on the Alerts dashboard |
| Relay certificates expire or are signed by the wrong CA | `HubbleRelayPeersNotReady`; re-issue with the certgen CronJob ([networking.md](../../../docs/networking.md#hubble-certificates)) |
| Keycloak down | the Hubble UI is unavailable; `hubble observe` through a port-forward still works |
