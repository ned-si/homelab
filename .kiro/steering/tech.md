---
inclusion: always
---
# Tech

Versions are not repeated here. Talos and Kubernetes are pinned in
[`talos/talconfig.yaml`](../../talos/talconfig.yaml), charts next to each
Application in `clusters/homelab/`, images by digest in the manifests.

## Stack

| Concern | Choice | Docs |
| --- | --- | --- |
| Hardware | 4x Turing RK1 (RK3588, arm64) on a Turing Pi 2: 3 control planes, 1 worker, eMMC only | [architecture](../../docs/architecture.md#cluster) |
| OS | Talos Linux, configs rendered by talosctl from a fixed base and patches; API VIP held by Talos | [talos](../../docs/talos.md) |
| Upgrades | Renovate pull requests, rehearsed in CI, rolled out node by node by tuppr | [talos](../../docs/talos.md#upgrades) |
| Network | Cilium (kube-proxy replacement, LB-IPAM, L2 announcements), one shared Gateway API `Gateway` | [networking](../../docs/networking.md) |
| GitOps | Argo CD: `root` -> three layers (infrastructure, platform, apps) -> one Application per app, tracking `main` | [architecture](../../docs/architecture.md#the-tree) |
| Storage | TrueNAS SCALE: democratic-csi iSCSI (`iscsi`, `iscsi-retain`) and an NFS share for media | [architecture](../../docs/architecture.md) |
| Databases | CloudNativePG; WAL and daily base backups to S3 through the Barman Cloud plugin | [backups](../../docs/backups.md) |
| File backups | restic to S3 (the photo library also to the NAS); weekly restore tests; old object versions locked | [backups](../../docs/backups.md) |
| TLS and DNS | cert-manager (Let's Encrypt, DNS-01 on Cloudflare); external-dns, upsert only | [networking](../../docs/networking.md) |
| Identity | Keycloak, OIDC per app, access by group | [architecture](../../docs/architecture.md#per-app-access) |
| Remote access | Tailscale operator with the Kubernetes API proxy and the Talos API; web UIs (Argo CD, Grafana, Headlamp, Hubble) public behind Keycloak, admins with TOTP | [remote-access](../../docs/remote-access.md) |
| Observability | kube-prometheus-stack (30-day metrics); Alertmanager -> ntfy (`action: human` pages only); healthchecks.io heartbeat; SLOs as recording rules; Vector counts pod and Talos logs; no log store until #801; Hubble for flows | [observability](../../docs/observability.md), [sre](../../docs/sre.md) |
| Automation | Renovate automerge on green CI; automatic rollback on a degraded sync, with an outage guard | [decisions](../../docs/decisions.md#automatic-rollback) |
| Cloud resources | OpenTofu under `bootstrap/`, applied by the `tofu` workflow through GitHub OIDC | [bootstrap](../../docs/bootstrap.md) |
| Secrets | SOPS with one age key, decrypted by KSOPS in Argo CD | [secrets](../../docs/secrets.md) |
| Policy | Kyverno in CI over `deploy/` and in the cluster (baseline policies in Deny, PolicyExceptions per workload); Tetragon runtime detection in observe mode; Cilium network policies (app allow-lists in audit); kube-linter; Trivy | [testing](../../docs/testing.md) |
| First-party code | `site/` (the Hugo blog, image `homelab-site`); `dashboard/` (the Go app `homelab-dashboard`, collector and web roles in one binary) | [homelab-dashboard.md](../../docs/homelab-dashboard.md) |

## Checks

Four layers ([docs/testing.md](../../docs/testing.md)):

1. Local hooks: `pre-commit` on commit and push.
2. Static CI (`ci` workflow): `lint`, `render` (render, kubeconform,
   Kyverno, repo policy), `tests` (unit tests, Vector config), `promtool`,
   `alertmanager`, `security` (gitleaks, Trivy gate), `talos`, `pr-metadata`,
   `dashboard` (golangci-lint, vet, govulncheck, Go tests). On a pull
   request each job runs only when the change can affect it (`scope`);
   shared inputs, pushes to `main` and the daily run run every job.
3. Pre-production: an ephemeral kind cluster, server-side dry run of
   `deploy/` and a real boot of the stateless workloads.
4. Deploy time: PostSync smoke hooks; a failure triggers the rollback.

`ci` is the only required check; it accepts a skipped job only when `scope`
ruled the job out. Every action is pinned to a SHA, every tool
to a version and checksum, every image to a digest.

Go code: Google Go Style Guide, enforced by `dashboard/.golangci.yaml`.

## Constraints

- arm64 only: every image must publish an arm64 variant.
- Single replica everywhere; most volumes are `ReadWriteOnce` on one NAS.
- The `immich-db` image is pinned and excluded from Renovate: its upgrades
  can be one-way.
- Nodes have no shell: everything goes through `talosctl`.
