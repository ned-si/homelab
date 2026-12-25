---
kind: area
status: living
created: 2026-10-16
---
# Requirements: platform-talos (as-is)

## Introduction

The nodes run Talos Linux on four Turing RK1 boards: three control planes with
etcd and one worker, eMMC only. Their volumes come from one NAS, TrueNAS
SCALE at `192.168.1.228`, over iSCSI and NFS. This spec records what the node
and storage layer does today: configuration from git, automated upgrades,
drift detection, disk health, the volume labels and the NAS. Stack and
versions: [tech.md](../../steering/tech.md); operating detail:
[docs/talos.md](../../../docs/talos.md),
[docs/talos-cheatsheet.md](../../../docs/talos-cheatsheet.md) and, for the
NAS, [docs/observability.md](../../../docs/observability.md#nas-metrics) and
[docs/architecture.md](../../../docs/architecture.md#why-it-is-like-this).

Non-goals:
- Kubernetes objects above the node (Argo CD owns them: `gitops-delivery`).
- Applying Talos config changes automatically (a config change can reboot a node).

## Glossary

- **Render**: the four machine configs and `talosconfig` that
  `scripts/talos-genconfig.sh` writes to `talos/clusterconfig/`: per node, the
  base patched with talosctl from the bundle, the versions, the node patch and
  the patch lists of `talos/talconfig.yaml`.
- **Base**: `talos/base/controlplane.yaml` and `talos/base/worker.yaml`, the
  machine config the cluster was built with, without secrets, versions or node
  values. Never edited by hand.
- **Node patch**: `talos/nodes/<hostname>.yaml`, the values that differ
  between nodes.
- **Bundle**: the Talos secrets bundle: the sealed `talos/talsecret.sops.yaml`,
  `talosctl gen secrets` output (CI) or `talosctl gen secrets
  --from-controlplane-config` output (the drift check).
- **Range table**: `TALOS_K8S_RANGES` in `scripts/lib/talos.sh`, the
  Kubernetes minors each Talos minor supports.
- **Rollout**: tuppr applying a merged version to the nodes, one at a time.

## Requirements

### Requirement 1: Node configuration is code

**User story:** As the operator, I want every node's configuration in git, so
that a node can be rebuilt from the repository alone.

#### Acceptance criteria

1. THE machine configs SHALL be generated only from `talos/`; the generated
   files and `talosconfig` SHALL stay git-ignored. (CI job `talos`,
   `scripts/ci/talos-validate.sh`, check `git-ignore rules`.)
2. THE generator SHALL render each node as its role's base patched by
   `talosctl machineconfig patch` with, in this order, the secrets from the
   bundle, the versions, the node patch, `patches` and, on control planes,
   `controlPlane.patches`, using only talosctl, mikefarah yq v4, sops (for a
   sealed bundle) and POSIX tools. (`scripts/talos-genconfig.sh`;
   `tests/bash/test_talos_lib.sh` cases `patches` and `controlPlane.patches:
   in order`, `yq is mikefarah's`, `yq is v4`)
3. WHEN a pull request changes `talos/`, THE `talos` job SHALL validate every
   render with `talosctl validate --mode metal` and check the invariants:
   3 control planes and 1 worker; the installer image with `schematicID`; the
   kubelet and control plane images at `kubernetesVersion`; one secretbox
   key, named `key1`, on control planes only; each node's hostname and
   address; the VIP on control planes only; kube-proxy and Flannel off; the
   panic sysctls; the metrics bind addresses; none of the documents of
   `talosctl gen config`'s own layout (`KubeletConfig`,
   `UnattendedInstallConfig`, `VolumeConfig`, `KubeClusterConfig`,
   `DiscoveryIdentityConfig`); no `${` left. (`talos-validate.sh`, checks
   `talosctl validate --mode metal <file>` and `invariants checked`)
4. THE render SHALL succeed with workload isolation both off and on, and the
   cluster SHALL run with it off so iSCSI volumes mount. (`talos-validate.sh`,
   two `genconfig` passes and `WORKLOAD_ISOLATION rejects values other than
   true|false`)
5. THE API endpoint `https://192.168.1.11:6443` SHALL be held by Talos itself
   (`Layer2VIPConfig`), with no kube-vip. (`talos-validate.sh` VIP invariant)
6. THE Image Factory schematic ID SHALL be recorded as `schematicID` next to
   `schematic` in `talos/talconfig.yaml`, and CI SHALL fail unless it is the
   sha256 of the schematic in the Factory's canonical form.
   (`talos-validate.sh`, checks `schematicID is the hash of .schematic` and
   `schematic binding negative: a one-character change breaks it`)
7. IF `kubernetesVersion` is outside the range of `talosVersion`'s minor in
   the range table, or that minor has no entry, THEN the generator SHALL fail
   and name the range and the support matrix; the table's highest Talos
   minor SHALL be `talosVersion`'s, so a new minor's entry lands only in the
   pull request that bumps `talosVersion`.
   (`test_talos_lib.sh` range cases; `talos-validate.sh`, checks `range
   table`, `range table negative` and both `refusal` lines)
8. A patch bump of `talosVersion` SHALL change only the installer image line
   of each render, and one of `kubernetesVersion` only the kubelet image line
   and, on control planes, the four component image lines.
   (`talos-validate.sh`, `bump` checks)
9. THE base and the node patches SHALL hold no key, token or image line, and
   every node SHALL have one node patch. No secret value SHALL appear in git,
   a log or an argument list; renders SHALL be mode 0600 and errors SHALL
   name the field, never the value. (`talos-validate.sh`, check `talos/nodes/
   has one file per node`; `test_talos_lib.sh` bundle cases `names the
   field`; gitleaks)
10. THE generated `talosconfig` SHALL have the context `homelab`, the control
    planes as endpoints in file order and no default nodes, so every command
    passes `-n`. (`talos-validate.sh`, check `talosconfig:`)
11. WITH a sealed bundle, THE generator SHALL find the age identity in
    `SOPS_AGE_KEY_FILE`, `~/.config/sops/age/keys.txt` or the macOS default
    (`scripts/lib/sops-age.sh`), and a failing decrypt SHALL leave no
    output. (`test_talos_lib.sh`, `decrypt` and `render, sops fails` cases)
12. `task talos:apply`, `talos:upgrade` and `talos:upgrade-k8s` SHALL render
    first, then run one talosctl command per node in file order through
    `scripts/talos-run.sh`, stopping at the first failure; `upgrade-k8s`
    SHALL refuse a worker; `task talos:image-url` SHALL print one line, the
    disk image URL, with no node and no secrets.
    (`tests/bash/test_talos_run.sh`)

### Requirement 2: Upgrades without a person

**User story:** As the operator, I want Talos and Kubernetes to upgrade
themselves safely, so that the cluster stays current without a window.

#### Acceptance criteria

1. WHEN Renovate bumps `talosVersion` or `kubernetesVersion`, THE pull request
   SHALL change `talos/talconfig.yaml` and `platform/tuppr/upgrades/`
   together, one minor per pull request. (`talos-validate.sh` fails when they
   differ; Renovate rule "Talos and Kubernetes: one minor per pull request")
2. WHEN such a pull request runs CI, THE `talos-upgrade` job SHALL upgrade a
   throwaway QEMU cluster from main's versions to the new ones and require
   nodes Ready, Cilium OK and a smoke workload answering; a failure blocks
   the automerge. (`scripts/ci/talos-upgrade-rehearsal.sh`, part of `ci`)
3. WHEN the change merges, tuppr SHALL roll it out one node at a time, only
   while etcd is healthy, every node is Ready and every Argo CD Application
   is Healthy (15 min timeout each). (`TalosUpgrade/cluster`,
   `KubernetesUpgrade/kubernetes` reach phase `Completed`)
4. IF a rollout fails or stalls, THEN THE system SHALL page with
   `TalosUpgradeFailed`, `TalosUpgradeNodeFailed`, `TalosUpgradeStuck`,
   `KubernetesUpgradeFailed`, `KubernetesUpgradeStuck` or
   `TupprOperatorAbsent`. (ntfy route in `platform/kube-prometheus-stack/values.yaml`)

### Requirement 3: Running config matches main

**User story:** As the operator, I want to know when a node differs from git,
so that a merged change is never left unapplied.

#### Acceptance criteria

1. THE CronJob `system-upgrade/talos-drift` SHALL run daily at 05:40 UTC,
   render main with `scripts/talos-genconfig.sh`, ask each node with
   `talosctl apply-config --dry-run` whether its config differs, and push
   `talos_config_drift{node}`. (`platform/talos-drift/check.sh`,
   `tests/bash/test_talos_drift.sh`)
2. WHEN a node differs from main, THE system SHALL page with
   `TalosConfigDrift`. (`tests/prometheus/talos_drift_test.yaml`)
3. IF no result arrives for 2 days, THEN THE system SHALL page with
   `TalosDriftCheckStale`. (`tests/prometheus/talos_drift_test.yaml`)
4. THE check SHALL never hold the age key: it rebuilds the cluster secrets
   from a control plane's config in a memory-backed volume.
   (`platform/talos-drift/cronjob.yaml`)
5. THE check SHALL take talosctl and yq from image volumes pinned by digest,
   with yq last on `PATH` so the bash image keeps its own tools.
   (`platform/talos-drift/cronjob.yaml`)

### Requirement 4: Disks last and warn early

**User story:** As the operator, I want eMMC wear and disk pressure visible
before they take a node down.

#### Acceptance criteria

1. THE node-exporter DaemonSet SHALL export `node_emmc_life_time_estimate`
   and `node_emmc_pre_eol_info` for every eMMC every 5 minutes. (`emmc-wear`
   sidecar in `platform/kube-prometheus-stack/values.yaml`; Homelab / Nodes)
2. WHEN wear reaches step 9 or pre-EOL 2, THE system SHALL page with
   `NodeEmmcWearHigh`; at step 11 or pre-EOL 3 with `NodeEmmcEndOfLife`.
   (`platform/kube-prometheus-stack/routes/alerts.yaml`)
3. THE kubelet SHALL start image garbage collection at 75% disk use, stop at
   70%, keep every image it first saw less than 15 minutes ago, and pull one
   image at a time. (`talos/patches/kubelet-image-gc.yaml`)
4. WHEN a node filesystem turns read-only, THE system SHALL page with
   `NodeFilesystemReadOnly`. (`routes/alerts.yaml`)
5. WHEN a node is NotReady for 15 minutes, THE system SHALL page with
   `HomelabNodeDown`. (`tests/prometheus/outage_test.yaml`)

### Requirement 5: The Talos API from anywhere, never public

**User story:** As the operator, I want `talosctl` to reach every node over
the tailnet, so that I can debug a node when Kubernetes itself is down and I
am away from home.

#### Acceptance criteria

1. EVERY node SHALL run the `siderolabs/tailscale` extension from the pinned
   Image Factory schematic and join the tailnet as `talos-<node>` with
   `tag:talos`. (`talos-validate.sh`: schematic ID, ExtensionServiceConfig)
2. THE auth key SHALL come from `talos/talenv.sops.yaml` and never appear in
   git in plaintext; renders without the age key (CI, the drift check) SHALL
   use a placeholder, and the drift check SHALL mask it on both sides.
   (`scripts/talos-genconfig.sh`, `platform/talos-drift/check.sh`)
3. apid's certificate SHALL carry `talos-<node>` and its tailnet name, and
   every node SHALL resolve the tailnet names to the LAN addresses, so that
   `talosctl --nodes talos-<node>` verifies through any endpoint.
   (`certSANs`, `patches/tailnet-hosts.yaml`)
4. THE kubelet node IP and the etcd peer address SHALL stay on
   `192.168.1.0/24`. (`patches/node-ip.yaml`, `patches/etcd-subnet.yaml`)
5. THE tailnet policy SHALL admit only the owner and admins, on TCP 50000;
   nothing SHALL publish port 50000 of a node on the internet.
   (`bootstrap/tailscale/policy.hujson`; access-identity 4.5)

### Requirement 6: iSCSI volumes carry the SELinux label Talos expects

**User story:** As the operator, I want pod volumes labelled like Talos's own
volumes, so that the audit log shows real denials and SELinux enforcing has
one blocker fewer.

#### Acceptance criteria

1. BOTH iSCSI StorageClasses (`iscsi`, `iscsi-retain`) SHALL carry the mount
   option `context=system_u:object_r:ephemeral_t:s0`. (repo-policy
   `iscsi-selinux-label`)
2. THE democratic-csi node plugin SHALL mount the ConfigMap
   `iscsi-node-selinux-config` read-only at `/etc/selinux/config`
   (`SELINUX=permissive`, `SELINUXTYPE=targeted`), so that libmount keeps the
   `context=` option. (`infrastructure/democratic-csi/values-iscsi.yaml`,
   `resources/selinux-config.yaml`)
3. AN existing PersistentVolume SHALL get the option through git where its
   manifest is in `infrastructure/iscsi-volumes/`, otherwise through
   `scripts/pv-selinux-label.sh`, a dry run by default that refuses the
   `immich-data` volume and git-managed ones.
   (`tests/bash/test_pv_selinux_label.sh`;
   [runbooks/pv-selinux-label.md](../../../docs/runbooks/pv-selinux-label.md))
4. Vector SHALL keep every auditd record and count them as
   `vector_audit_records_total{node, type}`; WHEN one node logs more than 10
   AVC records a second for 30 minutes, `AuditAVCRateHigh` SHALL fire
   (`action: auto`). (`routes/audit-records.yaml`,
   `tests/prometheus/audit_test.yaml`)

### Requirement 7: The NAS serves the nodes only and reports its health

**User story:** As the operator, I want the NAS reachable for storage by the
four nodes alone, checked from the cluster, and its health in Prometheus, so
that a NAS problem pages and a new volume is never open to the LAN.

#### Acceptance criteria

1. EVERY iSCSI target SHALL accept only the four node addresses: the CronJob
   `democratic-csi/nas-iscsi-guard` SHALL set `auth_networks` every 10
   minutes on every target that differs from `ISCSI_AUTH_NETWORKS`, and SHALL
   exit before any call when that list is not four `/32` addresses in
   `192.168.1.0/24`. (`platform/truenas-exporter/iscsi_guard.py`,
   `tests/test_iscsi_guard.py`)
2. `truenas-exporter` SHALL export `truenas_up` and
   `truenas_iscsi_targets_unrestricted`; WHEN a target stays open to more
   than the four nodes for an hour, `NASiSCSITargetOpen` SHALL page.
   (`tests/test_truenas_exporter.py`, `tests/prometheus/nas_test.yaml`)
3. WHEN one of the NAS's ports 443, 2049 or 3260 stops answering for 10
   minutes, `HomelabNASDown` SHALL page from the `nas-watch` Prometheus,
   which has no NAS volume. (`routes/nas-watch.yaml`, `tests/prometheus/nas_watch_test.yaml`)
4. democratic-csi SHALL use the driver `freenas-iscsi` with no fixed tool
   paths, and verify the NAS certificate against the NAS CA
   (`allowInsecure: false`, `extraCaCerts`); the exporter and the guard SHALL
   verify the same CA. (`infrastructure/secrets/democratic-csi-iscsi.sops.yaml.example`,
   `infrastructure/democratic-csi/values-iscsi.yaml`;
   `tests/test_truenas_exporter.py` fails when the two CA copies differ)
5. THE TrueNAS API key SHALL exist once, in the driver Secret
   `democratic-csi/iscsi-democratic-csi-driver-config`, bound to a TrueNAS
   user and rotated as an `api-token`. (`ci/secret-rotation.tsv`)
6. `scripts/nas-check.py` SHALL check the NAS read-only against a recorded
   baseline (version, pools, feature flags, services, shares, iSCSI limits,
   TLS, HTTPS redirect), and `scripts/nas-maintenance.sh` SHALL stop every
   workload with a NAS volume and restore it and Argo CD's automated sync
   afterwards. (`tests/test_nas_check.py`,
   `tests/bash/test_nas_maintenance.sh`)

### Requirement 8: A NAS reboot is ridden out

**User story:** As the operator, I want a NAS reboot to need no person, so
that the apps come back by themselves when the NAS does.

#### Acceptance criteria

1. EVERY iSCSI StorageClass's node-stage Secret SHALL set
   `node-db.node.session.timeo.replacement_timeout` to `900`, so that a NAS
   outage under 15 minutes pauses I/O and shuts no XFS down.
   (repo-policy `iscsi-replacement-timeout`)
2. THE CronJob `system-upgrade/iscsi-autorecover` SHALL treat a mount as dead
   only on a container's `CreateContainerError` that fails to stat one of
   the pod's iSCSI mounts with an input/output error, or on the node's Talos
   API listing the mount with one, twice; a timeout SHALL count as unknown.
   (`tests/test_iscsi_autorecover.py`)
3. IT SHALL recreate one pod at a time, its node cordoned until the
   replacement is placed elsewhere or the volumes left the node (3 minutes
   at most, uncordoned on every exit), only when the NAS has answered for 5
   minutes, every node is Ready, no node is cordoned but by itself, the
   controller is a ReplicaSet, StatefulSet or CNPG Cluster, and the budget
   (2 per workload, 60 in all, in 24 hours) holds; its RBAC SHALL allow pod
   deletes and node patches and no verb on claims or volumes.
   (`tests/test_iscsi_autorecover.py`)
4. WHEN it gives up on a pod, `ISCSIAutorecoverGaveUp` SHALL page; WHEN dead
   mounts outlast 90 minutes, `ISCSIMountsDeadUnrecovered` SHALL page; a
   recreate SHALL be an Automation event only.
   (`tests/prometheus/iscsi_autorecover_test.yaml`)
5. THE control planes SHALL allow `os:reader` in `KubeTalosAPIAccessConfig`
   for `system-upgrade`. (`scripts/ci/talos-validate.sh`)
