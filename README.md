# homelab

[![ci](https://github.com/ned-si/homelab/actions/workflows/ci.yaml/badge.svg?branch=main)](https://github.com/ned-si/homelab/actions/workflows/ci.yaml?query=branch%3Amain)
[![dast](https://github.com/ned-si/homelab/actions/workflows/dast.yaml/badge.svg)](https://github.com/ned-si/homelab/actions/workflows/dast.yaml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/ned-si/homelab/badge)](https://scorecard.dev/viewer/?uri=github.com/ned-si/homelab)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/15546/badge)](https://www.bestpractices.dev/projects/15546)
[![SLSA Build L2](https://slsa.dev/images/gh-badge-level2.svg)](https://slsa.dev/spec/v1.0/levels#build-l2)
[![Renovate](https://img.shields.io/badge/renovate-enabled-brightgreen?logo=renovatebot)](.github/renovate.json5)
[![last commit](https://img.shields.io/github/last-commit/ned-si/homelab/main)](https://github.com/ned-si/homelab/commits/main)
[![license](https://img.shields.io/github/license/ned-si/homelab)](LICENSE)

This is the README of an extremely over-engineered homelab. Four small arm64
boards on one motherboard run what a household needs (photos, films,
documents, recipes), with more automation, policy and monitoring than a few
photo albums will ever deserve. Fair enough: that is rather the point.

The goals, roughly in order of how easy they are to justify:

1. Run the services I actually need.
2. Run almost by itself, upgrades included. Renovate opens the pull requests,
   CI is the only gate, green CI merges, and a merge that degrades an app is
   reverted automatically. I should only hear about it when a person has to
   act.
3. Apply current best practices for modern platform and infrastructure
   deployments (GitOps, DevSecOps, SRE), at a scale where nobody can complain
   that they slow things down.
4. Show what spec-driven development with AI can do today. Most of this
   repository was planned, written and checked by AI agents working from
   briefs, skills and specs, with me deciding what gets built.
5. Share all of it, as inspiration, as an implementation example, or as a
   bag of ideas on how things can be done and automated now. There is no need
   to copy it all: pick one piece, make it yours, and iterate.

Is it reasonable for a home? No. Is it a very good playground? Indeed.

## What's inside

- GitOps: Argo CD deploys `main`, one root Application, three layers, one
  Application per app ([architecture](docs/architecture.md),
  [decisions](docs/decisions.md)).
- Autonomous operation: Renovate automerge, automatic rollback, Talos and
  Kubernetes upgrades rehearsed in CI and rolled out by tuppr
  ([talos](docs/talos.md), [rollback](docs/decisions.md#automatic-rollback)).
- DevSecOps: signed commits, everything pinned, SOPS secrets, layered CI,
  DAST, a threat model ([testing](docs/testing.md), [secrets](docs/secrets.md),
  [threat model](docs/threat-model.md)).
- SRE: SLOs, paging only when a person has to act, dashboards for the rest,
  postmortems ([sre](docs/sre.md), [observability](docs/observability.md)).
- Data: WAL archiving, nightly backups, a version-locked bucket and restore
  tests ([backups](docs/backups.md)).
- Network: one shared Gateway, Let's Encrypt certificates, Cloudflare DNS
  ([networking](docs/networking.md)).

## At a glance

- Hardware: 4x Turing RK1 (Rockchip RK3588, arm64, 32 GB) on a Turing Pi 2
  board. 3 control planes and 1 worker.
- OS and Kubernetes: Talos Linux, Kubernetes, containerd.
  API on the VIP `192.168.1.11`, held by Talos on the control planes.
- GitOps: Argo CD. CNI: Cilium, which also serves the shared
  Gateway on `192.168.1.254`.
- Storage: TrueNAS SCALE NAS at `192.168.1.228`. iSCSI block volumes through
  democratic-csi (StorageClasses `iscsi`, default, and `iscsi-retain`) and an
  NFS share for media. Data volumes use reclaim policy `Retain`.
- Public names: `<name>.lilalala.com`, TLS from Let's Encrypt, DNS records
  managed by external-dns in Cloudflare. The apex `lilalala.com` is the
  household portal: sign in with Keycloak to see your apps and a FAQ.

## Start here

- First install of a cluster: [docs/bootstrap.md](docs/bootstrap.md).
- Power loss or move: [docs/runbooks/cold-start.md](docs/runbooks/cold-start.md).
- A failed or reinstalled node: [docs/runbooks/node-replacement.md](docs/runbooks/node-replacement.md).
- How it fits together: [docs/architecture.md](docs/architecture.md),
  [docs/networking.md](docs/networking.md), [docs/decisions.md](docs/decisions.md).
- Data: [docs/backups.md](docs/backups.md), [docs/secrets.md](docs/secrets.md).
- Monitoring: [docs/observability.md](docs/observability.md).
- The public pages: [docs/website.md](docs/website.md) (layout, themes,
  languages), [docs/homelab-dashboard.md](docs/homelab-dashboard.md),
  [docs/techradar.md](docs/techradar.md), [docs/drum-charts.md](docs/drum-charts.md).
- The household portal at `lilalala.com`: [docs/portal.md](docs/portal.md).
- Film and series requests at `wishlist.lilalala.com`: [docs/seerr.md](docs/seerr.md).
- Tests, from pre-commit to deploy-time smoke tests: [docs/testing.md](docs/testing.md).
- Contributing, issues and pull requests: [CONTRIBUTING.md](CONTRIBUTING.md).
- Governance, conduct and security reports: [GOVERNANCE.md](GOVERNANCE.md),
  [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), [SECURITY.md](SECURITY.md).
- What the security controls guarantee, and what they do not:
  [docs/assurance-case.md](docs/assurance-case.md); how dependencies are
  pinned and updated: [docs/dependencies.md](docs/dependencies.md).
- Operating Talos nodes: [docs/talos-cheatsheet.md](docs/talos-cheatsheet.md).
- App runbooks: [docs/runbooks/](docs/runbooks).
- How this repo is built, with specs and AI agents:
  [docs/spec-driven-development.md](docs/spec-driven-development.md); specs
  and steering in [.kiro/specs/](.kiro/specs) and [.kiro/steering/](.kiro/steering).

## Services

| Service | Purpose | Namespace | Public hostname | Keycloak SSO |
| --- | --- | --- | --- | --- |
| Household portal | Each person's apps and a FAQ, in their language ([docs/portal.md](docs/portal.md)) | `portal` | `lilalala.com` | Yes (groups `admins`, `household`, `relatives`, `friends`) |
| Immich | Photos and videos | `immich` | `media` | Yes |
| Plex | Media server | `theater` | `theater` | No |
| Sonarr, Radarr, Lidarr, Prowlarr | Media management | `theater` | `theater` under `/arr/<app>` | No |
| qBittorrent | Downloads | `theater` | none (LAN only; seeding port on `.200`) | No |
| Jellyfin | Media server | `theater` | `cinema` | No |
| Seerr | Film and series requests for people with a Plex share ([docs/seerr.md](docs/seerr.md)) | `seerr` | `wishlist` | No (Plex sign-in only) |
| Paperless-ngx | Documents: web upload, OCR, nightly plain-file export ([docs/paperless.md](docs/paperless.md)) | `paperless` | `archive` | Yes (a private space per person; the household shares by default) |
| Mealie | Recipes | `mealie` | `cook` | Yes |
| Home Assistant, Mosquitto, Zigbee2MQTT | Home automation ([docs/home-automation.md](docs/home-automation.md)) | `home` | `home` | Yes (Home Assistant) |
| evcc | Car charging from the solar surplus ([docs/home-automation.md](docs/home-automation.md#charging)) | `evcc` | `charge` | Yes (groups `admins`, `household`) |
| Syncthing | Device sync | `syncthing` | `syncthing` (UI); sync on `.201` | Yes (UI, group `admins`) |
| Jamulus | Playing music together live ([docs/jamulus.md](docs/jamulus.md)) | `jamulus` | `jam` (UDP 41124 on `.202`) | No (no login in Jamulus) |
| Keycloak | Single sign-on, realm `homelab` | `keycloak` | `auth` | - |
| Grafana, Prometheus, Alertmanager | Monitoring | `monitoring` | `grafana` | Yes (Grafana) |
| Argo CD | GitOps controller | `argo` | `argo` | Yes |
| Headlamp | Read-only Kubernetes web UI | `headlamp` | `headlamp` | Yes (group `admins`) |
| Homelab dashboard | Public availability, cluster and project figures ([docs/homelab-dashboard.md](docs/homelab-dashboard.md)) | `homelab-dashboard` | `homelab.nedsi.io` | No (public, read-only) |
| Tech radar | What the homelab uses, tries, assesses and holds, and why ([docs/techradar.md](docs/techradar.md)) | `website` | `techradar.nedsi.io` | No (public, static) |
| Drum charts | The drum charts of `ned-si/drum-charts`, to read or download as PDF ([docs/drum-charts.md](docs/drum-charts.md)) | `website` | `charts.nedsi.io` | No (public, static) |

Hostnames are prefixes of `lilalala.com` unless written in full. Plex and
Jellyfin stay off SSO so their TV apps can sign in.

## Platform

| Component | Role | Managed by |
| --- | --- | --- |
| Argo CD | App-of-apps: `root` -> `layer-infrastructure`, `layer-platform`, `layer-apps` -> one Application per app | Itself: Application `argocd` (release `argocd`, chart argo-cd) in namespace `argo`, values in [`bootstrap/argocd-values.yaml`](bootstrap/argocd-values.yaml); installed by hand once on a fresh cluster |
| Cilium | CNI, kube-proxy replacement, L2-announced LoadBalancer IP pools, Gateway API | Argo CD (release name `cilium`), values in [`infrastructure/cilium/values.yaml`](infrastructure/cilium/values.yaml); installed by hand once on a fresh cluster |
| Talos | OS, kubelet, etcd, control plane, Kubernetes API VIP `192.168.1.11` | Machine configs rendered from [`talos/`](talos) by talosctl, applied with `task talos:*` ([docs/talos.md](docs/talos.md)) |
| Cilium Gateway | Shared Gateway `gateway/shared` for every public hostname, on `192.168.1.254` | Argo CD |
| cert-manager | Certificates, ClusterIssuer `letsencrypt`, DNS-01 via Cloudflare | Argo CD |
| external-dns | Cloudflare records for every HTTPRoute and annotated LoadBalancer Service, upsert only | Argo CD |
| CloudNativePG | PostgreSQL for Immich, Keycloak, Mealie, Sonarr, Radarr, Lidarr and Prowlarr | Argo CD |
| democratic-csi | iSCSI volumes on TrueNAS | Argo CD (release name `iscsi`), values in [`infrastructure/democratic-csi/values-iscsi.yaml`](infrastructure/democratic-csi/values-iscsi.yaml); driver config sealed in [`infrastructure/secrets/`](infrastructure/secrets) |
| kube-prometheus-stack | Prometheus, Alertmanager, Grafana | Argo CD |

The public WAN IP is set in one place only: `--default-targets` in
[`infrastructure/external-dns/values.yaml`](infrastructure/external-dns/values.yaml).
Ingresses carry no target annotation. When the ISP changes it, follow
[docs/runbooks/wan-ip-change.md](docs/runbooks/wan-ip-change.md).

Chart versions live next to each Application in
[`clusters/homelab/`](clusters/homelab), and in [`ci/helm-releases.yaml`](ci/helm-releases.yaml) for the releases
installed with the Helm CLI.

## Networking

```mermaid
flowchart LR
  internet((Internet)) --> router[ISP router 192.168.1.1]
  router -- "80, 443 TCP" --> gw[Gateway shared .254]
  router -- "22000 TCP+UDP" --> st[syncthing-protocol .201]
  router -- "50000 TCP" --> qb[qbittorrent-seed .200]
  gw --> apps[Services]
  apps --> nas[(TrueNAS .228)]
```

| Address | Use |
| --- | --- |
| `192.168.1.0/24` | Home LAN |
| `192.168.1.1` | ISP router: gateway, DHCP, DNS forwarder |
| `192.168.1.50`-`.199` | DHCP pool |
| `192.168.1.11` | Kubernetes API VIP (held by Talos on a control plane), port 6443 |
| `192.168.1.247` | `homelab-cp-1` |
| `192.168.1.238` | `homelab-cp-2` |
| `192.168.1.239` | `homelab-cp-3` |
| `192.168.1.240` | `homelab-w-1` (worker) |
| `192.168.1.228` | TrueNAS SCALE (iSCSI, NFS, SMB) |
| `192.168.1.20` | Raspberry Pi, Zigbee coordinator over ser2net, static on the Pi ([docs/home-automation.md](docs/home-automation.md#zigbee)) |
| `192.168.1.200`-`.227` | Cilium pool `pool-2` (LoadBalancer Services) |
| `192.168.1.200` | `theater/qbittorrent-seed`, pinned |
| `192.168.1.201` | `syncthing/syncthing-protocol`, pinned |
| `192.168.1.202` | `jamulus/jamulus`, pinned |
| `192.168.1.254` | Cilium pool `pool-1`: `gateway/cilium-gateway-shared`, pinned |

Nodes use static addresses outside the DHCP pool. Pinned LoadBalancer IPs use
the `lbipam.cilium.io/ips` annotation so the router port forwards stay valid.

## Repository layout

The project is two repositories, both active:

- [`ned-si/homelab`](https://github.com/ned-si/homelab), this one: the
  cluster, its apps, the sites and their generators.
- [`ned-si/drum-charts`](https://github.com/ned-si/drum-charts): the drum
  chart sources. Its signed image `ghcr.io/ned-si/drum-charts`, pinned in
  `drumcharts/source.yaml`, is the data `drumcharts/` renders for
  `charts.nedsi.io`.

| Path | Contents |
| --- | --- |
| [`clusters/homelab/`](clusters/homelab) | Argo CD objects only: `root.yaml` -> three layers (`infrastructure`, `platform`, `apps`) -> one Application per app |
| [`infrastructure/`](infrastructure) | Namespaces, Cilium pools, cert-manager, external-dns, the shared Gateway, democratic-csi |
| [`platform/`](platform) | CloudNativePG, kube-prometheus-stack, Keycloak |
| [`apps/`](apps) | Immich, Mealie, Paperless, Syncthing, the theater stack |
| `*/secrets/` | SOPS-encrypted Secrets (age), decrypted by KSOPS in Argo CD |
| [`deploy/`](deploy) | Rendered manifests Argo CD reads (`scripts/render-deploy.sh`; CI fails if stale) |
| [`bootstrap/`](bootstrap) | `root-app.yaml` (the root Application, applied once by hand), values for the `argocd` Helm release, OpenTofu for a fresh install |
| [`talos/`](talos) | The Talos nodes: versions, Image Factory schematic, the base machine config, node patches, patches; [docs/talos.md](docs/talos.md) |
| [`ci/`](ci) | Helm CLI release list, vendored CRD schemas, pinned CI Python requirements |
| [`techradar/`](techradar) | The tech radar's entries and Go generator; the page it renders is in `apps/website/techradar/` ([docs/techradar.md](docs/techradar.md)) |
| [`drumcharts/`](drumcharts) | The Go generator of `charts.nedsi.io` and the pin of its data, `source.yaml`; `site-publish` renders it into the `homelab-site` image ([docs/drum-charts.md](docs/drum-charts.md)) |
| [`esphome/`](esphome) | The boards' ESPHome firmware, the hash-pinned ESPHome lock and the encrypted build secrets; built and flashed from the Mac by `scripts/esphome.sh` ([runbook](docs/runbooks/esphome-devices.md)) |
| [`scripts/`](scripts) | CI entry points (`scripts/ci/`), read-only cluster smoke suite (`smoke.sh`), guarded merge (`pr-merge.sh`), Trivy gate |
| [`tests/`](tests) | pytest and bash tests for the scripts |
| [`docs/`](docs) | Architecture, networking, bootstrap, backups, secrets, observability, decisions, runbooks, [roadmap](docs/roadmap.md) |
| [`.github/workflows/ci.yaml`](.github/workflows/ci.yaml) | CI |

Every Application tracks `main` and syncs automatically with self-heal. App
leaves prune. The root, the layers,
`namespaces`, `cilium`, `democratic-csi` and the leaves that ship CRDs do not. Every PVC, CNPG Cluster, StatefulSet and Namespace
carries `argocd.argoproj.io/sync-options: Delete=false,Prune=false`, and no
Application has a cascading finalizer. The photo library PVC `immich/immich-data`
is in no Application at all.

## CI

Every pull request and every push to `main` runs
[`.github/workflows/ci.yaml`](.github/workflows/ci.yaml): parallel jobs,
one step per check. Inside a job every check runs even when an earlier one
fails, and the job fails if any check failed.

- `lint`: `ruff`, `yamllint`, `actionlint`, `shellcheck`, `tofu fmt` and
  `tofu validate`.
- `render`: a render of every Application and Helm release, `kubeconform`
  (strict schema validation against the cluster's Kubernetes version and the
  vendored CRD schemas), the Kyverno policies and `repo-policy` (pinned
  actions, repository invariants, secrets, leak and placeholder checks,
  `deploy/` matches its sources, kube-linter).
- `tests`: unit tests (pytest and bash) with statement coverage
  ([docs/testing.md](docs/testing.md#coverage)), and the Vector config.
- `promtool` and `alertmanager`: Prometheus rule unit tests, Alertmanager
  routing tests.
- `security`: `gitleaks` on the new commits, and the Trivy config scan.
  CRITICAL fails; HIGH fails only when it increases against the merge base.
  Waivers in [`.trivyignore.yaml`](.trivyignore.yaml) are scoped and expire.
- `talos`: generates the Talos machine configs from
  [`talos/talconfig.yaml`](talos/talconfig.yaml) with throwaway secrets,
  `talosctl validate --mode metal` on each, and checks the invariants in
  [`scripts/ci/talos-validate.sh`](scripts/ci/talos-validate.sh).
- `pr-metadata` (pull requests only): Conventional Commits, titles under 70
  characters, every commit signed and verified.

On a pull request a first job, `scope`, runs only the jobs the change can
affect; shared inputs (`.github/`, `scripts/ci/`, `ci/`, the renderers),
pushes to `main` and a daily run run all of them
([path scoping](docs/testing.md#path-scoping)). A last job, `ci`, passes
when every job succeeded or was skipped because `scope` ruled it out.
`ci` is the only required check, for branch protection and for
`scripts/pr-merge.sh`.

Every action is pinned to a commit SHA and every tool to a version and checksum.

## How work is planned

From an idea to the cluster, every step leaves a record
([.kiro/specs/README.md](.kiro/specs/README.md#from-idea-to-done)):

1. **Idea**: an issue, labelled by area (`area/*`) and kind: `type/task`
   (one PR), `type/spec` (several PRs, needs a design), `type/research`,
   `type/operator` (hands-on). It sits in Backlog on the
   [board](https://github.com/users/ned-si/projects/1).
2. **Spec** (for `type/spec`): a change spec in `.kiro/specs/<name>/`,
   requirements, design with the rejected alternatives, tasks; its header
   links the issue. The owner reviews it: Spec drafted.
3. **Work**: one PR per task, `Spec: <name>#<task>` in its description, CI
   the gate. In progress.
4. **Done**: each task ticked with its PR; after the last tick the spec
   closes: folded into the area spec (how the area works today) and the
   decisions, deleted, a closed line in the index
   ([closing](.kiro/specs/README.md#closing-a-change-spec)); the issue
   closes.

## How changes reach the cluster

1. Branch from `main`, commit signed Conventional Commits.
2. Open a pull request. CI must be green.
3. Merge with `scripts/pr-merge.sh <pr-number>`, which squash-merges
   through GitHub auto-merge. It refuses a closed, draft or red pull
   request, and any pull request while the `MERGE_FREEZE` variable is set.
   Merges from this machine are serialised by a lock in the git common dir
   (`.git/pr-merge.lock`): inside it the script rebases a branch that
   needs it with the operator's signing key, pushes it with
   `--force-with-lease`, turns on auto-merge
   (`gh pr merge --auto --squash --match-head-commit <sha>`) and polls the
   REST API until GitHub has merged it, rebasing again (3 times at most) if
   it needs it again first. While `main` requires up-to-date branches, a
   branch behind `main` needs it; for now it does not, and only a conflict
   does ([docs/decisions.md](docs/decisions.md#merging-without-an-up-to-date-branch)).
   A waiting run logs the holder once a minute and gives
   up after 60 minutes; a lock whose process is gone, or that was not
   refreshed for 30 minutes, is broken. The Renovate train
   ([`renovate-next`](.github/workflows/renovate-next.yaml)) rebases
   nothing while another pull request with auto-merge on is up to date and
   running `ci`, so no new update moves `main` under the merge.
4. That is the deployment. Every Application tracks `main`, so Argo CD
   applies the merge within its sync interval (3 minutes), Argo CD's own
   release included. Rollback is a revert pull request, opened automatically
   when a merge degrades its Application
   ([docs/decisions.md](docs/decisions.md#automatic-rollback)).

Check what is deployed:

```sh
kubectl -n argo get applications \
  -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status,REVISION:.status.sync.revision
```

Expected output: every Application is `Synced` and `Healthy`.
Single-source Applications show the SHA of the latest commit on `main`.
Multi-source ones (the Helm charts) leave `REVISION` empty.

## Status and roadmap

- Ingress: the shared Cilium Gateway serves every public hostname on
  `192.168.1.254`; there is no ingress controller.
- Backups: nightly restic jobs copy files and dumps to S3 (and the photo
  library to the NAS); every Postgres cluster archives WAL and takes daily base
  backups to S3 through the Barman Cloud plugin (point-in-time, 30 days); etcd
  relies on snapshots taken by hand.
  Data PVs are on reclaim policy `Retain`
  ([details](docs/backups.md#reclaim-policy)).
- Alerting: Alertmanager pages through ntfy when a person has to act, muted
  23:00 to 08:00 except a full Gateway outage
  ([docs/sre.md](docs/sre.md#paging)).
- What is next: the [board](https://github.com/users/ned-si/projects/1) (one issue per item) and the themes in
  [docs/roadmap.md](docs/roadmap.md); work in flight is in [.kiro/specs/](.kiro/specs/README.md).
