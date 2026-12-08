# Design: observability-alerting (as-is)

## Overview

```mermaid
flowchart LR
  BB[blackbox-exporter: public, internal, LAN] --> P[Prometheus]
  EX[exporters: node + emmc-wear, NAS, LAN, GitHub, usage, AWS, trivy, exportarr] --> P
  PGW[backup-verify Pushgateway] --> P
  TG[Tetragon: canary file reads] --> P
  CT[CloudTrail: decoy key use, polled by the AWS exporter] --> P
  P -->|recording rules: SLO, automation events| G[Grafana dashboards]
  P -->|alerts with action label| AM[Alertmanager]
  AM -->|action: human, outside quiet hours| N[ntfy topic]
  AM -->|outage alerts, unmuted| NG[ntfy guard topic -> auto-rollback guard]
  AM -->|GatewayDown, CanaryTokenTouched: ntfy-urgent, unmuted| N
  AM -->|Watchdog every 5 min| HC[healthchecks.io -> ntfy]
  AM -->|action: auto| NULL[null receiver]
  GHA[GitHub Actions failures] -->|Delay in quiet hours| N
```

Prometheus, Alertmanager and Grafana come from kube-prometheus-stack in
`monitoring`. Grafana logs in through Keycloak.

## Components

| Path | Role |
| --- | --- |
| `platform/kube-prometheus-stack/values.yaml` | Routes, receivers, `quiet-hours` time interval, inhibit rules, `emmc-wear` sidecar, storage |
| `platform/kube-prometheus-stack/routes/` | PrometheusRules: `slo.yaml`, `alerts.yaml`, `argocd-alerts.yaml`, `outage-alerts.yaml`, `nas-alerts.yaml`, `lan-alerts.yaml`, `arr-alerts.yaml`, `automation.yaml`, `canary-alerts.yaml` |
| `platform/kube-prometheus-stack/dashboards/` | Overview, Security, Usage, CI-CD, Automation, Nodes, Storage, LAN, Network, Data protection, AWS, Home |
| `platform/blackbox-exporter/probes/` | Public hostnames (`blackbox-public`, label `app`), internal endpoints, LAN pings |
| `platform/github-exporter/` | Workflow, PR and Renovate metrics; `automation_event_timestamp_seconds` |
| `platform/{truenas,usage,aws}-exporter/`, `platform/lan-inventory/` | NAS, app usage, AWS cost and S3, LAN devices |
| `bootstrap/outside-probe/`, `platform/outside-probe/` | The outside probe (AWS Lambda every 5 minutes, results in healthchecks.io) and the exporter that reads it for the platform figure |
| `platform/trivy-operator/`, `platform/vuln-enrich/` | CVEs in running images, ranked by KEV, EPSS and exposure |
| `platform/canary-tokens/decoys.yaml`, `components/canary-plant/`, `platform/tetragon/canary/` | The decoys, where they are planted, the Tetragon policy on the planted file |
| `scripts/canary-drill.sh` | The only thing that touches a decoy: drill marker, touch, page check |
| `scripts/maintenance-silence.sh` | Bounded silences through `amtool` in the Alertmanager pod |
| `scripts/ci/alertmanager-test.sh`, `tests/alertmanager/` | Class check and notification-count scenarios |
| `scripts/ci/promtool-check.sh`, `tests/prometheus/` | Rule unit tests |
| `docs/runbooks/alerts/` | One runbook page per alert a person acts on, the index with the chart rules that page |
| `platform/kube-prometheus-stack/routes/backup-slo.yaml`, `backup-slo-targets.yaml` | Backup-freshness SLO, its static targets, `BackupNotFresh` |
| `scripts/slo-latency-thresholds.sh` | Read-only: p95 and threshold per SLO app for `slo.yaml` |
| `platform/vector/`, `talos/patches/logging.yaml` | Vector DaemonSet: pod and Talos logs to SigNoz over OTLP |
| `platform/signoz/`, `routes/signoz-trial.yaml` | SigNoz behind `signoz-sso`, its metadata backup, the trial rules and the blind-pipeline alerts |
| `scripts/status.sh` | One-screen read-only view without Grafana |
| `docs/postmortems/` | Blameless postmortems from `template.md` |

## Decisions

| Decision | Where |
| --- | --- |
| One availability SLO at 99.5%, budget exhaustion changes the work not the deploys | [sre.md](../../../docs/sre.md#why-it-is-like-this) |
| Page when a person has to act, not when something broke | [sre.md](../../../docs/sre.md#why-it-is-like-this) |
| Triggers as thresholds, AI drafts text only | [sre.md](../../../docs/sre.md#who-writes-what), [decisions.md](../../../docs/decisions.md#deterministic-first) |
| Hosted ntfy.sh plus an external heartbeat | [observability.md](../../../docs/observability.md#why-it-is-like-this) |
| No service mesh; Hubble from Cilium | [decisions.md](../../../docs/decisions.md#no-service-mesh) |
| A touched canary pages through quiet hours; drills carry `drill="true"` | [threat-model.md](../../../docs/threat-model.md#why-it-is-like-this); the canaries: [security](../security/requirements.md) Requirement 10 |
| Failures are alerts, not GitHub issues | [decisions.md](../../../docs/decisions.md#automatic-rollback) |
| One runbook page per alert, its URL on the last line of the ntfy message | [sre.md](../../../docs/sre.md#why-it-is-like-this) |
| Latency as an internal objective with static thresholds; backup freshness from static targets; no Renovate hold on an exhausted budget | [sre.md](../../../docs/sre.md#why-it-is-like-this) |
| Vector on the host network with memory buffers; ClickHouse data disposable, SigNoz metadata backed up | [observability.md](../../../docs/observability.md#why-it-is-like-this) |
| SigNoz login: Keycloak first, Google only on a Workspace domain | [decisions.md](../../../docs/decisions.md#signoz-login-keycloak-first-google-only-on-a-workspace-domain) |

## Error handling

| Failure | What happens |
| --- | --- |
| Alertmanager cannot deliver | `AlertmanagerNotificationsFailing` (and the heartbeat stops if it is down) |
| The cluster or the WAN is down | healthchecks.io misses the ping and notifies ntfy itself |
| An exporter or probe goes silent | the matching `...Absent` / `...Stale` alert pages ("monitoring went blind") |
| A restic backup stops running | `BackupNotFresh` pages after 26 hours without a successful run, whatever the cause |
| The log pipeline goes blind | `LogPipelineDiscarding` or `SigNozCollectorAbsent` on the Alerts dashboard |
| A canary detection source goes blind, or a canary is not drilled in 100 days | `CanaryDetectionBlind` on the Alerts dashboard |
| A planned change would page | `maintenance-silence.sh` before it starts; `Watchdog` and `CanaryTokenTouched` are never silenced |

Postmortem triggers (25% of a monthly budget in one event, an exhausted
budget, data loss, an exposed credential, automation that made things worse):
[sre.md](../../../docs/sre.md#postmortems).
