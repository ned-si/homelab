# Design: preprod-on-talos

## Overview

The `preprod` job moves from kind to a Talos cluster that
`talosctl cluster create docker` starts on a GitHub-hosted arm64 runner.
The cluster runs the Kubernetes version of `talos/talconfig.yaml` (the
exact patch the nodes run, or a version given to a manual dispatch),
Talos at `TALOSCTL_VERSION`, and Cilium with the repository's chart
version and values. On it the stage runs the same three checks as today:
the CRDs, a server-side dry run of all of `deploy/`, and the boot of the
listed stateless workloads, now at their pinned digests and on their
arm64 variants. A Renovate pull request that moves `kubernetesVersion` is
rehearsed at the new version as soon as the stage's Talos
(`TALOSCTL_VERSION`) supports that minor; the kubelet image it needs is
the one that pull request is made from. The kind
job stays and gates, renamed `preprod-kind`, while the Talos job runs on
trial without gating; after 30 consecutive green runs the Talos job gates,
and kind leaves in its own pull request. The `talos-upgrade` job, which
the Talos rollout on #2858 uses, is not changed.

## Today

Read on 2027-01-02 at `origin/main` `25f5a03a`.

- **The kind stage.** Job `preprod` in `.github/workflows/ci.yaml`,
  `ubuntu-26.04` (amd64), timeout 15 minutes. kind v0.33.0 creates one
  node from `KIND_NODE_IMAGE` (`kindest/node:v1.37.0@sha256:...`), which
  repo-policy `k8s-version-match` keeps on the minor of
  `kubernetesVersion` (v1.37.4). `scripts/ci/kind-preprod.sh` installs the
  CRDs, dry-runs `deploy/` and boots `ci/kind-workloads.txt` (6
  Deployments: two Valkeys, the dashboard's web role, Jamulus, the portal,
  the o11y load generator). The node image, the workload images and the
  CRD sources are cached; the workload images are loaded under their tags
  with the digests stripped, because a pull keeps only the runner's
  platform of a multi-arch index. The job's median is 3.6 minutes (#2196)
  and it took 3.5 to 4 minutes on the pushes to `main` of 2027-01-01 and
  2027-01-02; those `ci` runs completed 7 to 11 minutes after they started.
- **Why #2647 waits.** Its last run (51798559249, 2026-12-25) fails the
  `render`, `talos` and `tests` jobs, and so `ci`, for three causes:
  `k8s-version-match` in `render` (`K8S_VERSION` and `KIND_NODE_IMAGE` on
  1.37); Talos 1.14's support matrix (1.33 to 1.37), which the `talos`
  job's `talos-genconfig` applies and which also fails `tests`, because
  `tests/bash/test_talos_lib.sh` renders the repository's talconfig and
  meets that check before the case it tests; and a stale base
  (`secret-before-consumer`). Without a kindest/node v1.38.0 image,
  `KIND_NODE_IMAGE` cannot move to 1.38 and `preprod` cannot run it,
  whatever else is fixed.
- **The Talos rehearsal.** Job `talos-upgrade`
  (`scripts/ci/talos-upgrade-rehearsal.sh`) creates a QEMU cluster (one
  control plane, one worker) with the repository's Talos patches and
  Cilium, upgrades Talos and Kubernetes and checks a smoke workload, the
  Gateway and the metrics firewall. It runs only when the `talos` job plans
  it (a version, the script, `TALOSCTL_VERSION`, Cilium or the Gateway API
  changes). On #2858 it took 5 min 44 s (run 51848145277, 2026-12-25).
- **Release dates.** Kubernetes v1.38.0: 2026-12-16.
  `ghcr.io/siderolabs/kubelet:v1.38.0`: by 2026-12-17 (#2647 opened then).
  Talos v1.15.0, which supports Kubernetes 1.33 to 1.38: 2026-12-23.
  `TALOSCTL_VERSION` moved to v1.15.0 by hand: 2026-12-25 (#3101).
  kindest/node v1.38.0: not published on 2027-01-02.

## Candidates

| Candidate | How soon a new minor runs | Fidelity to the cluster | Wall time and runner | Flakiness | Maintenance |
|---|---|---|---|---|---|
| kind, pinned `kindest/node` (today) | Waits for a kind release: 1.38 has none 17 days after its release | kubeadm node in a container, kindnet and kube-proxy, amd64, digests stripped | 3.6 min median, everything cached; any runner | Stable | `KIND_VERSION`, its sha256 and a node digest per minor, by hand, after kind ships |
| kind, node image built in CI (`kind build node-image` from the release) | Same day only when the current kind can build and boot the minor; a minor with kubeadm or cgroup changes waits for kind anyway | As today | +4 to 6 min per new version (then cached) | A build step per version | Keeps kind, which the operator asked to drop |
| **Talos in Docker** (`talosctl cluster create docker`) | When the stage's Talos (`TALOSCTL_VERSION`) supports the minor and `ghcr.io/siderolabs/kubelet:<version>` exists (the image Renovate's pull request comes from); the nodes need the same Talos support. For 1.38: 2026-12-25, 9 days after the release | Talos's own control plane configuration (Pod Security defaults, authentication, audit as in `talos/base/`), Cilium with the repository's values, no kube-proxy, arm64 images at their digests; the runner's kernel, not Talos's | Estimated 7 to 9 min (no image cache, Cilium about 2 min, the dashboard's web role is ready 120 s after start); Docker only, no KVM, no sudo, runs on arm64 | New; pulls from ghcr.io, registry.k8s.io, quay.io and Docker Hub | talosctl is already pinned and moved for the rollout; one image digest moves with `TALOSCTL_VERSION`; nothing per Kubernetes version; four arm64 checksums |
| Talos in QEMU (the `talos-upgrade` provisioner) | As Talos in Docker | As Talos in Docker, plus Talos's kernel and boot; amd64 only (arm64 runners have no KVM, and emulation is too slow) | Estimated 8 to 10 min (VM boot, disk image from the Image Factory); KVM and sudo | Proven by `talos-upgrade`; adds the Image Factory as a dependency | As Talos in Docker, plus the schematic; invites sharing code with the job the rollout uses |
| kubeadm on the runner | Same day (pkgs.k8s.io, dl.k8s.io) | No Talos: the API server flags, Pod Security defaults and authentication config are copied by hand and drift; CNI by hand; arm64 possible | Estimated 5 to 7 min (packages, `kubeadm init`, CNI) | apt mirrors and the runner's own state | A package repository per minor and per-version checksums for kubeadm, kubelet, cri-tools and the CNI plugins per architecture; `hold` on the radar since the cluster left it |
| k3s or k3d | A k3s minor ships 1 to 3 weeks after upstream | Other components (kine, Flannel, its own add-ons) | Fast | Stable | Another distribution to track |
| minikube | Downloads any version on release day | kubeadm in a container, as kind | Similar to kind | Similar to kind | Another tool with its own base image |
| envtest (kube-apiserver and etcd binaries) | Same day | API only: no kubelet, no scheduler, so no boot | About 1 min | Stable | Binaries per version |

## Decision

**Talos in Docker, on an arm64 runner, at `talos/talconfig.yaml`'s
Kubernetes version.**

1. *A new minor.* The stage can run a version once its Talos supports
   the minor and Sidero has published the kubelet image. The kubelet image
   is the one Renovate watches, so it is there when the pull request
   opens. For 1.38: the release on 2026-12-16, #2647 on 2026-12-17, Talos
   v1.15.0 on 2026-12-23, and `TALOSCTL_VERSION` moved to v1.15.0 by hand
   on 2026-12-25 (#3101). The earliest 1.38 rehearsal was therefore
   2026-12-25, 9 days after the release, against 17 days and counting for
   kind. The wait that remains is Talos's support plus that hand bump, and
   the live upgrade needs both anyway: the nodes cannot run a minor before
   their Talos supports it. The stage is then never later than the cluster
   can move. A rehearsal on the day a minor is released holds only for a
   minor the pinned Talos already supports.
2. *Fidelity.* Talos generates the API server, admission, authentication
   and audit configuration the nodes run (`talos/base/` is that output,
   frozen), so the dry run meets the same Pod Security defaults. Cilium
   runs with the nodes' values and no kube-proxy. On an arm64 runner the
   boot runs the `linux/arm64` image variants at the digests Argo CD
   deploys: CI already checks that each digest has an arm64 variant (#2310);
   this stage shows that the variant starts. What Docker cannot give (the
   Talos kernel, boot, upgrades, the firewall) stays with `talos-upgrade`
   on QEMU.
3. *Maintenance.* The Kubernetes version needs no new pin: Renovate moves
   `kubernetesVersion`, and the stage reads it. talosctl is already pinned
   and moved by hand for every Talos minor (docs/talos.md, Upgrades); the
   stage adds one image digest that moves in the same edit. kind's pins
   and its wait disappear.
4. *Runner.* Docker needs no KVM and no sudo, so the job runs on arm64,
   and containers start faster than VMs boot.

Rejected, with the main reason: kind with a built node image (keeps kind
and still waits when a minor needs a new kind), Talos in QEMU (amd64 only,
slower, and the obvious code sharing would touch the job the rollout
uses), kubeadm (the nodes' control plane configuration would be copied by
hand, and per-version package checksums), k3s (ships later than
upstream), minikube (kind's fidelity with another tool), envtest (no
boot).

### Which Talos

The stage runs Talos at `TALOSCTL_VERSION`, image `PREPROD_TALOS_IMAGE`
(`ghcr.io/siderolabs/talos:<TALOSCTL_VERSION>@sha256:<index digest>`), not
`talosVersion`. `talosctl cluster create docker` generates the machine
config with the client's own version contract and has no `--talos-version`
flag (v1.14.8's help), so a node image of the client's version avoids a
client and node skew without a second talosctl pin. repo-policy
`talosctl-version-match` keeps `TALOSCTL_VERSION` on `talosVersion`'s
minor or the next one, so the stage runs the nodes' Talos minor or the one
they move to next. Today that is v1.15.0, which the 1.38 rehearsal needs.
Rejected: the `talosVersion` image (skew with talosctl v1.15.0, or a
second talosctl pin), and the image by tag (every image is pinned by
digest).

`PREPROD_TALOS_IMAGE` carries no `# renovate:` comment. The generic regex
manager in `.github/renovate.json5` matches any `[A-Z][A-Z0-9_]*:` key
after such a comment and would read `ghcr.io/siderolabs/talos:v1.15.0` as
the version. It is moved by hand in the same edit as `TALOSCTL_VERSION`,
and repo-policy fails when the two disagree.

### Images pulled by tag

Talos pulls the kubelet, `kube-apiserver`, `kube-controller-manager`,
`kube-scheduler`, etcd and CoreDNS by the tags it derives from the stage
Kubernetes version, as on the nodes: `talos/talconfig.yaml` pins no digest
for them. This is the one exception to "every image to a digest"
(Requirement 5.5): a digest per Kubernetes version is exactly the
per-version pin Requirement 2.2 removes. The Cilium images come by digest
from the chart's defaults (the repository's values override none). Every
workload image of the boot comes by digest from `deploy/`. Task 3
records the exception in `docs/testing.md`, "Why it is like this".

### Which Kubernetes

`kubernetesVersion` of `talos/talconfig.yaml` at the checked-out commit:
the exact version tuppr applies to the nodes (v1.37.4), where kind runs
v1.37.0 and kubeconform's `K8S_VERSION` v1.37.1. A `workflow_dispatch`
input `preprod_kubernetes` overrides it for a manual rehearsal. Rejected:
`K8S_VERSION` (kubeconform's schema version, moved only when an upgrade is
recorded, so it lags the pull request that asks for the upgrade).

### Names

The Talos job takes the final name `preprod` in task 1, and the kind job
becomes `preprod-kind`. The scope stays `preprod` for both. The job that
stays keeps its name, the docs say `preprod` throughout, and task 6 only
deletes.

## Technology stack

Locked with this design:

- GitHub-hosted runner `ubuntu-26.04-arm` (arm64, Docker, jq and
  `docker manifest` from the image); the fallbacks, in order, are in
  [Risks and fallbacks](#risks-and-fallbacks) 2.
- `talosctl` at `TALOSCTL_VERSION`, provisioner `cluster create docker`.
- Talos `PREPROD_TALOS_IMAGE`; the kubelet
  (`ghcr.io/siderolabs/kubelet`) and control plane images
  (`registry.k8s.io`) as Talos pulls them for the stage Kubernetes version.
- Cilium with `helm` at `HELM_VERSION`, chart version from
  `ci/helm-releases.yaml`, values `infrastructure/cilium/values.yaml`.
- `kubectl` at `KUBECTL_VERSION` (v1.36.3, the renderer's pin), `yq` at
  `YQ_VERSION`.
- Bash (`set -euo pipefail`, shellcheck clean) for
  `scripts/ci/talos-preprod.sh`; Python 3 standard library for
  `ci_scope.py` and `repo_policy.py`; pytest and `tests/bash/lib.sh` for
  the tests.

## The Talos stage

### The job

In `.github/workflows/ci.yaml`, after `preprod-kind`:

```yaml
  # Pre-production on a throwaway Talos cluster in Docker
  # (scripts/ci/talos-preprod.sh, docs/testing.md): CRDs, a server-side dry
  # run of deploy/, the listed workloads booted on arm64, at talconfig's
  # Kubernetes version. On trial: continue-on-error, and `ci` only warns.
  preprod:
    needs: scope
    if: ${{ !cancelled() && needs.scope.outputs.preprod != 'false' }}
    runs-on: ubuntu-26.04-arm
    timeout-minutes: 20
    continue-on-error: true
    permissions:
      contents: read
    env:
      PREPROD_KUBERNETES: ${{ inputs.preprod_kubernetes }}
```

Steps, in order: checkout (`persist-credentials: false`); restore tool
archives (key `tools-arm64-preprod-${{ env.TALOSCTL_VERSION }}-${{ env.KUBECTL_VERSION }}-${{ env.HELM_VERSION }}-${{ env.YQ_VERSION }}`,
restore key `tools-arm64-preprod-`, a prefix no other job uses);
`scripts/ci/install-tool.sh talosctl kubectl helm yq`; save tool archives
(as the other jobs do); cache the CRD sources (`actions/cache`, path
`${{ runner.temp }}/talos-preprod-cache/crd-sources`, key
`preprod-crds-${{ hashFiles('ci/schemas/SOURCES.txt') }}`); `versions`
(id `versions`); `create` (id `create`, env `KUBERNETES: ${{ steps.versions.outputs.kubernetes }}`);
`dry-run`; `boot` (`if: ${{ !cancelled() && steps.create.outcome == 'success' }}`,
so a dry-run failure still boots, as today); `logs` (`if: ${{ failure() }}`);
`destroy` (`if: ${{ always() }}`).

`workflow_dispatch` gains one input next to `from_talos` and
`from_kubernetes`:

```yaml
      preprod_kubernetes:
        description: Kubernetes version for the preprod cluster, vX.Y.Z (default talos/talconfig.yaml's)
        type: string
        default: ""
```

The input reaches the script only as the environment variable
`PREPROD_KUBERNETES`, never interpolated into a `run:` line.

New `env:` pins: `PREPROD_TALOS_IMAGE`, `TALOSCTL_ARM64_SHA256`,
`KUBECTL_ARM64_SHA256`, `HELM_ARM64_SHA256`, `YQ_ARM64_SHA256`.
`.github/actionlint.yaml` lists `ubuntu-26.04-arm` with `ubuntu-26.04`.

### The script

`scripts/ci/talos-preprod.sh <stage>`, one function per stage, state under
`$WORK` (default `$RUNNER_TEMP/talos-preprod`), cluster name `preprod`,
`TALOSCONFIG=$WORK/talosconfig`, `KUBECONFIG=$WORK/kubeconfig`. The
cached CRD sources live under `$CACHE_DIR/crd-sources`, with
`CACHE_DIR=${CACHE_DIR:-$RUNNER_TEMP/talos-preprod-cache}`, the path the
workflow's cache step names. `ROLLOUT_TIMEOUT` defaults to `300s`, not
kind's 180 s: the nodes pull every image cold, where kind loads them
before the boot, and the dashboard's web role already needs 120 s of
kind's 180 s. The node addresses are the docker provisioner's defaults
on its `10.5.0.0/24` subnet: `CP=10.5.0.2`, `WORKER=10.5.0.3`. Its
repository inputs are one array, `READS`, which the scope guard test reads:
`deploy/`, `ci/kind-workloads.txt` (from task 2 `ci/preprod-workloads.txt`),
`ci/schemas/SOURCES.txt`, `ci/helm-releases.yaml`, `ci/talos-preprod/`,
`ci/talos-rehearsal/no-flannel.yaml`, `talos/talconfig.yaml`,
`talos/patches/kube-proxy.yaml`, `talos/patches/security-profile.yaml`,
`infrastructure/cilium/values.yaml`.

| Stage | Does |
|---|---|
| `versions` | Picks the Kubernetes version (`PREPROD_KUBERNETES`, else `yq -e .kubernetesVersion talos/talconfig.yaml`), checks its form, checks that `PREPROD_TALOS_IMAGE` is set, checks that `ghcr.io/siderolabs/kubelet:<version>` exists (`docker manifest inspect`), writes `kubernetes=<version>` to `$GITHUB_OUTPUT` and prints one line with both versions |
| `create` | `docker pull "$PREPROD_TALOS_IMAGE"`; starts `talosctl cluster create docker` in the background; waits for the talosconfig; `talosctl config endpoint "$CP"`, `talosctl config node "$CP"`, then `retry 300 talosctl kubeconfig --force "$KUBECONFIG"`, as the rehearsal does; waits for `/readyz`; installs the CRDs; installs Cilium; waits for the create process; `kubectl wait --for=condition=Ready node --all --timeout=300s`; checks the versions the cluster runs (below); prints `kubectl get nodes -o wide` |
| `dry-run` | As `kind-preprod.sh dry-run`: the namespaces of `deploy/infrastructure/namespaces/` and every namespace `deploy/` names, then `kubectl apply --server-side --force-conflicts --field-manager=argocd-controller --dry-run=server -f deploy/ -R`, printing every line that is not an accepted object and the summary `dry-run: <n> objects accepted from <m> files, rc=<rc>` |
| `boot` | Validates the workload list, applies each file server-side as written (digests kept), then the checks of `kind-preprod.sh boot`: each Deployment rolls out within `ROLLOUT_TIMEOUT` (300 s), each Service has a ready endpoint within 60 s, each Valkey answers `PING` within 5 attempts; summary `boot: <n> Deployment(s), <m> Service(s), rc=<rc>` |
| `logs` | Nodes, all pods, recent events, `cilium-dbg status`, `talosctl services` on both nodes, the last 50 lines of the create log; never fails |
| `destroy` | `talosctl cluster destroy --name preprod --state "$WORK/state"`; never fails |

The version check at the end of `create` makes Requirement 1.2 a fact the
job asserts, not a line someone reads in the log. It fails the step with
one `::error::talos-preprod: <what> is <seen>, expected <wanted>` per
mismatch when any of these differs:

- every node's `.status.nodeInfo.kubeletVersion` and `$KUBERNETES`;
- `kubectl version -o json | jq -r .serverVersion.gitVersion` and
  `$KUBERNETES`;
- the server tag `talosctl -n "$CP" version` and `talosctl -n "$WORKER"
  version` report, and `TALOSCTL_VERSION`.

On success it prints `versions: talos <v> on 2 nodes, kubelet <v> on 2
nodes, apiserver <v>`, the line acceptance 1 and 3 read.

The CRD, dry-run and boot functions are copies of `kind-preprod.sh`'s,
less the image loading and the digest stripping. The kind script stays
byte-for-byte as it is (task 2 changes only its list path), so the gate
does not change while the trial runs; task 6 deletes the old copy.
Rejected: a shared library sourced by both scripts, which would change
the gating stage in the pull request that adds its replacement.

### Cluster shape

```sh
talosctl cluster create docker --name preprod --state "$WORK/state" \
  --image "$PREPROD_TALOS_IMAGE" --kubernetes-version "${KUBERNETES#v}" \
  --workers 1 --cpus-controlplanes 2.0 --cpus-workers 2.0 \
  --memory-controlplanes 3GiB --memory-workers 3GiB \
  --talosconfig-destination "$TALOSCONFIG" \
  --config-patch @talos/patches/security-profile.yaml \
  --config-patch @ci/talos-rehearsal/no-flannel.yaml \
  --config-patch @ci/talos-preprod/registry-mirrors.yaml \
  --config-patch-controlplanes @talos/patches/kube-proxy.yaml
```

- One control plane and one worker fit the runner (4 vCPUs, 16 GB), as
  in the rehearsal. The workloads land on the worker: Talos's default
  keeps them off the control plane, where the nodes allow them, which no
  boot check depends on.
- Patches: the nodes' `kube-proxy.yaml` (no kube-proxy, Cilium replaces
  it) and `security-profile.yaml` (workload isolation off, as on the
  nodes); the rehearsal's `no-flannel.yaml` (read, not changed); and
  `ci/talos-preprod/registry-mirrors.yaml`, a CI-only patch that sends
  `docker.io` pulls to `https://mirror.gcr.io` first, with Talos's fallback
  to Docker Hub left on. Not applied: `sysctls.yaml` (host `vm.*` keys
  cannot be set from a container), the firewall, metrics and Talos API
  patches (nothing in the stage reads them), the node and tailnet patches.
- The mirror changes only the transport: every workload image is pulled
  by digest, so a mirror cannot serve other content. Docker Hub is the one
  registry that limits anonymous pulls, and the runners share addresses;
  two boot images come from it (`python`, `valkey`).
- Cilium: `helm install cilium cilium --repo <repo> --version <version>
  --namespace kube-system -f <values> --wait --timeout 10m`, with repo,
  version and values read from `ci/helm-releases.yaml` as the rehearsal
  does. It goes in after the CRDs, so the Gateway API CRDs (vendored in
  `deploy/infrastructure/gateway-api/`) exist when the agent and operator
  start, as on the nodes.

## Inputs and validation

| Input | Required | Rule | On failure |
|---|---|---|---|
| `PREPROD_KUBERNETES` (dispatch input) | No; empty means talconfig's | `^v[0-9]+\.[0-9]+\.[0-9]+$` | `versions` exits 1 with `::error::talos-preprod: preprod_kubernetes '<value>' is not vX.Y.Z`; nothing created |
| `kubernetesVersion` in `talos/talconfig.yaml` | Yes (when no input) | the same pattern | `versions` exits 1 naming the file and the value |
| `PREPROD_TALOS_IMAGE` | Yes | set and non-empty in the script; its full form is repo-policy's (below) | `versions` exits 1: `PREPROD_TALOS_IMAGE is not set` |
| `ghcr.io/siderolabs/kubelet:<version>` | Yes | `docker manifest inspect` succeeds, 3 attempts 10 s apart | `versions` exits 1: `ghcr.io/siderolabs/kubelet:<version> does not exist (not published yet, or ghcr.io unreachable)` |
| Workload list lines | At least one Deployment | each non-blank, non-comment line is a path under `deploy/` that exists (file or directory) | `boot` exits 1 naming the line number and the path, before it applies anything; a list with no Deployment fails as today |
| CRD sources | Yes | sha256 of each file equals its line in `ci/schemas/SOURCES.txt` | `create` exits 1 naming the URL; the cached copy is deleted |

The pins are static facts, so repo-policy owns them at render time, before
any job uses them: `talosctl-version-match` also fails when
`PREPROD_TALOS_IMAGE` is missing, is not `ghcr.io/siderolabs/talos`,
carries a tag other than `TALOSCTL_VERSION` or has no
`@sha256:<64 hex>`. The message says to move it with `TALOSCTL_VERSION`.

## Error handling

Every failure is fatal for its step and shows as an `::error::` annotation
or a `FAIL` line; nothing is retried beyond the bounded waits named here.
During the trial the job's failure reaches `ci` as a warning (below); after
promotion it fails `ci`.

| Operation | Fails when | Then |
|---|---|---|
| Tool install | download fails after curl's retries, or a sha256 differs | `install-tool.sh` exits 1 naming the URL (as today) |
| Talos image pull | `docker pull` fails 3 times, 10 s apart | `create` exits 1 with the image |
| Cluster create | no talosconfig, kubeconfig or `/readyz` within 5 minutes each, or the create process exits non-zero | `create` prints the create log and exits 1 (`::error::` with the stage) |
| Nodes Ready | a node is not Ready within 300 s | `create` exits 1; the `logs` step prints nodes, pods and `talosctl services` |
| Version check | a kubelet, the API server or a node's Talos is not at the expected version | `create` exits 1 with one `::error::` per mismatch (seen and expected); the dry run and boot do not run |
| CRD install | a CRD is not `Established` within 120 s | `create` exits 1 |
| Cilium | `helm --wait` times out (10 min) | `create` exits 1; the `logs` step prints Cilium's pods and status |
| Dry run | the API server refuses an object | prints each refused line, exits with kubectl's code; `boot` still runs |
| Boot, Deployment | not rolled out in 300 s | `FAIL  deployment <ns>/<name>` with describe, pods and 30 log lines; the next checks still run; exits 1 at the end |
| Boot, Service | no ready endpoint in 60 s | `FAIL  service <ns>/<name> has no ready endpoint`; exits 1 at the end |
| Boot, Valkey | no `PONG` in 5 attempts | `FAIL  valkey <ns>/<name> does not answer PING`; exits 1 at the end |
| Logs, destroy | anything | ignored (`|| true`), the step passes |
| Job timeout | 20 minutes after the job starts | GitHub stops the job, reported `failure` or `cancelled`: a red run for the trial count; during the trial `ci` warns on either |
| Runner wait | no runner picks the job up | Not bounded: `timeout-minutes` counts from the start, and GitHub cancels a queued job only after 24 hours. `ci` waits with it (see [Two jobs, one gate](#two-jobs-one-gate) and risk 2) |

## Invariants

| Invariant | Enforced by | Why there |
|---|---|---|
| `ci` is the only required check and needs every job | `tests/test_ci_workflow.py`, branch protection | A job outside `ci`'s needs could fail without failing the gate |
| The trial job cannot fail `ci` or the workflow run | `continue-on-error: true` on the job and the `ci` loop's warning rule, both tested | Either alone depends on how GitHub reports a failed job with `continue-on-error` |
| `preprod-kind` is skipped only when `scope` wrote `preprod=false` | the `ci` loop, mapping `preprod-kind` to the `preprod` scope, tested | The kind job has no scope of its own |
| Every path the stage reads runs `preprod` | the guard test over `READS` in `tests/test_ci_scope.py` | A new input without a rule would skip the stage on a change that affects it |
| The stage's Talos image follows `TALOSCTL_VERSION` and is digest-pinned | repo-policy `talosctl-version-match` | Pins are checked before any job runs them |
| The stage's Kubernetes version is talconfig's unless dispatched | `versions`, the only place that reads it, tested | One reader cannot disagree with itself |
| The cluster runs the versions the stage asked for | the version check at the end of `create`, tested with stubbed `kubectl` and `talosctl` | Talos derives the component images itself; only the running cluster shows what it derived |
| No credential reaches the job | `permissions: contents: read`, no `secrets.` in the job, tested | The job runs pull request code |

## Path scoping

In `scripts/ci/ci_scope.py` (`RULES`):

- `talos/**` gives `{"talos", "preprod", "tests"}` (was `{"talos", "tests"}`):
  the stage reads `kubernetesVersion` and two patches.
- `infrastructure/cilium/**` gives `{"talos", "preprod"}` (was `{"talos"}`):
  the stage installs Cilium with its values.
- `deploy/**` is unchanged; its comment names both stages.
- `ci/` and `scripts/ci/` are shared inputs already, so the stage's own
  files, the workload list and the patches under `ci/` run every job.

The base's `ci_scope.py` judges each pull request, so task 1 is judged by
main's rules and runs every job (it changes `scripts/ci/`). The kind stage
runs on the same scope, so it also runs for `talos/` and Cilium changes
during the trial; that costs a runner and narrows nothing.
`tests/test_ci_scope.py` gets the new expectations and a guard test that
parses `READS` in `scripts/ci/talos-preprod.sh` and asserts each path
gives `preprod`, as `test_guard_talos_plan_paths` does for the rehearsal.

## The trial

### Two jobs, one gate

From task 1 to task 5 both jobs run on every run in which `preprod` is in
scope. `preprod-kind` gates as today. `preprod` has
`continue-on-error: true`, and the `ci` loop gains two rules:

```bash
key=$j
[ "$j" = preprod-kind ] && key=preprod   # the kind stage shares the preprod scope
said=$(jq -r --arg j "$key" '.scope.outputs[$j] // ""' <<<"$NEEDS")
if [ "$result" = "success" ]; then
...                                       # the scope and skip rules, unchanged
elif [ "$result" = "skipped" ] && [ "$scope" = "success" ] && [ "$said" = "false" ]; then
  echo "skipped $j (the change cannot affect it)"
elif [ "$j" = preprod ] && { [ "$result" = failure ] || [ "$result" = cancelled ]; }; then
  echo "::warning::preprod: $result (the Talos stage is on trial and does not gate yet, docs/testing.md)"
else
```

The warning rule comes after every skip rule, so a skipped `preprod` is
still judged by the scope. It takes `cancelled` as well as `failure`,
because a job that hits `timeout-minutes` can be reported either way.

`CONDITIONAL` in `tests/test_ci_workflow.py` gains `preprod-kind`, and
`test_ci_accepts_a_skip_only_when_scope_ruled_it_out` gains the cases: a
`preprod` failure passes with a warning; a `preprod` cancelled passes with
a warning; a `preprod` skipped with `preprod=true` fails; `preprod-kind`
skipped passes only with `preprod=false`; a `preprod-kind` failure fails.

The job-level `continue-on-error` keeps the workflow run green, so the
public dashboard's CI runs on `main` and its median of successful runs do
not count a trial failure. `scripts/pr-merge.sh` reads the `ci` check
run's conclusion and waits for the workflow run to complete, so a slow
trial job delays merges by its extra minutes.

Queue time is not bounded. `timeout-minutes` counts from the moment a
runner starts the job, and `ci` needs `preprod` (Requirement 4.1), so a
missing or overloaded arm64 pool holds `ci` until GitHub drops the queued
job after 24 hours. That blocks every merge, auto-rollback's reverts
included. Two things limit it: task 1's own pull request proves the label
before anything depends on it, and risk 2 switches the runner as soon as
a run on `main` shows a long wait, without waiting for the verdict.

### The verdict

Computed once, before task 5, from the GitHub API, and pasted into the
promotion pull request:

1. The `ci` runs created since task 1 merged, newest first
   (`gh api --paginate 'repos/ned-si/homelab/actions/workflows/ci.yaml/runs?status=completed&created=>=<merge time>'`),
   less the cancelled runs and the dispatches on a branch other than
   `main` (the manual rehearsals run other versions).
2. For each run, its jobs (`gh api 'repos/ned-si/homelab/actions/runs/<id>/jobs?per_page=100'`).
   No `preprod` job, or a skipped one: the run does not count.
   Green: every step of `preprod` concluded `success` or `skipped`.
   Shared: `preprod` and `preprod-kind` both failed (a defect in the
   change, which both stages caught): the run does not count. Red:
   anything else, a job that hit its timeout included.
3. A red run is left out of the streak only when both hold:
   (a) re-running the failed `preprod` job on the same commit fails again
   at the same check (the same step and the same `FAIL` or `::error::`
   line), and (b) the promotion pull request lists the run with the issue
   that fixes it. A red run that passes on re-run is a flake and ends the
   streak; so does every other red run.
4. The streak, counted from the newest run back to the first red one,
   passes when it holds at least 30 green runs on at least 3 distinct UTC
   dates, at least 10 of them on `main`, and the stage's own timing holds.
   Each job's times come from the jobs API (`created_at`, `started_at`,
   `completed_at`), and each run compares `preprod` with `preprod-kind` in
   the same run, so the account's 20-job queue (median waits of 5 to 11
   minutes, `docs/testing.md`) counts against neither:
   - the extra wait, (`preprod` `started_at − created_at`) −
     (`preprod-kind` `started_at − created_at`), is at most 5 minutes in
     every counted run;
   - the median duration of `preprod`, `completed_at − started_at`, is at
     most 10 minutes.

   The median from the run's `run_started_at` to `preprod`'s
   `completed_at` is reported in the promotion pull request, not judged.

30 consecutive passes put the 95% upper bound of the flake rate at 10%
(rule of three). `preprod` is in scope on every push to `main` (eight
in the ten hours before 08:10 UTC on 2027-01-02) and on pull requests that
change `deploy/`, so the 3-day floor, not the count, should set the
trial's length.

## The v1.38 rehearsal

After task 3, at a time when no `ci` run of #2858 is in progress (a
dispatch runs every job, and the account runs 20 jobs at once). A manual
rehearsal with `preprod_kubernetes` set runs only on a scratch branch,
never on `main`, so every dispatch on `main` runs talconfig's version and
the verdict can count it:

1. `git push origin origin/main:refs/heads/ci/k8s-1.38-rehearsal`: a
   scratch branch at `main`, no new commit. No workflow runs on a push to a
   branch other than `main`.
2. `gh workflow run ci.yaml --repo ned-si/homelab --ref ci/k8s-1.38-rehearsal -f preprod_kubernetes=v1.38.0`.
   Its concurrency group is the branch's, so it cannot cancel a run on
   `main`. As on every dispatch, `talos-upgrade` also runs (a reinstall at
   `main`'s versions); its result is not the subject.
3. Wait in the background, polling at most 60 minutes. Read the `preprod`
   job: the `versions` stage's line (Talos v1.15.0, Kubernetes v1.38.0),
   the version check's line (`versions: talos v1.15.0 on 2 nodes, kubelet
   v1.38.0 on 2 nodes, apiserver v1.38.0`), the dry-run and boot
   summaries.
4. Record the run ID and the result on task 4. When it is red, record
   each failing check with its cause and open an issue per fix (what is
   left). A kubectl error from the two-minor skew (client v1.36.3, server
   1.38) is recorded the same way, and opens risk 8's issue now.
5. `git push origin --delete ci/k8s-1.38-rehearsal`.

#2647 is not merged or rebased, and nothing touches the live cluster.

## The Talos rollout on #2858

The rollout uses the `talos-upgrade` job on #2858. A run in progress uses
its own merge commit, so a merge to `main` never changes it; #2858's next
run takes `main`'s `ci.yaml` and scripts. Per task:

| Task | Touches the `talos-upgrade` job? | Why it stays compatible |
|---|---|---|
| 1. The Talos stage | No. It does change `install-tool.sh`, which the job calls for talosctl, kubectl and helm | The amd64 branch keeps its URLs and `<TOOL>_SHA256` keys, tested for each tool; the `talos` job's plan does not rehearse this pull request (no `TALOSCTL_VERSION`, rehearsal script, `talos/patches/` or Cilium change); `ci`'s `talos-upgrade` rule is not changed |
| 2. The list renamed | No | `ci/` is read by the kind stage and the Talos stage only |
| 3. Docs and radar | No | Documentation only |
| 4. The v1.38 run | No (a separate dispatch) | Its own branch and concurrency group; started when no #2858 `ci` run is in progress |
| 5. Promotion | No | On #2858's next run the Talos stage gates; it runs at `PREPROD_TALOS_IMAGE`, not at #2858's `talosVersion`, so it passes there exactly when it passes on `main` |
| 6. Kind removed | No | Deletes the kind job, script and pins; the `talos` and `talos-upgrade` blocks are not in the diff |
| 7. The close | No | Specs and docs only |

## Removing kind

Task 6, after task 5's run on `main` is green:

- `ci.yaml`: the `preprod-kind` job, `KIND_VERSION`, `KIND_SHA256`,
  `KIND_NODE_IMAGE` and their comment, `preprod-kind` in `ci`'s needs, its
  loop entry and the scope mapping, the header comment.
- `scripts/ci/kind-preprod.sh`; the `kind` case of `install-tool.sh` and
  its name in the tool list comment.
- repo-policy `k8s-version-match` checks `K8S_VERSION` alone; its
  `KIND_NODE_IMAGE` cases leave `tests/test_repo_policy.py`.
- `tests/test_ci_workflow.py`: `preprod-kind` out of `CONDITIONAL` and
  the cases.
- `docs/testing.md`: layer 3 names only the Talos stage; the heading
  becomes "3. Pre-production (Talos)", and every link to
  `#3-pre-production-kind` moves to the new anchor.
- Every other mention of `scripts/ci/kind-preprod.sh` in the tree (docs,
  active and living specs) points at `scripts/ci/talos-preprod.sh`. On
  2027-01-02 those are `.kiro/specs/gitops-delivery/requirements.md`
  (Requirement 2, criterion 4, which also says "on a Talos cluster in
  Docker" in place of "on a kind cluster"),
  `.kiro/specs/gitops-delivery/design.md` (the table row, "a real boot on
  Talos in Docker") and `.kiro/specs/observability-stack-choice/tasks.md`
  ("To settle at implementation", the `otel-fanout` item: "the
  pre-production job"); task 6 reruns acceptance 6's grep for any added
  since.
- The tech radar: Talos in Docker to `adopt` (`moved: up`); kind's reason
  says it left CI.
- `.kiro/steering/tech.md`: "3. Pre-production: an ephemeral Talos
  cluster in Docker ...".
- The `kind-crds-`, `kind-images-` and `kind-node-` caches expire unused
  after 7 days; nothing to delete.

## Other users of kind

- **cnpg-drain-on-upgrade** (#741, active). Its design plans a
  `cnpg-maintenance` CI job on a one-node kind cluster
  (`scripts/ci/cnpg-maintenance-kind.sh`); it is not built. Task 1 comments
  on #741 that kind leaves CI and that the Talos cluster in Docker is the
  replacement (a StorageClass for its Cluster would come with that job).
  If a job on `main` installs kind when task 6 starts, task 6 keeps the
  `kind` tool and `KIND_VERSION`/`KIND_SHA256` for it, removes the node
  image and the stage, and opens an issue to move that job.
- **#2196** (research: boot kube-prometheus-stack in the kind preprod).
  Its question holds for the Talos stage; task 3 comments so on it.

## What #2647 still needs

Not part of this spec, listed so that the v1.38 result is read correctly:

1. Talos 1.15 on the nodes (#2858): the `talos` job rejects Kubernetes
   1.38 while `talosVersion` is 1.14.
2. `K8S_VERSION` on 1.38, with kubeconform core schemas for it at
   `KUBE_SCHEMA_SHA` (repo-policy `k8s-version-match`). After task 6 that
   rule no longer checks a kind image.
3. A rebase: its base fails repo-policy `secret-before-consumer` against
   newer Secrets.
4. Then `talos-upgrade` rehearses 1.37.4 to 1.38.0 on #2647 itself, the
   Talos stage runs it at 1.38.0, and the live upgrade is the operator's
   decision.

## Testing

Unit tests, run by the `tests` job, no cluster:

- `tests/bash/test_talos_preprod.sh` (new): `versions` with the input
  set, empty and malformed (`1.38`, `v1.38`, `v1.38.0-rc.1`, `v1.38.0;x`),
  with talconfig's value valid and malformed, with a stubbed `docker`
  whose `manifest inspect` succeeds, fails once then succeeds, and always
  fails; the workload list validation (comments, blank lines, a directory,
  a missing path, a path outside `deploy/`); the version check at the
  end of `create`, with stubbed `kubectl` and `talosctl` that report every
  version right (passes, prints the `versions:` line), one kubelet on
  another patch, the API server on another version, and one node's Talos
  on another tag (each fails with its `::error::` naming seen and
  expected).
- `tests/bash/test_install_tool.sh`: with a stubbed `uname -m`, aarch64
  fetches the arm64 URL of talosctl, kubectl, helm and yq with
  `<TOOL>_ARM64_SHA256`; x86_64 fetches today's URLs with `<TOOL>_SHA256`;
  a tool without an arm64 pin fails on aarch64 and names the variable.
- `tests/test_ci_workflow.py`: the `preprod` job's `if:`, runner,
  `continue-on-error`, permissions and tool cache key; the loop cases of
  [Two jobs, one gate](#two-jobs-one-gate).
- `tests/test_ci_scope.py`: the new rule results and the `READS` guard.
- `tests/test_repo_policy.py`: `PREPROD_TALOS_IMAGE` missing, on another
  repository, on a tag other than `TALOSCTL_VERSION`, without a digest.

Integration, in CI only: task 1's pull request runs the stage (it changes
`scripts/ci/`, a shared input), then every trial run, then the v1.38
dispatch. The script also runs on any Linux host with Docker; the operator's
Mac is not a target.

## Risks and fallbacks

Each is decided now and checked in task 1's pull request unless noted.

1. **Cilium does not become Ready on Talos in Docker.** The stage drops
   Cilium and the `no-flannel.yaml` and `kube-proxy.yaml` patches and runs
   Talos's default Flannel and kube-proxy. The Cilium datapath stays
   covered by `talos-upgrade`'s smoke and Gateway checks, and
   `docs/testing.md` says so. Requirement 1.3 is recorded as dropped.
2. **`ubuntu-26.04-arm` does not exist, or its pool makes `preprod`
   wait.** The trigger: on task 1's pull request, `preprod` has not started
   15 minutes after `preprod-kind` did; or, during the trial, any `preprod`
   job on `main` starts more than 15 minutes after `preprod-kind` in the
   same run. Whoever sees it (a merge that does not complete, the daily
   check) switches the runner right away in its own pull request, not at
   promotion, because the wait holds `ci` and every merge with it. The
   order, each step taken only when the one before it triggers:
   1. `ubuntu-26.04-arm`, the design's label;
   2. `ubuntu-24.04-arm`: the same script, the same arm64 tools and the
      same cache prefix `tools-arm64-preprod-`; `.github/actionlint.yaml`
      gains the label if the pinned actionlint rejects it;
   3. `ubuntu-26.04` (amd64, install-tool's amd64 branch) with the cache
      prefix `tools-amd64-preprod-`; Requirement 1.6 is recorded as
      dropped.

   A switch restarts a running trial's count.
3. **`talosctl cluster create docker` refuses a digest reference in
   `--image`.** `create` pulls `PREPROD_TALOS_IMAGE` by digest, tags it
   `ghcr.io/siderolabs/talos:<TALOSCTL_VERSION>` locally and passes the
   tag; the content is still the pinned digest.
4. **Talos in Docker rejects `SecurityProfileConfig`.** The patch is not
   applied; the design records it.
5. **GitHub reports a `continue-on-error` job as `success` to `needs`.**
   The warning rule never fires, nothing else changes: the verdict reads
   step conclusions, not the job's result.
6. **Registry pulls fail.** A failed pull is a red run and ends the
   streak. Two in the trial add a registry cache to the stage (a new task
   before task 5).
7. **The stage's median duration exceeds 10 minutes.** The trial does
   not pass; the first remedy is caching the Talos image and the Cilium
   images (a new task before task 5).
8. **kubectl falls outside its skew.** The stage uses the renderer's
   `KUBECTL_VERSION` (v1.36.3), and kubectl supports one minor either side
   of the server. Against 1.38 that is already outside, and once the nodes
   reach 1.38 every run is. The decision: an issue for a kubectl pin of
   the stage's own, opened when talconfig's `kubernetesVersion` is two
   minors ahead of `KUBECTL_VERSION` (or earlier, when the v1.38 rehearsal
   shows a skew error). Not this spec.

## To settle at implementation

Each needs a talosctl v1.15.0 binary, a GitHub-hosted arm64 runner or a
real run, which a spec review cannot provide. Task 1's pull request
settles each and records the outcome here.

- Whether `ubuntu-26.04-arm` exists for this repository, and whether the
  pinned actionlint accepts it and `ubuntu-24.04-arm` (risk 2).
- `talosctl` v1.15.0's `cluster create docker` flags against the
  [Cluster shape](#cluster-shape) command, and its default subnet and node
  addresses (`10.5.0.0/24`, `.2` and `.3`): all read from v1.14.8.
- Whether `--image` takes a digest reference (risk 3).
- Whether Cilium with the repository's values (WireGuard, kube-proxy
  replacement) becomes Ready on Talos in Docker on the runner's kernel
  (risk 1), and whether `SecurityProfileConfig` applies there (risk 4).
- The registry mirror's document kind in Talos 1.15
  (`machine.registries.mirrors` or its multi-document successor).
- The output format of `talosctl version` in v1.15.0, which the version
  check parses for each node's server tag; the bash test's stub copies it.
- What `needs.preprod.result` reports for a failed job with job-level
  `continue-on-error: true`, and whether a job that hits `timeout-minutes`
  reports `failure` or `cancelled`. The `ci` rule accepts both, and the
  verdict reads step conclusions (risk 5), so either answer works; task 1
  records it.
- That the Cilium 1.20.6 chart's default images carry digests
  (`useDigest`), checked with `helm template`
  ([Images pulled by tag](#images-pulled-by-tag)).
- The kind stage's duration: `docs/testing.md` says "about two minutes",
  #2196 gives a 3.6-minute median. Task 3 replaces the doc's figure with
  the median measured from the jobs API on the day.

### Settled in task 1

On #3161: runs 53283873656 (2f443a79) and 53285117354 (630e04f1).

- *Runner (risk 2).* `ubuntu-26.04-arm` exists for the repository:
  `preprod` started 2 and 3 seconds after `preprod-kind` (image
  `ubuntu-26.04-arm` 20261213.214.1, kernel 7.0.0-1024-azure). The pinned
  actionlint 1.7.12 knows `ubuntu-24.04-arm` but not `ubuntu-26.04-arm`,
  so `.github/actionlint.yaml` lists the latter. No fallback taken.
- *Flags and addresses.* talosctl v1.15.0 `cluster create docker --help`
  has every flag of [Cluster shape](#cluster-shape) (it has no
  `--controlplanes`: one by default); the default subnet is
  `10.5.0.0/24`, and the nodes came up as `10.5.0.2` (control plane) and
  `10.5.0.3` (worker). The command returns once its checks pass; it skips
  the node Ready, kube-proxy and CoreDNS checks, which `create`'s own
  `kubectl wait` covers.
- *Digest in `--image` (risk 3).* Accepted: the cluster runs
  `PREPROD_TALOS_IMAGE` as written. No local tag.
- *Cilium (risk 1) and `SecurityProfileConfig` (risk 4).* Cilium 1.20.6
  with the repository's values (WireGuard, kube-proxy replacement,
  KubePrism) passed `helm --wait` 27 seconds after install and
  `cilium-dbg status --brief` answered `OK`; the patch applies (talosctl
  v1.15.0 `validate --mode container` accepts all four patches). Neither
  fallback taken; Requirement 1.3 holds.
- *Registry mirror.* Talos 1.15 takes both `machine.registries.mirrors`
  and the multi-document `RegistryMirrorConfig`; the patch uses the
  document (`name: docker.io`, one endpoint, `skipFallback` left off).
- *`talosctl version`.* The server block is `Server:` then tab-indented
  `NODE:`, `Tag:`, `SHA:`, `Built:`, `Go version:`, `OS/Arch:`,
  `Enabled:`; the check reads the first `Tag:` after `Server:` (awk reads
  to the end: an early `exit` closed talosctl's pipe and failed the first
  run with 141 under `pipefail`).
- *Result of a failed trial job (risk 5).* With job-level
  `continue-on-error: true`, a failed `preprod` reaches `needs` as
  `success` (run 53283873656: the jobs API says `failure`, `ci` printed
  `ok preprod`, the run concluded `success`). The warning rule does not
  fire for a failure; the verdict reads step conclusions, as planned. A
  job that hits `timeout-minutes` was not observed.
- *Cilium images.* `helm template` of chart 1.20.6 with the repository's
  values names every image by digest (`cilium`, `operator-generic`,
  `cilium-envoy`, `hubble-relay`, `hubble-ui`, `hubble-ui-backend`,
  `certgen`).
- *Timing.* Run 53285117354: `preprod` took 4 min 46 s (create 1 min 37 s,
  dry run 16 s, boot 2 min 11 s, destroy 34 s), `preprod-kind` 3 min
  40 s. Both stages accepted 888 objects from 888 files and booted 6
  Deployments and 5 Services.

## Review responses

The review of d9b89c04 (0 high, 8 medium, 10 low); each finding by number.

1. Fixed: queue time stated as unbounded, the `ci` rule takes `failure`
   and `cancelled` after the skip rules, the test cases added, risk 2's
   trigger acts during the trial.
2. Fixed: the verdict compares `preprod` with `preprod-kind` in the same
   run (extra wait at most 5 minutes, median duration at most 10); the
   end-to-end median is reported only.
3. Fixed: risk 2 tries `ubuntu-24.04-arm` before amd64.
4. Fixed: Requirement 2 and Decision 1 say "as soon as the stage's Talos
   supports it", with the dates; Requirement 2.4 says what happens after
   promotion.
5. Fixed: Requirement 5.5 and [Images pulled by tag](#images-pulled-by-tag);
   task 3 records it in `docs/testing.md`.
6. Fixed: `create` waits for Ready nodes and checks the kubelet, API server
   and Talos versions, tested with stubs; Requirement 1.2 points at it.
7. Fixed: exclusion needs a failing re-run at the same check and a listed
   issue.
8. Fixed: acceptance 6 excludes this spec, names the living specs, and
   task 6 lists the three files.
9. Fixed: the kubeconfig steps of the rehearsal, in `create`.
10. Fixed: `CACHE_DIR`.
11. Fixed: no `# renovate:` comment, moved by hand.
12. Fixed: risk 8.
13. Fixed: task 4 on claude-opus-5.5 high throughout.
14. Fixed: acceptance 1 reads talconfig's version at the pull request head.
15. Fixed: task 1 updates the gitops-delivery list; tasks 5 and 6 keep it
    current.
16. Fixed: rehearsals only on scratch branches.
17. Fixed: [Today](#today) names the `tests` failure.
18. Fixed: `ROLLOUT_TIMEOUT=300s`.

The review's conflicting timing (3.6 minutes against "about two") is in
the list above, for task 3.
