# Design: talos-generator-replacement

## Overview

The machine configs the nodes run become a fixed base plus patches applied
by talosctl. The base is talhelper 3.1.17's own render for v1.14.9 with the
secrets, the versions and the per-node values taken out, committed once as
`talos/base/controlplane.yaml` and `talos/base/worker.yaml`. On every run,
`scripts/talos-genconfig.sh` applies these patches to the base with
`talosctl machineconfig patch`:

1. a secrets patch built from the bundle,
2. a versions patch built from `talosVersion` and `kubernetesVersion`,
3. the node patch `talos/nodes/<hostname>.yaml`,
4. the existing `talos/patches/` files, in today's order.

A prototype on 2026-12-23 rendered all four nodes byte-identical to the
talhelper pipeline. It used throwaway secrets, with talosctl v1.14.8 on both
sides and again with v1.15.0 on both sides. talhelper leaves CI, the drift
CronJob and the Mac. talosctl, already pinned in all three places, does the
config work. yq reads the bundle.

The work ships as five PRs:

1. The new generator beside talhelper, with the proof.
2. The node commands without `talhelper gencommand`.
3. The switch: generator, CI job and CronJob in one PR.
4. One `patches/` directory.
5. Docs, radar and the close.

Tasks 1 to 3 merge before the Talos 1.15 rollout. Tasks 4 and
5 follow. The generator on main accepts Talos 1.15 only after phase (b)
adds its Kubernetes range on #2858, so that auto-merged Renovate PR stays
red until the orchestrator's go ([Versions](#versions)).

Technology, locked by this design:

- The generator and the node commands are bash. They run on bash 3.2 (the
  operator's Mac) and on bash 5 (CI and the `bash` image of the CronJob).
- The tools are talosctl (`machineconfig patch`, `gen config --output-types
  talosconfig`, `config endpoint`, `gen secrets`, `validate`), mikefarah yq
  v4, and sops (only to decrypt the sealed files on the Mac). The rest is
  POSIX `awk`, `sed`, `mktemp`, `cmp` and `sort`.
- Tests are bash under `tests/bash/`, on the existing `lib.sh` harness, plus
  `scripts/ci/talos-validate.sh` in the CI job `talos`.

There is no Go, no Python and no new binary in the generator.

## What the nodes run

Read-only checks on 2026-12-23 counted the document kinds in the running
configs of `homelab-cp-3` and `homelab-w-1`; no value was printed. The nodes
run the talhelper pipeline's layout. That layout comes from the Talos
1.14.0-alpha.2 config library talhelper vendors: kubelet, install and
cluster identity in the `v1alpha1` document, the Kubernetes components and
networking as separate documents, then the `talos/patches/talosctl/`
documents. The control plane's `KubeEtcdEncryptionConfig` has one secretbox
key, named `key1`.

`talosctl gen config --talos-version v1.14.9` (talosctl v1.14.8, same
bundle) renders the final 1.14 layout instead:

| Setting | Talhelper pipeline (the nodes) | `talosctl gen config` |
| --- | --- | --- |
| Kubelet | `v1alpha1` `machine.kubelet` | `KubeletConfig`, `KubeNodeConfig` |
| Install | `machine.install` (`disk: /dev/mmcblk0`, `grubUseUKICmdline`) | `UnattendedInstallConfig` (disk selector) |
| Cluster identity, CAs, service account | `v1alpha1` `cluster.*` | `DiscoveryIdentityConfig`, `KubeAPIServerCAConfig`, `KubeAggregatorCAConfig`, `KubeServiceAccountConfig`, `KubeClusterConfig` |
| EPHEMERAL volume | no `VolumeConfig` | `VolumeConfig` with `mount.secure: true` |
| Workload isolation | `false` (repo patch) | `true` |
| Control plane taint | none (`allowSchedulingOnControlPlanes`) | `NoSchedule` |
| Hostname | `auto: off` and the hostname | `auto: stable` |
| Secretbox key name | `key1` | `key2` |

With the Talos 1.15 contract, Talos also generates `EtcdCAConfig` and
`EtcdMemberConfig`. It then rejects a config that sets `cluster.etcd`,
which `patches/etcd-subnet.yaml` and `patches/controlplane-metrics.yaml`
do. This comes from topf's "Upgrade Talos" guide, read on 2026-12-23.

Any generator built on a current Talos library therefore renders different
configs. Applying them would rewrite every node. The key rename alone would
stop the API server from decrypting every Secret already in etcd: their
stored prefix names `key1`.

Other measurements:

- `talosctl validate --mode metal` with talosctl v1.15.0 accepts today's
  renders.
- `talosctl gen secrets --from-controlplane-config` (v1.14.8 and v1.15.0)
  rebuilds the 14 bundle fields of a talhelper-layout config with equal
  values. The sealed bundle has the same 14 field names.
- `talosctl gen config` (v1.14.8 and v1.15.0) accepts any Talos and
  Kubernetes pair, even Talos 1.14 with Kubernetes 1.38 and Talos 1.15 with
  1.39. It has no compatibility check.
- The Image Factory schematic ID is the sha256 of the schematic encoded
  with 4-space indentation, no comments and no anchors:
  `yq -I4 '.controlPlane.schematic | ... comments="" | ... anchor=""'
  talos/talconfig.yaml | sha256sum` (`shasum -a 256` on macOS) prints
  `21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646`.
- talhelper 3.1.17 ignores an extra top-level key in `talconfig.yaml`. Its
  render does not change.
- The bytes depend on the talosctl version. In a rendered `HostnameConfig`,
  talosctl v1.14.8 writes `auto: 'off'` and v1.15.0 writes `auto: "off"`.
  For its dry-run diff, the node re-encodes both configs with its own
  library, so this should not show as drift. Task 1's live step confirms it
  on the nodes.

## Options

| Option | Renders what the nodes run | Talos 1.15 | Upkeep | Supply chain | Ready for 2026-12-24 |
| --- | --- | --- | --- | --- | --- |
| A maintained talhelper fork | Only on the old library; a fork on a current one renders the new layout | Needs a library bump, which changes the layout | We would own a Go tool that tracks the Talos library | A new, unreviewed binary and image | No: none exists |
| `talosctl gen config` + patches, rendered fresh | No: the layout and defaults in the table above | Layout changes again (etcd documents); patches would depend on each node's version during the upgrade | Patches that undo each new default; no Kubernetes check | talosctl only (already pinned) | No: needs a rewrite of every node and a proof that every difference is harmless |
| topf 0.7.0 (`postfinance/topf`) | No: renders with library 1.15.0 for each node's running version | Yes | Own apply and upgrade logic overlapping tuppr; 0.x config format; secrets re-sealed in its format | A new binary in CI, the CronJob and the Mac; checksums without signatures | No |
| talstomize 1.0.6 | No: library 1.14.8 | No release for 1.15 | One maintainer | A new binary | No |
| talhelper kept at a frozen version | Yes | Images by patch; its check refuses Kubernetes 1.38 on a 1.14 contract | An archived binary whose dependencies get no fixes | Keeps talhelper | Partly |
| **talhelper's render frozen as a base, patched by talosctl** | **Yes, byte for byte** | **Yes: a version bump changes only image lines** | **The generator script, the bundle mapping and a Kubernetes range per Talos minor** | **talosctl (pinned) and yq (pinned); talhelper removed** | **Yes** |

Chosen: the frozen base, patched by talosctl. It is the only option that
renders what the nodes run, so the switch is a no-op for the cluster. That
matters the night before a Talos minor. It also matches how Talos treats
an upgrade: `talosctl upgrade` and tuppr never regenerate a node's config,
so new-cluster defaults never reach an upgraded node. A generator that renders
fresh would bring them in at every minor. talosctl is Sidero Labs' own
tool, released with each Talos version and already pinned by version and
sha256 in CI and by digest in the CronJob. The script that replaces
talhelper is small, and every part of it is checked in CI.

The move to the native layout is a separate, deliberate migration. It is
issue `deferred`, opened in task 5 with this section's evidence. It is due
when Talos deprecates a field the base uses, which `talosctl validate`
reports.

## Files

After task 3:

| Path | Holds |
| --- | --- |
| `talos/talconfig.yaml` | Versions, Image Factory schematic and its ID, patch order, nodes (hostname, address, role). Read by the generator, the node commands, the drift check, the CI rehearsal plan and repo-policy |
| `talos/base/controlplane.yaml`, `talos/base/worker.yaml` | The base: talhelper 3.1.17's v1.14.9 render without patches, secrets, versions or node values. Never edited by hand |
| `talos/nodes/<hostname>.yaml` | The node patch: certSANs, hostname, Tailscale extension service, link alias, VIP (control planes), static address |
| `talos/patches/*.yaml`, `talos/patches/talosctl/**` | Same content. Task 3 rewrites the `talosctl/` comments that name talhelper; task 4 moves `talosctl/` into `patches/` |
| `talos/talsecret.sops.yaml`, `talos/talenv.sops.yaml` | Unchanged |
| `scripts/lib/talos.sh` | Shared functions: config reads, node list, the range table and the version checks, decrypt, bundle to secrets patch, installer and image URL |
| `scripts/talos-genconfig.sh` | The generator (`task talos:genconfig`) |
| `scripts/talos-run.sh` | The node commands (`task talos:apply`, `upgrade`, `upgrade-k8s`, `image-url`) |
| `scripts/ci/talos-validate.sh` | The CI job `talos` |
| `platform/talos-drift/cronjob.yaml` | yq image volume instead of talhelper's |

`talos/talconfig.yaml` keeps its name. The CI rehearsal plan reads it at the
PR's base commit (`git show FETCH_HEAD:talos/talconfig.yaml`). Repo-policy
`k8s-version-match`, Renovate, the drift check's node list and the
2026-12-24 runbook read it at that path too. A rename would change all of
them on the eve of the window.

### talconfig.yaml after the switch

```yaml
# The versions, the Image Factory schematic, the patch order and the nodes
# that scripts/talos-genconfig.sh renders (docs/talos.md). The machine config
# itself is talos/base/ plus the patches; the values that differ per node
# are in talos/nodes/<hostname>.yaml.
---
# ... today's comment above talosVersion
# renovate: datasource=docker depName=ghcr.io/siderolabs/talos
talosVersion: v1.14.9
# ... today's comment above kubernetesVersion
# renovate: datasource=docker depName=ghcr.io/siderolabs/kubelet
kubernetesVersion: v1.37.4

# Image Factory schematic for the Turing RK1; schematicID is its sha256 in
# the Factory's canonical form (CI checks it).
schematic:
  overlay:
    image: siderolabs/sbc-rockchip
    name: turingrk1
  customization:
    systemExtensions:
      officialExtensions:
        # iscsiadm and iscsid for democratic-csi (ISCSIADM_HOST_STRATEGY=nsenter).
        - siderolabs/iscsi-tools
        # The Talos API on the tailnet (docs/remote-access.md, "Talos API").
        - siderolabs/tailscale
schematicID: 21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646

# Applied in this order, after the base, the secrets, the versions and the
# node patch.
patches:
  - "@./patches/sysctls.yaml"
  # ... the eight files of today, same order, same comments
controlPlane:
  patches:
    - "@./patches/kube-proxy.yaml"
    - "@./patches/controlplane-metrics.yaml"
    - "@./patches/etcd-subnet.yaml"

nodes:
  - hostname: homelab-cp-1
    ipAddress: 192.168.1.247
    controlPlane: true
  # ... cp-2, cp-3, w-1
```

The keys only talhelper read go away. Their values already live elsewhere:

| Removed key | Now in |
| --- | --- |
| `clusterName`, `endpoint` | base `cluster.clusterName`, `cluster.controlPlane.endpoint`; the generator reads them from the base |
| `additionalMachineCertSans` | base `machine.certSANs` |
| `additionalApiServerCertSans` | nowhere: the talhelper render has no API server certSAN. Its only entry is the endpoint's own address |
| `allowSchedulingOnControlPlanes`, `clusterPodNets`, `clusterSvcNets`, `cniConfig` | base |
| `controlPlane.schematic`, `worker` | top-level `schematic` |
| `machineSpec` | `metal-installer` and `metal-arm64.raw.xz`, constants in `scripts/lib/talos.sh` for this hardware |
| `nodes[].installDisk`, `nameservers` | base |
| `nodes[].certSANs`, `extensionServices`, `networkInterfaces` | node patches |

The explanatory comments travel with their values: the Tailscale and
`TS_USERSPACE` comment goes into the node patches, the VIP and Cilium
comments into the base header. The two extension comments stay under
`officialExtensions`: the hash drops comments (`... comments=""`), so they
do not change the schematic ID, and CI's hash check proves it. The comments
above `talosVersion` and `kubernetesVersion` stay as they are.

Until the switch, talhelper still reads the file. Task 1 adds only
`schematicID` as a new top-level key, which talhelper ignores. The generator
never reads the schematic itself, only `schematicID`. In task 1, the
equivalence step proves that the ID equals the one talhelper computes. Task
3 moves the schematic to `.schematic` and adds the CI hash check.

### The base

Task 1 derives the base once, on a copy of `talos/` outside the repo:

1. `yq 'del(.patches) | del(.controlPlane.patches)' talos/talconfig.yaml >
   <copy>/talconfig-nopatch.yaml`
2. `talhelper gensecret > <tmp>/secret.yaml`, then `talhelper genconfig
   --offline-mode -c talconfig-nopatch.yaml -s <tmp>/secret.yaml -e
   <tmp>/env.yaml -o <tmp>/raw`, with the env file
   `TS_OAUTH_SECRET: placeholder`.
3. From `homelab-homelab-cp-1.yaml` (control plane) and
   `homelab-homelab-w-1.yaml` (worker), delete these fields:
   - in `v1alpha1`: `machine.token`, `machine.ca.crt`, `cluster.id`,
     `cluster.secret`, `cluster.token`, `cluster.ca.crt`,
     `cluster.aggregatorCA`, `cluster.serviceAccount`, `cluster.etcd.ca`,
     `machine.kubelet.image` and `machine.install.image`;
   - on control planes also `machine.ca.key` and `cluster.ca.key`;
   - `HostnameConfig.hostname`;
   - the `image` of `KubeAPIServerConfig`, `KubeControllerManagerConfig`,
     `KubeSchedulerConfig` and `KubeProxyConfig`;
   - `KubeEtcdEncryptionConfig.config`.

   Set `machine.certSANs` to `[192.168.1.11]`. Drop the documents
   `ExtensionServiceConfig`, `LinkAliasConfig`, `Layer2VIPConfig` and
   `LinkConfig`.

   Workers keep `machine.ca.key: ""` and `cluster.ca.key: ""`. They are
   empty strings, not secrets.
4. Add a header comment and check it with yamllint. Formatting does not
   matter, because talosctl re-encodes everything. Keep `auto: 'off'`
   quoted: unquoted, yamllint reads it as a truthy value.

The `yq` expressions of step 3 are in the PR. They match the prototype.
Field order inside a document does not matter: talosctl encodes in the
order of its Go types. Document order does matter, and the base keeps
talhelper's.

The base header names no tool:

> The Talos 1.14.9 machine config this cluster was built with, frozen on
> <the day task 1 derives it>, without secrets, versions or node values. Do
> not edit; patch it under `talos/patches/`. Where it came from and why:
> `docs/talos.md#why-it-is-like-this`.

### Node patches

Each `talos/nodes/<hostname>.yaml` holds these documents in this order.
New documents are appended in patch order, and this order reproduces
talhelper's.

1. `v1alpha1`: `machine.certSANs: [talos-<short>, talos-<short>.tail32a1fc.ts.net]`.
   The list is appended to the base's `192.168.1.11`.
2. `HostnameConfig`: `hostname: <hostname>`, merged into the base document.
3. `ExtensionServiceConfig` `tailscale`, with the five environment lines of
   today. The first is
   `TS_AUTHKEY=${TS_OAUTH_SECRET}?ephemeral=false&preauthorized=true`.
4. `LinkAliasConfig` `ethSel0`, selector `link.type == 1`, which is how
   talhelper rendered `deviceSelector: physical: true`.
5. Control planes only: `Layer2VIPConfig` `192.168.1.11` on `ethSel0`.
6. `LinkConfig` `ethSel0`: `<ip>/24`, gateway `192.168.1.1`.

`${TS_OAUTH_SECRET}` is the only variable. The generator replaces it by
plain text matching before talosctl reads the file.

## The generator

`scripts/talos-genconfig.sh` keeps today's interface. The talos-drift check
calls it as it is:

| Variable | Default | Meaning |
| --- | --- | --- |
| `TALOS_SECRET_FILE` | `$TALOS_DIR/talsecret.sops.yaml` | Bundle. Sealed when it has a `sops:` line, plaintext otherwise |
| `TALOS_OUT_DIR` | `$TALOS_DIR/clusterconfig` | Output directory |
| `WORKLOAD_ISOLATION` | empty | `true` or `false` overrides `SecurityProfileConfig.workloadIsolation` |
| `TALOS_DIR` | `<repo>/talos` | New: the tree to render; tests point it at a modified copy |

Steps, all under `set -euo pipefail`, `umask 077`, `LC_ALL=C`:

1. Check that `talosctl` and `yq` are on `PATH`, and `sops` when the bundle
   is sealed.
2. Read `talosVersion` and `kubernetesVersion` and run the range check
   ([Versions](#versions)). Read `schematicID`, the node list and both
   patch lists, and validate them ([Input validation](#input-validation)).
   Read `clusterName` and the endpoint from `base/controlplane.yaml`.
3. Make `work=$(mktemp -d)` and `trap 'rm -rf "$work"' EXIT`.
4. Bundle. Sealed (a `^sops:` line): the function `talos_decrypt
   <sealed> <out>` of `scripts/lib/talos.sh` first runs the age lookup of
   today's script, then `sops -d`:

   ```bash
   talos_decrypt() {
     # SC1091: pre-commit passes only the staged files, so the library may not be an input.
     # shellcheck source=scripts/lib/sops-age.sh disable=SC1091
     . "$(dirname "${BASH_SOURCE[0]}")/sops-age.sh"
     sops_age_env || return 1
     sops -d --input-type yaml --output-type yaml "$1" > "$2" || return 1
   }
   ```

   The lookup takes `SOPS_AGE_KEY`, `SOPS_AGE_KEY_FILE`,
   `~/.config/sops/age/keys.txt` or the macOS default, and exports
   `SOPS_AGE_KEY_FILE`. The generator calls `talos_decrypt <file>
   "$work/bundle.yaml" || die "cannot decrypt <file>"` in its own shell,
   never inside `$(...)`, so the export reaches the next `sops`. On the
   left of `||` the function runs with errexit off, so each step returns
   explicitly. Plaintext: used in place, and `sops-age.sh` is not sourced.
   Tailscale key: sealed, after `talos_decrypt`, `sops -d --extract
   '["TS_OAUTH_SECRET"]' "$TALOS_DIR/talenv.sops.yaml"` into a shell
   variable, with `|| die`; otherwise the literal `placeholder`. This is
   today's behaviour: the drift check copies the node's live key in.
5. Write `$work/secrets-controlplane.yaml` and `$work/secrets-worker.yaml`
   ([Secrets](#secrets)), `$work/versions-controlplane.yaml` and
   `$work/versions-worker.yaml` ([Versions](#versions)).
6. Copy the `talos/patches/talosctl/` files with `kind:
   SecurityProfileConfig` and apply the `WORKLOAD_ISOLATION` substitution,
   as today.
7. For each node in file order:
   - Copy its node patch to `$work`, replacing `${TS_OAUTH_SECRET}` with
     `awk` and `ENVIRON` (`index` and `substr`, no regex), as
     `platform/talos-drift/check.sh` does.
   - Fail if `${` is left.
   - Run `talosctl machineconfig patch base/<role>.yaml` with, in this
     order:
     1. `--patch @secrets-<role>`
     2. `--patch @versions-<role>`
     3. `--patch @<node patch>`
     4. every `patches` entry
     5. on control planes, every `controlPlane.patches` entry
     6. every `patches/talosctl/*.yaml` sorted by name
     7. on control planes, every `patches/talosctl/controlplane/*.yaml`

     The output is `-o $work/out/<clusterName>-<hostname>.yaml`. This order
     is the prototype's, and the byte identity depends on it.
8. `talosctl gen config <clusterName> <endpoint> --with-secrets
   <bundle> --output-types talosconfig -o $work/out/talosconfig`, then
   `talosctl --talosconfig $work/out/talosconfig config endpoint <control
   plane addresses in file order>`. `--talosconfig` is always explicit. The
   CronJob's `TALOSCONFIG` is a read-only Secret mount, and the operator's
   file is never touched. There is no `config node` call, so `nodes` stays
   unset. talhelper set all four addresses there, which made a command
   without `-n` (a `reboot`, an `upgrade`) reach every node at once. No
   command in the Taskfile, the scripts or the docs relies on it (checked
   with `git grep` on 2026-12-23), and `docs/talos-cheatsheet.md` already
   says the file "has no default node".
9. `mkdir -p` the output directory (mode 0700), then move the rendered
   files into it. Nothing in the output directory changes until every file
   has rendered.
10. Print `talos-genconfig: <n> machine config(s) in <dir>`, as today.

The patch entries in `talconfig.yaml` keep talhelper's `"@./patches/x.yaml"`
form. The generator strips `@./` and resolves the rest under `$TALOS_DIR`.

### Secrets

Every field is read with `yq -e`, so a missing or null field fails. Every
value must match its pattern before use: `^[A-Za-z0-9+/=_-]{16,8192}$`, or
`^[a-z0-9]{6}\.[a-z0-9]{16}$` for the two tokens. Each value is written
double-quoted with the shell builtin `printf`, so it never lands in an
argument list and cannot break the YAML.

| Bundle field | Config field | Roles |
| --- | --- | --- |
| `trustdinfo.token` | `machine.token` | both |
| `certs.os.crt` | `machine.ca.crt` | both |
| `certs.os.key` | `machine.ca.key` | control plane (workers keep the base's `""`) |
| `cluster.id`, `cluster.secret` | `cluster.id`, `cluster.secret` | both |
| `secrets.bootstraptoken` | `cluster.token` | both |
| `certs.k8s.crt` | `cluster.ca.crt` | both |
| `certs.k8s.key` | `cluster.ca.key` | control plane |
| `certs.k8saggregator.crt`, `.key` | `cluster.aggregatorCA.crt`, `.key` | control plane |
| `certs.k8sserviceaccount.key` | `cluster.serviceAccount.key` | control plane |
| `certs.etcd.crt`, `.key` | `cluster.etcd.ca.crt`, `.key` | control plane |
| `secrets.secretboxencryptionsecret` | `KubeEtcdEncryptionConfig` `config.resources[0].providers[0].secretbox.keys[0].secret`, key `name: key1`, `resources: [secrets]` | control plane |

The key name `key1` is a literal in the template in `scripts/lib/talos.sh`,
with a comment: the Secrets in etcd are encrypted under that name, and a
rename makes them unreadable. Fields the bundle has beyond these 14 are
ignored, and each one is named on stderr, without its value. This lets a
future talosctl add bundle fields without breaking the drift check.

### Versions

- Workers: `machine.kubelet.image: ghcr.io/siderolabs/kubelet:<kubernetesVersion>`
  and `machine.install.image:
  factory.talos.dev/metal-installer/<schematicID>:<talosVersion>`.
- Control planes: the same, plus `image: registry.k8s.io/<component>:<kubernetesVersion>`
  in `KubeAPIServerConfig`, `KubeControllerManagerConfig`,
  `KubeSchedulerConfig` and `KubeProxyConfig`. These are the strings
  talhelper wrote and `talosctl upgrade-k8s` writes.

The range check reads one variable in `scripts/lib/talos.sh`, the range
table:

```bash
# Kubernetes minors each Talos minor supports (the support matrix). A new
# Talos minor's entry lands in the PR that bumps talosVersion (docs/talos.md).
TALOS_K8S_RANGES="1.14:1.33-1.37"
```

`talos_k8s_range <talosVersion>` prints `<min> <max>` for the Talos minor,
or fails. `talos_check_versions` compares the Kubernetes minor with them as
integers (bash 3.2, no `sort -V`). A Kubernetes minor outside the range
fails with `Kubernetes <minor> is outside 1.33-1.37 for Talos 1.14 (see
https://docs.siderolabs.com/talos/v1.14/getting-started/support-matrix)`.
A Talos minor without an entry fails with `no Kubernetes range for Talos
<minor>: add it to TALOS_K8S_RANGES in scripts/lib/talos.sh, in the PR that
bumps talosVersion, from
https://docs.siderolabs.com/talos/v<minor>/getting-started/support-matrix`.
The 1.14 range comes from that matrix and from the Talos machinery constant
`talos114.MaximumKubernetesVersion` (1.37.99).

Main carries no entry above `talosVersion`'s minor. CI enforces this: the
table's highest Talos minor must equal `talosVersion`'s
([CI job](#ci-job-talos)). So a Renovate Talos minor PR stays red on
`talos` until a person adds its line in that PR. A red PR cannot merge, even
with GitHub auto-merge on, because `ci` is required.
On 2026-12-23, Renovate PR #2858 (Talos v1.15.0) has auto-merge on.
Had the switch shipped a `1.15` entry, #2858 would have gone green after
its next rebase and merged at any hour. That would move the
`TalosUpgrade` target past the pending v1.14.9 rollout before the go.

Since 2026-12-24, #2858 and #2647 are drafts labelled `no-automerge`, with
auto-merge off.

Phase (b) adds the 1.15 entry on #2858, after the go, as one signed commit
on the Renovate branch:

- `scripts/lib/talos.sh`: `TALOS_K8S_RANGES="1.14:1.33-1.37 1.15:1.33-1.38"`.
  The range is from the 1.15 support matrix and
  `talos115.MaximumKubernetesVersion` (1.38.99).
- `tests/bash/test_talos_lib.sh`: `v1.15.0` with `v1.38.0` accepted,
  `v1.15.0` with `v1.39.0` refused.

Nothing else in this spec's code changes for 1.15; the CI cases derive
their versions from main ([CI job](#ci-job-talos)). Phase (b) merges #2858
like this, after its preconditions (phase (a) done, an etcd snapshot, a
silence). Pause the train (`RENOVATE_TRAIN_PAUSED="2858 <utc>"`). Tick
#2858's rebase box: Renovate rebuilds the branch on main (no commit of
ours is on it yet), and its `talos` job fails with `no Kubernetes range
for Talos 1.15`. On the new head, push the one signed commit (a normal
push, no force). Once `ci` is green, `gh pr ready 2858`, then merge with
`scripts/pr-merge.sh 2858`, which rebases with a signed commit if main has
moved. Lift the pause after the merge. The `no-automerge` label stays, so
the train never turns auto-merge on. The exact commands, and what else
#2858 needs (`TALOSCTL_VERSION`, #2879), belong to the rollout runbook.

### Schematic ID

The generator uses the recorded `schematicID`. It never hashes, so a yq
version difference on the Mac cannot change the installer reference.
CI checks the binding:
`yq -I4 '.schematic | ... comments="" | ... anchor=""' talos/talconfig.yaml
| sha256sum` must equal `schematicID`. The ID must also equal the ID in
every rendered installer image. This replaces the `EXPECTED_SCHEMATIC`
constant. A new schematic is registered with:

```sh
yq -I4 '.schematic | ... comments="" | ... anchor=""' talos/talconfig.yaml |
  curl -fsS -m 30 -X POST --data-binary @- https://factory.talos.dev/schematics
```

The Factory answers `{"id":"<id>"}`, and the ID must equal `schematicID`.

## Node commands

`scripts/talos-run.sh <apply|upgrade|upgrade-k8s|image-url> [<node>]`
replaces `talhelper gencommand` and `genurl`. It runs from
`$TALOS_DIR` so the paths are those talhelper printed. It prints each
command, then runs it. It stops at the first failure and returns
talosctl's exit code. `<node>` is a hostname or an address from
`talconfig.yaml`; empty means every node in file order. These are the
recorded `talhelper gencommand` outputs it must reproduce, without the
trailing `;`:

| Task | Command (talhelper 3.1.17, 2026-12-23) |
| --- | --- |
| `talos:apply [-- <node>]` | `talosctl apply-config --talosconfig=./clusterconfig/talosconfig --nodes=192.168.1.247 --file=./clusterconfig/homelab-homelab-cp-1.yaml` |
| `talos:upgrade [-- <node>]` | `talosctl upgrade --talosconfig=./clusterconfig/talosconfig --nodes=192.168.1.240 --image=factory.talos.dev/metal-installer/21cb209fd2bf7aa421d4f2ae391ca60c97b25694cda234c067f992a2709f0646:v1.14.9 --drain=false` |
| `talos:upgrade-k8s [-- <node>]` | `talosctl upgrade-k8s --talosconfig=./clusterconfig/talosconfig --to=v1.37.4 --nodes=192.168.1.247`; without a node, the first control plane; with one, its address |
| `talos:image-url` | prints `https://factory.talos.dev/image/<schematicID>/<talosVersion>/metal-arm64.raw.xz` |

Kept from talhelper: `upgrade-k8s` on a worker fails before any call
(talhelper: "node with hostname homelab-w-1 is not a controlplane node").
The Taskfile runs `talos:genconfig` before `apply`, `upgrade` and
`upgrade-k8s`, as today. `talos:run` and its `GENCOMMAND` variable go away.

`image-url` takes no node: every node uses the one schematic. It prints
exactly one line on stdout, the bare URL, equal to `talhelper genurl image
--offline-mode -n <any node>`, and nothing on stderr. It does not print the
command first, unlike the other actions. The Taskfile task has `silent:
true` and no `talos:genconfig` dependency, so `URL=$(task talos:image-url)`
holds only the URL and needs no secrets. A node argument to `image-url` is
an error (exit 1, `image-url takes no node`).

## CI job `talos`

Task 1 (talhelper still in):

- `install-tool.sh` learns `yq`:
  `fetch "https://github.com/mikefarah/yq/releases/download/$v/yq_linux_amd64" "$(need YQ_SHA256)"`,
  then `install -m 0755 "$work/dl" "$bin/yq"`. `YQ_VERSION: v4.55.1`. For
  `YQ_SHA256`, the implementer first verifies the release's
  `checksums.bundle` against `checksums` with the pinned cosign
  (`cosign verify-blob --bundle checksums.bundle
  --certificate-identity-regexp '^https://github.com/mikefarah/yq/'
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
  checksums`) and records the identity it printed in the PR body. The
  `checksums` file has several hashes per line, in the column order that
  `checksums_hashes_order` lists one name per line. The sha256 is the
  `yq_linux_amd64` line's field `N + 1`, where `N` is the line number of
  `SHA-256` in `checksums_hashes_order`; field 1 is the file name.
  `ci/vuln-scan.yaml` gets `YQ: {ecosystem: Go, package:
  github.com/mikefarah/yq/v4}`. The job installs `talhelper talosctl yq`
  and its cache key adds `YQ_VERSION`. `install-tool.sh` puts its bin
  directory on `GITHUB_PATH`, so the pinned yq comes before the runner's.
- `tests/bash/test_install_tool.sh` gets a `yq` case on its stubbed curl:
  the right sha256 installs `yq` and logs the URL above; a wrong one exits
  1 with `sha256 mismatch`.
- `talos-validate.sh` adds the equivalence step. With the throwaway bundle
  it already makes (`talhelper gensecret`), it runs
  `scripts/talos-render.sh` into `$tmp/new-default` and, with
  `WORKLOAD_ISOLATION=true`, into `$tmp/new-isolated`. It then runs `cmp`
  on each file against the talhelper render. A mismatch reports the file,
  the first differing line number and the `kind` of the document holding
  it, never the content.

Task 3 (the switch):

- Remove the talhelper parts: `TALHELPER_*`, `install-tool.sh` `talhelper`,
  `vuln-scan.yaml` `TALHELPER`, `talhelper validate` and the equivalence
  step. The throwaway bundle becomes `talosctl gen secrets -o
  "$tmp/talsecret.yaml"`. Check `tests/fixtures/vuln-scan/` and the
  vuln-scan tests for the removed tool.
- Keep every existing invariant. Add these:
  - The `schematicID` binding. A copy with one changed character must fail
    it.
  - On control planes, `KubeEtcdEncryptionConfig` has exactly one provider:
    `secretbox`, with one key named `key1`. Workers have no
    `KubeEtcdEncryptionConfig`.
  - The kubelet image is `ghcr.io/siderolabs/kubelet:<kubernetesVersion>`.
    On control planes, the four component images carry
    `<kubernetesVersion>`.
  - `HostnameConfig.hostname` is the node's hostname, and `LinkConfig` has
    `<ipAddress>/24`.
  - `talos/nodes/` holds exactly one file per node in `talconfig.yaml`.
  - No file in `talos/base/` or `talos/nodes/` holds a `BEGIN` PEM line, a
    run of 40 or more base64 characters, a `[a-z0-9]{6}\.[a-z0-9]{16}`
    token or an `image:` line.
  - No render holds `KubeletConfig`, `UnattendedInstallConfig`,
    `VolumeConfig`, `KubeClusterConfig` or `DiscoveryIdentityConfig`. That
    would be the native layout creeping in.
  - No render holds `${`.
  - `talosconfig` has the context `homelab`, the control plane addresses
    as endpoints in file order, and a null `.contexts.homelab.nodes`.
  - The range table: its highest Talos minor equals `talosVersion`'s
    (`talos_check_range_table <talosVersion> <table>` in the lib, called
    with `$TALOS_K8S_RANGES`). The same call with the table plus an entry
    for the next minor must fail.
  - Range refusals, each on a `TALOS_DIR` copy, with the versions derived
    from main's so that phase (b) needs no edit here:
    - `kubernetesVersion` one minor above the top of the range
      (`v1.38.0` today) must fail and name the range (`1.33-1.37`).
    - `talosVersion` one minor above main's (`v1.15.0` today) with main's
      `kubernetesVersion` must fail with `no Kubernetes range for Talos
      <minor>`.
  - Version bumps change only image lines. Two `TALOS_DIR` copies render
    with the same throwaway bundle as the default render:
    - Talos patch plus one (`v1.14.10` today). `diff <default> <bumped> |
      grep '^[<>]'` gives, per file, exactly one `<` and one `>` line, both
      matching `^[<>] *image: factory\.talos\.dev/metal-installer/<schematicID>:`.
    - Kubernetes patch plus one (`v1.37.5` today). Per worker file, one
      pair: the kubelet. Per control plane file, five pairs: the kubelet,
      which is indented under `machine.kubelet`, and the images of
      `KubeAPIServerConfig`, `KubeControllerManagerConfig`,
      `KubeSchedulerConfig` and `KubeProxyConfig`, which are top-level keys
      at column 0 of their documents. Every line matches
      `^[<>] *image: (ghcr\.io/siderolabs/kubelet|registry\.k8s\.io/kube-(apiserver|controller-manager|scheduler|proxy)):`.

    In both cases every `>` line ends with `:<new version>`, and a
    mismatch reports the file and the count, never the line.

## The drift CronJob

`platform/talos-drift/cronjob.yaml` (task 3):

- The `talhelper` volume and its mount go.
- A `yq` image volume comes in:
  `ghcr.io/mikefarah/yq:4.55.1@sha256:<index digest>`, with the comment
  `# renovate: datasource=docker depName=ghcr.io/mikefarah/yq`,
  `pullPolicy: IfNotPresent`, mounted read-only at `/opt/yq`.
- `PATH` becomes `/opt/talosctl:/usr/local/bin:/usr/bin:/bin:/opt/yq/usr/bin`.
  The yq volume comes last: the image is an Alpine minirootfs plus
  `/usr/bin/yq`, and its `/usr/bin` also holds busybox applet links (`awk`,
  `sort`, `wget`, ...). Last on `PATH`, only `yq` resolves there, and the
  check keeps the bash image's own tools.
- The header comment names talosctl and yq.

Before writing the reference, the implementer reads the index digest. They
check that the index lists `linux/arm64`, and that the Dockerfile at the tag
installs a static `/usr/bin/yq`. On 2026-12-23 the tag's manifest digest
was `sha256:fa87b3ad7c976c0bed64906caf15d7038da29b47d70259a613aa7694de6dc71b`.

`check.sh` keeps its logic. Only its header comment changes. It already
passes `TALOS_SECRET_FILE` (the bundle from `gen secrets
--from-controlplane-config`) and `TALOS_OUT_DIR` to
`scripts/talos-genconfig.sh` from main's tarball. The generator stays within
the CronJob's limits:

- the 16 MiB memory `/tmp`;
- `HOME=/work`;
- a read-only root filesystem;
- busybox `awk`, `sed`, `mktemp` and `sort`.

## The proof (task 1)

Before the switch, on the operator's Mac, all from one worktree at the task
1 head:

1. Offline, with the sealed files:
   - Run `scripts/talos-genconfig.sh` (talhelper) into `A/` and
     `scripts/talos-render.sh` into `B/`, with the same `talosctl` first on
     `PATH`.
   - Repeat with three binaries: the `TALOSCTL_VERSION` release, the
     operator's talosctl, and v1.15.0. Each is downloaded and checked
     against the release's `sha256sum.txt`.
   - For each pair and node, record `cmp` as `identical` or `differs at
     line N (<kind>)`.
   - For `talosconfig`, compare `.context`, `.contexts.homelab.endpoints`
     and `.contexts.homelab.ca` (yq into `cmp`, nothing printed). Expected:
     `identical` for all three. Record `.contexts.homelab.nodes | length`
     for both: `4` for A and `0` for B (null), which is the intended
     difference of requirement 1.4.
2. Live, read-only, with `TALOSCONFIG=~/homelab-backups/talos/talosconfig`:
   - For each node, run `talosctl -n <ip> apply-config --dry-run -f A/<file>`
     and the same with `B/<file>` into two files, and `cmp` them.
   - Record only `same` or `different` and each output's line count
     (`grep -c .` of the output, as `platform/talos-drift/check.sh`
     counts). The diff of a config can hold secrets, so nothing more is
     shown.
   - Run this with the renders of the `TALOSCTL_VERSION` binary and of
     v1.15.0. Equal results confirm that the nodes compare without regard
     to the encoder's version. They also predict the first CronJob run on
     talosctl v1.15.0.
   - Expected: `same` for A versus B on every node; this is the blocking
     result. Each output is a non-empty diff, because TalosConfigDrift
     fires on all four nodes today, and its line count is the baseline.
   - Also record, per node, `installer-only: yes` or `no`: `yes` when every
     `+` and `-` line of the diff body (the `+++` and `---` headers
     excluded) matches
     `^[-+] *image: factory\.talos\.dev/metal-installer/[0-9a-f]{64}:v1\.14\.[0-9]+$`.
     Only that word is printed. `no` is expected: #3040
     (`imageMinimumGCAge` 6h to 15m) is merged and not applied until
     2026-12-28. `no` does not block the switch, since both renders drift
     the same way; it is reported to the orchestrator as a fact for phase
     (a).
   - Also record, per node, `known-drift-only: yes` or `no`: `yes` when
     every `+` and `-` body line matches
     `^[-+] *(image: factory\.talos\.dev/metal-installer/[0-9a-f]{64}:v1\.14\.[0-9]+|imageMinimumGCAge: (6h|15m))$`.
     Informational, not blocking; only the word is printed.
   - If the two binaries' renders give different dry-run results, record
     both. The talosctl v1.15.0 result, the CronJob's binary, becomes the
     baseline for acceptance 13. That does not block the switch, because
     the difference is in the encoder, not the generator.
3. `talosctl --talosconfig B/talosconfig -n 192.168.1.239 version --short`
   prints a server tag.
4. The PR body carries each command, where it ran, and its result lines.
   The line counts of step 2 are the baseline for acceptance 13. Rendered
   files and dry-run outputs are deleted when the task ends.

If step 1 shows `differs` with the same binary, the task stops and reports.
It does not change the base to force a match without a reason per line
(requirement 1.6).

## Error handling

Every generator failure is fatal and exits 1. A partial or guessed render
must never reach `apply-config`. Messages go to stderr, prefixed
`talos-genconfig:`. They name the file, the field or the node, never a
value.

| Operation | Failure | Caller receives |
| --- | --- | --- |
| Tools | `talosctl` or `yq` missing; `sops` missing with a sealed bundle | `<tool> not found on PATH` |
| `talconfig.yaml` | missing file, missing or malformed key (see the next section) | the key and the rule it broke |
| Versions | format, unknown Talos minor, Kubernetes outside the range | the range and the support matrix URL |
| Age identity | `sops_age_env` finds no identity (sealed bundle only) | its own message (the paths it looked in, how to restore the key), then `cannot decrypt <file>` |
| Decrypt | `sops -d` fails (wrong key, MAC mismatch) | `cannot decrypt <file>` and sops' first stderr line, which never holds plaintext |
| Bundle | required field missing, null or not matching its pattern | the field name |
| Bundle | extra field | not fatal: `ignoring bundle field <name>` |
| Tailscale key | missing in `talenv.sops.yaml` or not matching `^[A-Za-z0-9_-]+$` | `TS_OAUTH_SECRET` and the rule |
| Node patch | file missing, `${` left after substitution | the file |
| Patch list | entry outside `patches/` or missing | the entry |
| `talosctl machineconfig patch`, `gen config`, `config endpoint` | non-zero exit | `talosctl <command> failed for <host>` and talosctl's stderr with runs of 32 or more base64 characters, tokens and `tskey-[A-Za-z0-9-]+` replaced by `<redacted>`: a decode error can quote a value |
| Output directory | cannot create or write | the directory |

What each caller does:

- The CI job fails with `::error::` lines, so `ci` is red and nothing
  merges.
- `task talos:apply`, `upgrade` and `upgrade-k8s` stop at `talos:genconfig`,
  before any node is contacted.
- `check.sh` exits (`set -e`) and the Job retries twice, then fails. Nothing
  is pushed, and `TalosDriftCheckStale` (`action: review`) fires after 2
  days.

`scripts/talos-run.sh` fails before any talosctl call on these errors. It
names the problem:

- an unknown node;
- `upgrade-k8s` on a worker (as talhelper did);
- a node argument to `image-url`;
- a missing `clusterconfig/talosconfig` or node file, with a pointer to
  `task talos:genconfig`.

The talosconfig and node-file checks apply to `apply`, `upgrade` and
`upgrade-k8s` only. `image-url` reads only `talconfig.yaml`.

A talosctl failure on node N stops the loop. Its exit code is returned, and
the nodes after N are not touched.

## Input validation

| Input | Required | Rule | On failure |
| --- | --- | --- | --- |
| `talosVersion`, `kubernetesVersion` | yes | `^v[0-9]+\.[0-9]+\.[0-9]+$` (no pre-release) and the range check | fatal |
| `schematicID` | yes | `^[0-9a-f]{64}$` | fatal |
| `nodes` | yes, at least one control plane | `hostname` `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`, unique; `ipAddress` dotted IPv4, unique; `controlPlane` `true` or `false` | fatal |
| `patches`, `controlPlane.patches` | optional lists | entries `^"?@\./patches/[a-z0-9/_-]+\.yaml"?$`, the file exists | fatal |
| `base/*.yaml` | yes | readable; `cluster.clusterName` `^[a-z0-9-]+$`; `cluster.controlPlane.endpoint` `^https://[0-9.]+:[0-9]+$` | fatal |
| `nodes/<hostname>.yaml` | one per node | exists | fatal |
| Bundle fields | the 14 listed | the patterns in [Secrets](#secrets) | fatal; extra fields ignored |
| `TS_OAUTH_SECRET` | when sealed | `^[A-Za-z0-9_-]+$` | fatal |
| `WORKLOAD_ISOLATION` | optional | empty, `true` or `false` (today's rule) | fatal |
| `talos-run.sh` action, node | action required | action from the four; node a listed hostname or address; no node for `image-url` | exit 1 before any call |
| `TALOS_K8S_RANGES` | yes | space-separated `<major>.<minor>:<major>.<minor>-<major>.<minor>` entries, minors unique, min not above max | fatal |

## Invariants

| Invariant | Enforced by | Why there |
| --- | --- | --- |
| Secretbox key `key1`, one key, control planes only | The generator writes it from a fixed template; CI checks the render | Only the generator writes the field; CI catches an edit of the template. A rename makes every Secret unreadable |
| The render equals the talhelper pipeline's | Task 1's proof, and CI's equivalence step until the switch | It is a one-time property of the switch; afterwards the base is fixed, and the layout checks below hold it |
| The layout stays fixed: no native documents, and a version bump changes only image lines | CI | Later edits to patches or the base are made by people and agents |
| No secret in `talos/base/`, `talos/nodes/` or git | CI pattern checks and gitleaks | These files are edited by hand |
| Kubernetes within the Talos minor's range | The generator | Every caller (Mac, CI, drift) must refuse, as talhelper did; it keeps #2647 red while main is on Talos 1.14 |
| No range entry above `talosVersion`'s minor | CI (`talos_check_range_table`) | It is what keeps an auto-merged Renovate Talos minor PR red until a person adds the entry in it; the generator alone cannot tell an early entry from a due one |
| The generated `talosconfig` has no default nodes | The generator (no `config node`); CI checks it | A default that names every node turns a command without `-n` into a cluster-wide one |
| `schematicID` is the hash of `schematic`; installer images carry it | CI, and the generator writes it | The nodes run that ID (tuppr keeps it), so the generator must not depend on yq's formatting |
| `talosVersion` and `kubernetesVersion` equal tuppr's targets | CI (today's check) | Unchanged |
| A node patch per node, matching hostname and address | The generator (presence) and CI (values) | The generator cannot render without a patch; CI compares the values |
| Renders never committed | `.gitignore` and CI's git-ignore check (today's) | Unchanged |
| `TALOSCONFIG` and the operator's talosconfig are never written | The generator always passes `--talosconfig <work file>` | The CronJob mounts it read-only; it keeps the operator able to log in |

## Edge cases

- Bytes depend on the talosctl version (the `auto: 'off'` quoting).
  Comparisons always use one binary. The nodes re-encode before they diff,
  so a CronJob on talosctl v1.15.0 and nodes on v1.14.8 report no drift
  from that. Task 1's live step confirms it.
- `talosctl machineconfig patch` with no `--patch` copies its input
  unchanged. The generator always passes at least three patches, so it
  never relies on that.
- Glob order of `patches/talosctl/*.yaml` is fixed by `LC_ALL=C`.
- A Renovate Talos minor PR (#2858, v1.15.0) fails `talos` with `no
  Kubernetes range for Talos 1.15` until the phase (b) commit adds the
  entry ([Versions](#versions)). Then it changes only installer image
  lines and is validated with the CI's talosctl. Its rehearsal
  (`talos-upgrade`) is unchanged: it never used talhelper. #2858 is not
  rebased automatically (`rebaseWhen: conflicted`; renovate-next skips
  drafts and `no-automerge`). Its latest `talos` run keeps talhelper's
  refusal until phase (b) ticks its rebase box.
- #2647 (Kubernetes 1.38) stays red on Talos 1.14 through the range check,
  as it did through talhelper. Once main is on Talos 1.15, the generator
  passes it, and repo-policy `k8s-version-match` keeps it red until its
  own commit moves the CI Kubernetes pins.
- The range refusals in CI are derived from main's versions. On #2858
  before the phase (b) commit, the generator fails before they run; after
  it, they test Talos 1.16 and Kubernetes 1.39.
- The drift check rebuilds the bundle from a running control plane. Field
  names and values equal the sealed bundle's (talosctl v1.14.8 and
  v1.15.0).
- A new or replaced node needs a `nodes` entry and a node patch, plus
  today's `StaticHostConfig` and firewall entries. A fresh cluster renders
  from the base with a new `talosctl gen secrets` bundle. The DR cluster's
  generator is the `disaster-recovery-strategy` spec's choice, through an
  issue opened in task 5.
- talhelper used to write `clusterconfig/.gitignore`. The generator does
  not; the repository's `.gitignore` already covers the directory, and an
  old file left there is harmless.
- The base keeps every default talhelper rendered (Pod Security admission,
  audit policy, discovery, `FilesystemTrimConfig`). They stay as they are
  until someone patches them.

## Testing

| Level | What | Where |
| --- | --- | --- |
| Unit | `scripts/lib/talos.sh`: bundle to secrets patch with a bundle the test builds at runtime from fake values (no key material in git); pattern rejections; extra-field note; the range table (1.14 with 1.33 and 1.37 accepted, 1.32 and 1.38 refused, minor 1.99 unknown, so that phase (b) edits no case, malformed entries refused, `talos_check_range_table` with an entry above `talosVersion`'s minor refused); Tailscale substitution of a value with `&`, `/` and `?`; node list parsing and validation; patch list parsing; `talos_decrypt` with a fake `sops` that fails unless `SOPS_AGE_KEY_FILE` is set, `HOME` at a temp dir and the identity only in `$HOME/.config/sops/age/keys.txt` (one line, `AGE-SECRET-KEY-` and a fake suffix written at runtime, which no secret scanner matches), and with no identity at all (fails); a fake `sops` that exits 1 gives `cannot decrypt` | `tests/bash/test_talos_lib.sh` (runner's mikefarah yq v4, checked; no talosctl) |
| Unit | `scripts/ci/install-tool.sh yq`: right and wrong sha256 on the stubbed curl | `tests/bash/test_install_tool.sh` |
| Unit | `scripts/talos-run.sh` with a fake talosctl that records argv: apply of all nodes and of one (by hostname and by address), upgrade, upgrade-k8s default and explicit, upgrade-k8s on a worker refused, unknown node refused, stop at the first failure, `image-url` (stdout is exactly one line, the URL; stderr empty; a node argument refused; with no `clusterconfig/` it prints the URL) | `tests/bash/test_talos_run.sh` |
| Unit | `check.sh` against fakes (exists, unchanged) | `tests/bash/test_talos_drift.sh` |
| Integration | real talosctl: render, `validate --mode metal`, invariants, negative cases, equivalence (task 1 to 3) | CI job `talos` |
| Live, read-only | task 1 dry-runs and `talosctl version`; the first `talos-drift` run after the switch | task 1 PR body; acceptance 13 |

## Sequencing with 2026-12-24

The 2026-12-24 windows did not run (disk-pressure incident, #3041). Node
work runs from 2026-12-28: the kubelet image GC apply (#3041), tuppr to
v1.14.9, Talos 1.15.0 (phase (b) here), Kubernetes 1.38. The signals below
are read in that runbook's pre-flight.

On main by 2026-12-24 07:00Z: tasks 1, 2 and 3, each merged with
`scripts/pr-merge.sh` on green `ci`. Nothing in them reaches a node. After
task 3, Argo CD syncs the CronJob, and the 05:40Z run is the first with the
new generator and talosctl v1.15.0. Signals for the 08:00Z go/no-go:

1. `ci` is green on main at the task 3 merge, and main still contains it.
   A failed 05:40Z Job does not change the Application's health (Argo CD's
   CronJob health is overridden to Healthy in
   `bootstrap/argocd-values.yaml`) and cannot trigger auto-rollback, which
   also reverts only merges under an hour old. Signal 2 is what detects it.
2. The 2026-12-24 `talos-drift` Job is Complete, and
   `talos_config_drift_last_success_timestamp_seconds` is after 05:40Z.
3. `talos_config_drift{node}` per node equals task 1's dry-run result: 1
   while the nodes run v1.14.8 and main says v1.14.9.
4. #2858 is open, unmerged and red on `talos`, and `TalosUpgrade/cluster`
   still targets v1.14.9. #2858 is not rebased automatically
   (`rebaseWhen: conflicted`; renovate-next skips drafts and
   `no-automerge`). Its latest `talos` run keeps talhelper's refusal until
   phase (b) ticks its rebase box. It stays red until the phase (b) commit.

If tasks 1 to 3 are not merged by then, Talos 1.15 is a no-go. The Talos
PR cannot pass `ci` with talhelper. Tasks 4 and 5 wait until after the
windows.

## Docs

- Task 3 changes the docs whose commands change:
  - `docs/talos.md`: intro, Layout, Image (URL and registration), Cluster
    secrets (`talosctl gen secrets`), Commands (no talhelper warning, adds
    `talos:image-url`), Validation, and "Why it is like this";
  - in `docs/talos.md` Layout, one line on the range table
    (`TALOS_K8S_RANGES`: a new Talos minor's entry lands in the PR that
    bumps `talosVersion`, and CI refuses an early one), and in its client
    config paragraph, that the generated `talosconfig` has no default node,
    so every command passes `-n`;
  - `docs/talos-cheatsheet.md` (it already says "no default node", which
    becomes true), `docs/runbooks/node-replacement.md` step 3
    (`URL=$(task talos:image-url)`, no node argument), `docs/remote-access.md`
    and `README.md` (the Talos row and the `talos/` row);
  - `.kiro/steering/tech.md` and `structure.md`;
  - the `.sops.yaml` comment, the Renovate description in
    `.github/renovate.json5`, and the comments in
    `talos/patches/talosctl/*.yaml`.
- Task 5 does the radar, the area spec and the rest.

## Why it is like this

Folded into `docs/talos.md` "Why it is like this" when the spec closes.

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

## Responses to the design review

The first review (CHANGES_REQUESTED, 1 HIGH, 4 MEDIUM, 7 NIT). Every
finding is addressed; none is backlogged or ignored.

| # | Finding | Response |
| --- | --- | --- |
| 1 | HIGH: a 1.15 range on main lets #2858 auto-merge unattended | Fix A. Main's range table has only `1.14:1.33-1.37`; phase (b) adds the 1.15 entry on #2858 after the go ([Versions](#versions)). CI now enforces the rule: the table's highest minor equals `talosVersion`'s. The refusal cases derive from main's versions, so phase (b) changes one line and a unit case. Requirement 2.1 and 2.2, acceptance 6 and 7, Edge cases, Sequencing signal 4 and task 3's checks follow. A local 1.15 rehearsal before the switch predicts #2858's CI |
| 2 | MEDIUM: talhelper's `talosconfig` sets `nodes` to all four | Dropped, by decision: no command in the repository or the docs relies on it, and the cheatsheet already says "no default node". Requirement 1.4, acceptance 4, generator step 8, proof step 1, a CI invariant and a `docs/talos.md` line |
| 3 | MEDIUM: `^ +image: ` misses the column-0 component images | `^[<>] *image: `, with the expected lines per bump: one installer pair per file for Talos; one kubelet pair per worker and five pairs per control plane for Kubernetes ([CI job](#ci-job-talos)) |
| 4 | MEDIUM: the sealed-mode age lookup is unspecified | `talos_decrypt` sources `scripts/lib/sops-age.sh` and runs `sops_age_env` before either `sops -d` (generator step 4); requirement 4.5, a unit case with a fake `sops`, acceptance 15 |
| 5 | MEDIUM: acceptance 10 named `check-pins.sh` | Acceptance 10 now names `install-tool.sh`'s sha256 check in the job log, a `yq` case in `test_install_tool.sh`, the vuln-scan entry and the CronJob digest pattern |
| 6 | NIT: the yq volume shadows the container's tools | `/opt/yq/usr/bin` is last on `PATH` |
| 7 | NIT: the auto-rollback claim in Sequencing | Replaced: a failed Job changes no health and cannot trigger auto-rollback; signal 2 detects it |
| 8 | NIT: the worker guard is not new | "Kept from talhelper", in Node commands, Error handling and task 2 |
| 9 | NIT: `image-url` output format | One bare URL line on stdout, no node argument, `silent: true`; requirement 4.2, acceptance 16, the runbook's step 3 in task 3 |
| 10 | NIT: the proof's "Expected" cannot be checked | Restated: `same` for A versus B is the blocking result, each output non-empty, line counts the baseline; plus an `installer-only: yes/no` pattern test, printed as that word only, not blocking |
| 11 | NIT: the extension comments are lost | Kept under `officialExtensions`; the hash drops comments |
| 12 | NIT: yq's `checksums` file has several hashes per line | Take field `N + 1` of the `yq_linux_amd64` line, `N` from `checksums_hashes_order`, after `cosign verify-blob` of `checksums.bundle` |
