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
| `platform/tetragon/enforce/` (`block-userns.yaml`, `block-module-load.yaml`, `exceptions.yaml`) | The two enforcing policies and their pod exceptions, the single source of each `podSelector` |
| `routes/tetragon-alerts.yaml` | The four technique alerts with their allowlists, `RuntimeBlocked` per enforcing policy, `TetragonAgentMissing`; the inhibit rule in `values.yaml` |
| `scripts/tetragon-observe.sh`, [runbooks/tetragon-enforcement.md](../../../docs/runbooks/tetragon-enforcement.md) | The rollback to `monitor` (runtime, then git); the gate, the flip and the watch |
| `tests/test_security_controls.py` | Mapping completeness, ID formats, enforcement actions only in `enforce/`, each enforcing policy with its exceptions, `RuntimeBlocked` rule and promtool case |
| `infrastructure/cilium/values.yaml` (`hubble`), `platform/hubble-access/` | Relay, UI, certgen; `hubble-sso`, the HTTPRoute, the CiliumNetworkPolicies |
| `infrastructure/network-policies/` | Allow-lists per namespace, the switches in `90-enforcement.yaml` |
| `routes/netpol.yaml`, `scripts/netpol-observe.sh` | Would-be drops and readiness; observed flows per namespace |
| `platform/kube-prometheus-stack/dashboards/homelab-security.json`, `homelab-network.json` | The rows "Admission policy", "Runtime" and "Network policy" |
| `platform/canary-tokens/decoys.yaml`, `components/canary-plant/`, `platform/tetragon/canary/` | The canaries, their decoys and plants, the read policy on the planted token |
| `platform/aws-exporter/` (CloudTrail loop), `bootstrap/aws-backup/` (decoy user), `platform/secrets/s3-backup-admin.sops.yaml` | The `aws-key` canary: its use seen in CloudTrail event history, the powerless user, the sealed key |
| `scripts/canary-drill.sh`, `scripts/canary-aws-seal.sh`, `tests/test_canary_tokens.py` | Drills under a marker; sealing without plaintext; the repository checked against `decoys.yaml` ([runbooks/canary-tokens.md](../../../docs/runbooks/canary-tokens.md)) |
| `docs/pentest/` (`README.md`, `scope.yaml`, `runbooks/`, `template.md`, reports), `scripts/pentest-scope-check.sh` | Rules of engagement, scope, one runbook per pass, the report template and the redacted reports |
| `platform/pentest/`, `.github/workflows/pentest-external.yaml`, `pentest-schedule.yaml` | The setup credential; the external pass from a GitHub runner; the quarterly and big-change reminders |
| `scripts/ci/repo_policy.py` (`pentest-roe`, `pentest-runbooks`, `pentest-reports`) | The pentest documents and workflows checked in CI |
| `.github/workflows/vuln-scan.yaml`, `scripts/ci/vuln_scan.py`, `ci/vuln-scan.yaml`, `tests/fixtures/vuln-scan/` | The own-code scan, its classes, the exposure list, tool map and waivers, the canary ([observability.md](../../../docs/observability.md#vulnerability-priority)) |
| `platform/github-exporter/` (step views), `routes/vuln-scan-alerts.yaml`, `platform/vuln-enrich/` (`OwnImageKnownExploited`, workload exposure) | Scan results as metrics and alerts; the page for a first-party image |

## Decisions

| Decision | Where |
| --- | --- |
| Upstream policies vendored unchanged; CI decides what blocks by name; one view in Grafana | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Kyverno webhooks fail open; reports from background scans | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Expected findings as PolicyExceptions, not namespace exclusions | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Controls traced to CIS, NIST and NSA/CISA; Tetragon pages on four techniques only, allowlists in the rules | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this) |
| Two hooks enforced, the rest observed; homelab policies beside the vendored ones; pods only, exceptions by label; `Sigkill` or `Override` per hook; monitor first, then a gated flip; `RuntimeBlocked` pages and inhibits the technique alert; rollback at runtime then in git; the CI check beside the mapping | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this) |
| Hubble UI public behind Keycloak; certificates by certgen | [networking.md](../../../docs/networking.md#why-it-is-like-this) |
| Would-be drops from policy verdicts, not audit mode; allow-lists written by a person from the observed flows | [networking.md](../../../docs/networking.md#why-it-is-like-this) |
| Pod Security enforces per namespace, Kyverno audits; the restricted set blocks in CI for enforced namespaces; the flip gate, explicit labels, the break-glass; operator releases page and merge on weekdays | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Two profiles chosen by evidence; `fsGroup` only where needed; Immich server and NFS containers on the root profile; a ratchet file of gaps; chart values before PolicyExceptions; `KyvernoDenied` from the API server metric | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |
| Scorecard with a read token, Atheris outside `ci`, no GitHub releases; Code-Review and Contributors accepted | [assurance-case.md](../../../docs/assurance-case.md#why-it-is-like-this), [decisions.md](../../../docs/decisions.md#no-human-gates) |
| UIs public behind SSO, cluster APIs on the tailnet | [decisions.md](../../../docs/decisions.md#uis-public-behind-sso-cluster-apis-on-the-tailnet) |
| Two canaries on the likely paths, no audit-log reader, no honeypot; the rejected decoys; a powerless IAM user without an explicit deny | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this) |
| Agent-run assessment inside deterministic guardrails; full report in a draft advisory, redacted report in git; one pass per boundary; dedicated test identities; no scan on a timer | [pentest/README.md](../../../docs/pentest/README.md#why-it-is-like-this) |
| Own code scanned on GitHub Actions four times a day with a 36-hour guard; classes as step conclusions; page on KEV in an exposed component or malicious code; EPSS changes no class; OSV and govulncheck, no Trivy dependency scan | [observability.md](../../../docs/observability.md#why-it-is-like-this), [dependencies.md](../../../docs/dependencies.md#why-it-is-like-this) |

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
| An enforcing policy blocks a legitimate workload | `RuntimeBlocked` pages and names it; `scripts/tetragon-observe.sh` puts the policies in `monitor` on every agent at once and opens the PR that keeps them there; the cause becomes an exception PR or an issue ([runbooks/tetragon-enforcement.md](../../../docs/runbooks/tetragon-enforcement.md)) |
| A Tetragon agent restarts (upgrade, reboot) | nothing is enforced on that node until it has reloaded its policies, a few seconds; a runtime `monitor` set by the rollback is lost, which is why the rollback also changes git |
| Relay certificates expire or are signed by the wrong CA | `HubbleRelayPeersNotReady`; re-issue with the certgen CronJob ([networking.md](../../../docs/networking.md#hubble-certificates)) |
| Keycloak down | the Hubble UI is unavailable; `hubble observe` through a port-forward still works |
| A canary touched | `CanaryTokenTouched` pages through quiet hours ([alerts/CanaryTokenTouched.md](../../../docs/runbooks/alerts/CanaryTokenTouched.md)); a false positive is fixed in `decoys.yaml`, never silenced |
| The CloudTrail poll fails or a canary goes 100 days without a drill | `CanaryDetectionBlind` on the Alerts dashboard; run `scripts/canary-drill.sh <canary>` |
| A pass would disrupt an app, or finds something near `immich-data` | the agent silences first with `scripts/maintenance-silence.sh`; near `immich-data` the pass stops and the finding is filed, never exploited |
| The scan cannot read a dependency, a feed is down or the canary goes blind | `Scan` or `Classify` fails, `VulnScanFailed`; the class alerts stay on the last classified run |
| No scan completes for 36 hours (dropped schedules, exporter down) | `VulnScanNotRun`; dispatch with `gh workflow run vuln-scan.yaml --repo ned-si/homelab` |
