# Design: platform-talos (as-is)

## Overview

```mermaid
flowchart LR
  R[Renovate PR: talosVersion / kubernetesVersion] --> CI[ci: talos + talos-upgrade]
  CI -->|automerge| M[main]
  M -->|Argo CD| T[TalosUpgrade / KubernetesUpgrade]
  T -->|tuppr, node by node| N[(4 Talos nodes)]
  M -->|task talos:apply, by hand| N
  D[talos-drift CronJob] -->|reads configs| N
  D -->|talos_config_drift| P[Pushgateway -> Prometheus]
```

Two paths reach a node. Versions are automated: Renovate, the CI rehearsal,
then tuppr. Configuration is applied by hand with `task talos:apply` after a
merge, and the daily drift check pages until it is.

## Components

| Path | Role |
| --- | --- |
| `talos/talconfig.yaml` | Pinned versions, Image Factory schematic (`turingrk1` overlay, `iscsi-tools`, `tailscale`) and its `schematicID`, the patch order, the four nodes (hostname, address, role) |
| `talos/base/` | The base for control planes and the worker: the machine config the cluster was built with, without secrets, versions or node values; never edited by hand |
| `talos/nodes/` | One node patch per node: certSANs with the tailnet names, hostname, Tailscale extension service, link alias, VIP (control planes), static address |
| `talos/patches/` | The patches listed in `talconfig.yaml`: `patches` for every node, `controlPlane.patches` for the control planes |
| `talos/talsecret.sops.yaml` | Cluster CAs and tokens, SOPS-sealed, created once |
| `talos/talenv.sops.yaml` | `TS_OAUTH_SECRET`, the Tailscale key the generator substitutes into the node patches (placeholder without the age key) |
| `scripts/talos-genconfig.sh` | `task talos:genconfig`: per node, the base patched by talosctl with the secrets, the versions, the node patch and the patch lists |
| `scripts/lib/talos.sh` | Shared functions: config reads, node list, the range table and the version checks, decrypt, bundle to secrets patch |
| `scripts/talos-run.sh` | `task talos:apply`, `upgrade`, `upgrade-k8s` and `image-url` |
| `scripts/ci/talos-validate.sh` | CI job `talos`: offline validation and invariants |
| `scripts/ci/talos-upgrade-rehearsal.sh` | CI job `talos-upgrade`: QEMU cluster upgraded from main's versions |
| `platform/tuppr/` | tuppr values, `TalosUpgrade/cluster`, `KubernetesUpgrade/kubernetes` with CEL health checks |
| `platform/talos-drift/` | Daily drift CronJob, its script and `TalosConfigDrift` / `TalosDriftCheckStale` |
| `platform/kube-prometheus-stack/values.yaml` | `emmc-wear` sidecar, etcd scrape, the ntfy route for the tuppr alerts |
| `Taskfile.yml` `talos:*` | genconfig, apply, upgrade, upgrade-k8s, image-url, etcd-snapshot |
| `infrastructure/democratic-csi/` | The iSCSI driver: StorageClasses with the SELinux mount option, the node plugin's `/etc/selinux/config` |
| `scripts/pv-selinux-label.sh` | Labels one existing PV, dry run by default |
| `platform/truenas-exporter/` | `truenas-exporter` and the CronJobs `nas-iscsi-guard` and `nas-snapshot-janitor` |
| `platform/kube-prometheus-stack/routes/nas-alerts.yaml`, `nas-watch.yaml` | NAS alerts; `HomelabNASDown` from the Prometheus without a NAS volume |
| `scripts/nas-check.py`, `scripts/nas-maintenance.sh` | Read-only NAS checks against a baseline; stop and start of the workloads with a NAS volume |

Runbooks: [node-replacement](../../../docs/runbooks/node-replacement.md),
[node-power-cycle](../../../docs/runbooks/node-power-cycle.md),
[cold-start](../../../docs/runbooks/cold-start.md) (etcd snapshot and restore).

## Decisions

Recorded in the docs; not repeated here.

| Decision | Where |
| --- | --- |
| Talos as a new cluster, not an in-place conversion | [decisions.md](../../../docs/decisions.md#talos-built-as-a-new-cluster) |
| Talos config and bootstrap Secrets are the only hand-applied layer | [decisions.md](../../../docs/decisions.md#hand-installed-only-where-git-cannot-reach) |
| Drift detected in the cluster; no cluster credentials in GitHub; drift alerts, never auto-applies | [decisions.md](../../../docs/decisions.md#drift-detection-without-cluster-credentials-in-github) |
| A fixed base patched by talosctl, not a fresh render, a third-party generator or the OpenTofu Talos provider | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| The Kubernetes range per Talos minor in the generator; a new minor's entry only in the PR that bumps `talosVersion` | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| The schematic ID recorded and checked in CI, not hashed at render time | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| eMMC only, no NVMe until the wear trend says otherwise | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| Image GC from 75% to 70%, 15 min minimum age, serial pulls | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| Workload isolation off (democratic-csi needs host `iscsid`) | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| Drift check holds an `os:admin` certificate, like tuppr | [talos.md](../../../docs/talos.md#why-it-is-like-this) |
| SELinux labels on CSI volumes, `immich-data` excepted | [decisions.md](../../../docs/decisions.md#selinux-labels-on-csi-volumes) |
| TrueNAS SCALE by UI updates; `freenas-iscsi` kept; the iSCSI limit kept from the cluster; planned NAS work stops the stateful workloads | [architecture.md](../../../docs/architecture.md#why-it-is-like-this) |

## Error handling

| Failure | What happens |
| --- | --- |
| Rehearsal fails in CI | `ci` is red, the Renovate PR does not merge |
| Image Factory lacks the new installer | tuppr parks (`PrePullFailed`) before touching a node and retries |
| A node does not boot the new image | Talos falls back to the previous image (A/B) |
| A run fails | phase `Failed`, terminal; `TalosUpgradeFailed` or `KubernetesUpgradeFailed` pages; retry with the `reset` annotation |
| A health check stays red | tuppr waits (`TupprUpgradeBlocked`, Grafana only); after 1 h `TalosUpgradeStuck` pages |
| Kubernetes minor misbehaves | Fix forward; a minor cannot go back ([cheatsheet](../../../docs/talos-cheatsheet.md#talos-and-kubernetes-upgrades)) |
| Merged config not applied | `TalosConfigDrift` pages until `task talos:apply` |
| `kubernetesVersion` outside the range of the Talos minor, or a Talos minor without a range | The generator fails: `ci` is red, `task talos:*` stops before any node, the drift Job fails and `TalosDriftCheckStale` fires after 2 days |
| A volume mounts without its SELinux label | `AuditAVCRateHigh` on the dashboard; label it ([runbook](../../../docs/runbooks/pv-selinux-label.md)) |
| `nas-iscsi-guard` fails | `KubeJobFailed`, then `NASiSCSITargetOpen` after an hour ([runbook](../../../docs/runbooks/alerts/NASiSCSITargetOpen.md)) |
| The NAS is down | `HomelabNASDown` pages; the apps wait and recover ([cold-start](../../../docs/runbooks/cold-start.md)) |

Auto-rollback never reverts the `tuppr` Application.
