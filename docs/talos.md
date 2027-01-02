# Talos

The cluster runs Talos Linux and Kubernetes at the versions pinned in
[`talos/talconfig.yaml`](../talos/talconfig.yaml), on four Turing RK1 nodes:
three control planes with etcd, one worker. The machine configs are generated
from [`talos/`](../talos) with talosctl alone: a fixed base, patched per node
with `talosctl machineconfig patch`. A merged config change reaches a node only through the `task talos:*` commands below. A merged
version change is rolled out by tuppr ([Upgrades](#upgrades)).

## Layout

| Path | Contents |
| --- | --- |
| [`talos/talconfig.yaml`](../talos/talconfig.yaml) | Versions, Image Factory schematic and its ID, patch order, the four nodes (hostname, address, role) |
| [`talos/base/`](../talos/base) | The base: the machine config this cluster was built with, without secrets, versions or node values. Never edited by hand: change it with a patch |
| [`talos/nodes/`](../talos/nodes) | One patch per node: certSANs, hostname, Tailscale extension service, link, VIP (control planes), static address |
| [`talos/patches/`](../talos/patches) | Patches listed in `talconfig.yaml`: `patches` for every node, `controlPlane.patches` for the control planes |
| `talos/talsecret.sops.yaml` | Cluster CAs, keys and tokens, SOPS-encrypted (created once, [below](#cluster-secrets-once)) |
| `talos/talenv.sops.yaml` | `TS_OAUTH_SECRET`, the Tailscale key of the nodes, SOPS-encrypted |
| `talos/clusterconfig/` | Generated machine configs and `talosconfig`. Git-ignored: they hold the keys in plaintext |
| [`scripts/talos-genconfig.sh`](../scripts/talos-genconfig.sh) | `task talos:genconfig`: per node, the base patched with the secrets, the versions, the node patch and the patch lists |
| [`scripts/talos-run.sh`](../scripts/talos-run.sh) | `task talos:apply`, `upgrade`, `upgrade-k8s` and `image-url` |
| [`scripts/lib/talos.sh`](../scripts/lib/talos.sh) | Shared functions and `TALOS_K8S_RANGES`, the Kubernetes minors each Talos minor supports. A new Talos minor's entry lands in the PR that bumps `talosVersion`; CI refuses an entry above `talosVersion`'s minor |
| [`scripts/ci/talos-validate.sh`](../scripts/ci/talos-validate.sh) | The `talos` CI job |
| [`scripts/ci/talos-upgrade-rehearsal.sh`](../scripts/ci/talos-upgrade-rehearsal.sh) | The `talos-upgrade` CI job: a version change rehearsed on a throwaway cluster |
| [`platform/tuppr/`](../platform/tuppr) | tuppr values and the `TalosUpgrade` / `KubernetesUpgrade` resources with the target versions |
| [`platform/talos-drift/`](../platform/talos-drift) | The daily [drift check](#drift-check) and its alerts |

## Nodes

| Hostname | IP | Role |
| --- | --- | --- |
| `homelab-cp-1` | `192.168.1.247` | control plane |
| `homelab-cp-2` | `192.168.1.238` | control plane |
| `homelab-cp-3` | `192.168.1.239` | control plane |
| `homelab-w-1` | `192.168.1.240` | worker |

- API endpoint `https://192.168.1.11:6443`. Talos holds the VIP itself
  (`Layer2VIPConfig` on the control planes); there is no kube-vip. When the
  holder goes down, another control plane takes the VIP within seconds.
- Static addresses on the one physical NIC (`LinkAliasConfig` `ethSel0` in
  `talos/nodes/`), gateway and DNS `192.168.1.1`.
- Install disk `/dev/mmcblk0`, the eMMC.
- `talosctl` talks to the node IPs, not the VIP.

## Image

The Image Factory schematic is `schematic` in `talconfig.yaml`: the
`sbc-rockchip` overlay `turingrk1` plus the `siderolabs/iscsi-tools` extension
for democratic-csi and `siderolabs/tailscale` for the Talos API on the tailnet
([remote-access.md](remote-access.md#talos-api)). Its ID is recorded next to
it as `schematicID`
(`21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646`), the
sha256 of the schematic in the Factory's canonical form. The generator uses
the recorded ID; CI fails if it is not the hash of `schematic` or if an
installer image carries another one. tuppr keeps each node's running
schematic, so a new one reaches the nodes with `task talos:upgrade -- <node>`,
one node at a time.

Register a changed schematic with the Factory before the upgrade:

```sh
yq -I4 '.schematic | ... comments="" | ... anchor=""' talos/talconfig.yaml |
  curl -fsS -m 30 -X POST --data-binary @- https://factory.talos.dev/schematics
```

Expected: `{"id":"<id>"}`. Set `schematicID` to `<id>`; CI checks that it is
the hash.

Print the disk image URL (no node, no secrets):

```sh
task talos:image-url
```

Expected:
`https://factory.talos.dev/image/21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646/v1.14.9/metal-arm64.raw.xz`.

Flash a slot from the BMC (slot 4 is `homelab-w-1`), after `xz -d`:

```sh
tpi --host turingpi.local flash -n 4 -i metal-arm64.raw
tpi --host turingpi.local power on -n 4
tpi --host turingpi.local uart -n 4 get
```

A fresh node boots into maintenance mode on a DHCP address, printed on the UART.

## Machine config

- Kubernetes: no kube-proxy (Cilium replaces it and reaches the API through
  KubePrism on `localhost:7445`), no CNI (Cilium is installed separately and
  then adopted by Argo CD), pod CIDR `10.244.0.0/16`, service CIDR
  `10.96.0.0/12`, workloads scheduled on the control planes.
- Metrics: controller-manager and scheduler bind `0.0.0.0`, etcd serves metrics
  on `http://0.0.0.0:2381`, so kube-prometheus-stack can scrape them.
- Ingress firewall (`patches/firewall-metrics.yaml`): default accept; the
  plain-HTTP metrics ports (etcd 2381, node-exporter 9100, Cilium 9962 to
  9965) answer only the pod CIDR, the four node addresses and the VIP. Any
  other LAN device gets no answer. Inspect a node's rules with
  `talosctl -n <ip> get nftableschain -o yaml`.
- Sysctls: `kernel.panic=10`, `kernel.panic_on_oops=1`. A kernel oops reboots
  the node instead of hanging it.
- Memory sysctls: `vm.lowmem_reserve_ratio="32 32 32 0 0"`,
  `vm.min_free_kbytes=262144`, `vm.watermark_scale_factor=100`. The NIC
  can reach only the first 4 GB and refills its RX ring with atomic DMA32
  allocations; a failed refill stops receive until a power cycle (#2560).
  Check a node with `talosctl -n <ip> read /proc/zoneinfo | grep protection`.
- Node label `homelab.lilalala.com/nic-flow-control=disabled`
  (`patches/nic-flow-control-label.yaml`): the `nic-flow-control` DaemonSet
  turns Ethernet flow control off where it is set, because Talos has no
  setting for it ([networking.md](networking.md#flow-control)). Talos applies
  node labels without a reboot.
- Workload isolation: `SecurityProfileConfig workloadIsolation: false`. Talos
  1.14 turns it on for new clusters. It runs the kubelet and every pod in a
  separate PID and mount namespace, where democratic-csi cannot find the host
  `iscsid` it `nsenter`s into: with `true`, every iSCSI mount fails with
  `failed to find iscsid pid for nsenter` (measured on Talos v1.14.2,
  democratic-csi chart 0.15.1). Generate with
  `WORKLOAD_ISOLATION=true task talos:genconfig` to test the other value, and
  reboot the node after applying a change.

## Cluster secrets (once)

Generate the secrets and seal them before the first `genconfig`:

```sh
talosctl gen secrets -o talos/talsecret.sops.yaml
task secrets:seal -- talos/talsecret.sops.yaml
```

Expected: `sealed: talos/talsecret.sops.yaml`. The `.sops.yaml` rule for this
path encrypts every value. Commit the file. Regenerating it later creates a new
cluster identity, which running nodes reject.

## Commands

Install talosctl and yq with `task tools`; `talosctl version --client`
must match `talosVersion`. `apply`, `upgrade` and `upgrade-k8s` regenerate the
configs first. `<node>` is a
hostname or IP from the table; without it a task runs on every node in file
order, one at a time, and stops at the first failure.

| Task | Does |
| --- | --- |
| `task talos:genconfig` | Writes `talos/clusterconfig/` (needs no node) |
| `task talos:apply [-- <node>]` | `talosctl apply-config` to running nodes |
| `task talos:upgrade [-- <node>]` | `talosctl upgrade --drain=false` to the installer image at `talosVersion` (no drain, as tuppr) |
| `task talos:upgrade-k8s [-- <node>]` | `talosctl upgrade-k8s --to <kubernetesVersion>` through one control plane (default cp-1) |
| `task talos:image-url` | Prints the disk image URL for `talosVersion` and the schematic, and nothing else (no node, no secrets) |
| `task talos:etcd-snapshot [-- <ip>]` | Saves `~/homelab-backups/etcd/talos-<utc>.db` (default node cp-3) |

Cordon a node before `task talos:apply` or `task talos:upgrade` on it, and
uncordon it once it is Ready: neither task cordons, and node-autorecover
power-cycles a node NotReady and unreachable for 10 minutes
([node-autorecover.md](runbooks/node-autorecover.md#switch-it-off)).
`task talos:genconfig` prints one line,
`talos-genconfig: 4 machine config(s) in <repo>/talos/clusterconfig`. It
refuses a `kubernetesVersion` outside the range of `talosVersion`'s minor in
`TALOS_K8S_RANGES`, and a Talos minor without an entry.

The other tasks print the `talosctl` commands they run, then talosctl's own
output.

A node in maintenance mode has no certificates yet, so the first apply is
`--insecure` to its DHCP address:

```sh
talosctl apply-config --insecure -n <dhcp-ip> -f talos/clusterconfig/homelab-homelab-w-1.yaml
```

The client config is `talos/clusterconfig/talosconfig`. Its endpoints are the
three control planes and it has no default node, so every command passes
`-n <ip>`. Keep a copy in the password manager; `genconfig` recreates the same
file from the sealed secrets.

## Upgrades

Automated end to end; operating it is in
[talos-cheatsheet.md](talos-cheatsheet.md#talos-and-kubernetes-upgrades).

1. Renovate tracks `talosVersion` (`ghcr.io/siderolabs/talos`; Talos 1.14
   publishes no `installer` image) and `kubernetesVersion`
   (`ghcr.io/siderolabs/kubelet`). The same depNames annotate the versions in
   [`platform/tuppr/upgrades/`](../platform/tuppr/upgrades), so one pull
   request bumps both places; `talos-validate.sh` fails if they differ. Each
   Talos or Kubernetes minor is its own pull request.
2. The `talos-upgrade` CI job rehearses the change: a QEMU cluster (one
   control plane, one worker) at main's versions, with the patches from
   `talos/patches/`, no kube-proxy and Cilium from
   [`ci/helm-releases.yaml`](../ci/helm-releases.yaml); a smoke workload;
   `talosctl upgrade` node by node and `talosctl upgrade-k8s` to the new
   versions; then nodes Ready on them, Cilium OK, the workload answering.
   It is part of `ci`, so a failure blocks the automerge.
3. After the merge, Argo CD syncs the new version into the `TalosUpgrade` or
   `KubernetesUpgrade`, and tuppr rolls it out one node at a time, health
   checks before each node.

`task talos:upgrade` and `task talos:upgrade-k8s` remain for a manual
upgrade with tuppr suspended.

`TALOSCTL_VERSION` in `.github/workflows/ci.yaml` moves by hand, with its
sha256 from the release's `sha256sum.txt` (Renovate cannot update the
checksum). A new Talos minor needs the new client first: the rehearsal's
`talosctl upgrade-k8s` refuses nodes on a minor the client does not know
("compatibility with version 1.15.0 is not supported"). Bump it in its own
pull request before Renovate's pull request for that minor merges; that pull
request rehearses at the current versions with the new client. repo-policy
`talosctl-version-match` keeps it on `talosVersion`'s minor or the next one.
The same edit moves `TALOSCTL_ARM64_SHA256` (the `talosctl-linux-arm64` line
of the same file) and `PREPROD_TALOS_IMAGE`, the node image of the Talos
preprod stage: `ghcr.io/siderolabs/talos:<TALOSCTL_VERSION>@sha256:<index
digest>` (`docker buildx imagetools inspect` prints the digest). It has no
`# renovate:` comment, because Renovate's generic regex manager would read
the image as the version; `talosctl-version-match` fails when its tag is not
`TALOSCTL_VERSION` or it has no digest.

## Drift check

The CronJob `talos-drift` (namespace `system-upgrade`, daily 05:40 UTC,
[`platform/talos-drift/`](../platform/talos-drift)) compares each node's
running machine config with the one `main` renders:

1. It downloads `main` at one commit from GitHub (public, no credentials).
2. It reads every node's config over the Talos API, rebuilds the cluster
   secrets from a control plane's config (`talosctl gen secrets
   --from-controlplane-config`) and runs `scripts/talos-genconfig.sh` with
   them. The age key never enters the cluster.
3. It asks Talos per node with `talosctl apply-config --dry-run` (applies
   nothing; `No changes.` means the configs match) and pushes
   `talos_config_drift{node}` (1 = differs) to the backup-verify Pushgateway.

`TalosConfigDrift` (warning) fires for a node that differs: a merged change
not yet applied with `task talos:apply`, or an apply that did not come from
`main`. `TalosDriftCheckStale` (warning) fires after 2 days without a result.
The configs and the rebuilt secrets stay in a memory-backed volume; the log
shows node names, `matches main` or `DRIFT` and the number of diff lines,
never the diff itself.

Run it now and read the result:

```sh
kubectl -n system-upgrade create job --from=cronjob/talos-drift talos-drift-manual
kubectl -n system-upgrade logs -f job/talos-drift-manual
kubectl -n system-upgrade delete job talos-drift-manual
```

Expected: one `talos-drift: homelab-<node> (<ip>) matches main` line per
node, then `talos-drift: 0 node(s) differ from main`. A node that differs
logs `talos-drift: homelab-<node> (<ip>) DRIFT: <n> line(s) of diff from
main`.

## Validation

The `talos` CI job runs [`scripts/ci/talos-validate.sh`](../scripts/ci/talos-validate.sh)
offline, with throwaway secrets from `talosctl gen secrets`:

- `scripts/talos-genconfig.sh` twice (workload isolation off and on), then
  `talosctl validate --mode metal` on every generated file.
- `schematicID` is the hash of `schematic`; a copy with one character changed
  must fail that check.
- Invariants: 3 control planes and 1 worker, the installer image with
  `schematicID`, the kubelet and control plane images at `kubernetesVersion`,
  the one secretbox key `key1` on the control planes and none on the worker,
  each node's hostname and address, the VIP only on control planes,
  kube-proxy disabled, no Flannel, the sysctls, the metrics addresses, none of
  the documents of `talosctl gen config`'s own layout, a `talosconfig` with
  the control planes as endpoints and no default node, one node patch per
  node, no key, token or image line in `talos/base/` or `talos/nodes/`, and
  that `talos/clusterconfig/` and `talosconfig` are git-ignored.
- Versions, derived from `talconfig.yaml`: `TALOS_K8S_RANGES` ends at
  `talosVersion`'s minor and an extra entry fails; a Kubernetes minor above the
  range and the next Talos minor are refused; a patch bump of Talos changes
  only the installer image line, one of Kubernetes only the kubelet and
  control plane image lines.

Locally, with talosctl and yq on `PATH`:

```sh
scripts/ci/talos-validate.sh
```

Expected: `ok` lines only, the last one `ok  git-ignore rules`, exit 0.

## Why it is like this

- talosctl, not the OpenTofu Talos provider. The provider would keep machine
  secrets in remote state behind an AWS login and still needs talosctl for OS
  upgrades.
- A fixed base patched by talosctl, not a fresh render. It is talhelper
  3.1.17's last render without secrets, versions or node values. A fresh
  render (talosctl, topf, talstomize, a talhelper fork) changes the layout
  and the defaults of every node, renames the secretbox key that encrypts
  the Secrets in etcd, and changes again with each Talos minor. Upgraded
  nodes keep their config, so the render should not change at an upgrade
  either.
- talosctl, not a third-party generator. It ships with every Talos release
  and is already pinned wherever configs render. talhelper was archived on
  2026-08-26 and refused Talos 1.15. topf was rejected for the layout
  change and for its own upgrade logic beside tuppr.
- The Kubernetes range per Talos minor is in the generator. talosctl does
  not check it, and an incompatible pair must fail before it reaches a
  node. A new Talos minor's entry lands only in the PR that bumps
  `talosVersion`, and CI refuses an early one, so an auto-merged Renovate
  Talos minor stays red until a person adds it.
- The schematic ID is recorded and checked in CI, not hashed at render
  time. The nodes run that ID, so a tool's formatting must not change it.
- Kubernetes 1.37, the version Talos 1.14.2 ships. Cilium 1.20, Argo CD 3.5
  and cert-manager 1.21 are tested up to 1.36 only, so the CI test cluster
  runs 1.37 before the nodes do.
- eMMC only, no NVMe. EPHEMERAL stays on the eMMC; revisit once the eMMC
  `life_time` trend gives a reason (Homelab / Nodes dashboard, alerts
  `NodeEmmcWearHigh` and `NodeEmmcEndOfLife`).
- Kubelet image GC from 75% used down to 70%, never on an image the kubelet
  first saw less than 15 min ago, and one image pull at a time per node
  (`patches/kubelet-image-gc.yaml`). Images share EPHEMERAL with etcd's WAL,
  logs and emptyDirs, so the default GC start at 85% coincides with the
  imagefs eviction threshold: GC only ran once the node was already under
  DiskPressure. The first fix, 70% down to 60%, sat below the control planes'
  in-use floor (61-70%): GC ran every 5 minutes and deleted every unused image,
  so CronJob images (500 MB-1 GB) were pulled again on every run. Each such
  pull saturated the eMMC and stalled etcd's fsync for seconds, and the
  apiservers failed their probes (2026-12-24). Serial pulls cap that write
  burst; a large pull can delay a small one on the same node. The minimum
  age counts from the kubelet's first sighting, which it keeps in memory
  only: after every kubelet restart (a config apply, a reboot, an upgrade),
  neither GC nor the eviction manager can remove any image on the node for
  that long. With 6 h, the eviction manager evicted pods instead
  ([postmortem](postmortems/2026-12-24-node-disk-pressure.md)). 15 min rather
  than the 2 min default: one 678 MB pull took almost 6 min on a busy eMMC,
  and a pod with two large images must not lose the first before it starts.
  The 75/70 thresholds, not the age, bound the churn.
- Kubelet graceful node shutdown 240 s, the last 30 s for critical pods
  (`patches/kubelet-graceful-shutdown.yaml`). The Talos default leaves regular
  pods 20 s; the single-instance CloudNativePG clusters need up to 180 s for
  their smart shutdown, then a fast one, to stop Postgres cleanly on a reboot.
- Kubelet serving certificates from the cluster CA
  (`patches/kubelet-serving-certs.yaml`, `serverTLSBootstrap`), approved by
  `kubelet-serving-cert-approver`, the way the Talos docs describe for
  metrics-server. The alternative, `--kubelet-insecure-tls`, would let
  metrics-server talk to anything that answers on a node's port 10250. The
  approver must be running before the patch reaches a node: without an
  approved certificate the kubelet serves nothing, and `kubectl logs` and
  `exec` fail on that node.
- Service logs (`patches/logging.yaml`, `machine.logging`) and kernel logs
  (`patches/kmsg-log.yaml`, `KmsgLogConfig`) go as JSON lines over
  TCP to `127.0.0.1:6050` and `:6051`, where the Vector pod of the same node
  listens on the host network ([observability.md](observability.md#logs)).
  Loopback, not a LoadBalancer IP: Talos sends from boot, before Cilium, and
  the logs never cross the LAN. TCP, not UDP: a missing listener is visible,
  not silent loss. Lines sent while Vector is down are dropped; the node's
  ring buffer (`talosctl logs`) still has them.
- The drift check holds an `os:admin` Talos certificate, like tuppr. Machine
  configs are a sensitive resource that `os:reader` and `os:operator` cannot
  read, and a check that compares anything less (derived resources, redacted
  fields) misses changes. It runs in the cluster because GitHub holds no
  cluster credentials ([decisions.md](decisions.md#drift-detection-without-cluster-credentials-in-github)).
- iscsi-autorecover holds an `os:reader` Talos certificate: listing a pod's
  mount directory is how it tells a dead iSCSI mount, and `os:reader` may
  list but not read files or change anything
  ([decisions.md](decisions.md#a-nas-reboot-is-ridden-out)).
- Workload isolation off. iSCSI volumes, including the photo library, must
  mount, and with isolation on they do not. Revisit when democratic-csi can
  reach `iscsid` from inside the sandbox.
